"""End-to-end flow: ERP orders -> invoices -> validation -> UBL XML ->
clearance -> ledger posting -> GST return -> reconciliation."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import List, Optional

from . import erp
from .clearance import ClearanceClient, MockJoFotaraClient, save_qr_png
from .ledger import JournalLine, is_balanced, post_invoice
from .models import Invoice
from .report import gst_return, reconcile, write_excel
from .ubl import build_invoice_xml
from .validate import Finding, blocking, validate_batch


@dataclass
class RunResult:
    invoices: List[Invoice]
    findings: List[Finding]
    journal: List[JournalLine] = field(default_factory=list)
    gst: dict = field(default_factory=dict)
    reconciliation: dict = field(default_factory=dict)
    xml: dict = field(default_factory=dict)  # invoice number -> UBL XML bytes

    @property
    def cleared(self) -> List[Invoice]:
        return [i for i in self.invoices if i.status == "CLEARED"]


def run(data_dir: Path, out_dir: Optional[Path] = None,
        client: Optional[ClearanceClient] = None, today: Optional[date] = None) -> RunResult:
    data_dir = Path(data_dir)
    company = erp.load_company(data_dir / "company.json")
    customers = erp.load_customers(data_dir / "customers.csv")
    items = erp.load_items(data_dir / "items.csv")
    invoices = erp.orders_to_invoices(data_dir / "sales_orders.csv", company, customers, items)

    findings = validate_batch(invoices, today)
    blocked = blocking(findings)
    client = client or MockJoFotaraClient()

    if out_dir:
        (Path(out_dir) / "xml").mkdir(parents=True, exist_ok=True)
        (Path(out_dir) / "qr").mkdir(parents=True, exist_ok=True)

    result = RunResult(invoices, findings)
    for inv in invoices:
        if inv.number in blocked:
            inv.status = "BLOCKED"
            continue
        xml = build_invoice_xml(inv)
        result.xml[inv.number] = xml
        res = client.submit(inv, xml)
        if not res.accepted:
            inv.status = "REJECTED"
            continue
        inv.status, inv.clearance_id, inv.qr_payload = "CLEARED", res.clearance_id, res.qr_payload
        result.journal.extend(post_invoice(inv))
        if out_dir:
            (Path(out_dir) / "xml" / f"{inv.number}.xml").write_bytes(xml)
            save_qr_png(inv.qr_payload, Path(out_dir) / "qr" / f"{inv.number}.png")

    assert is_balanced(result.journal), "Journal is not balanced"
    result.gst = gst_return(result.cleared)
    result.reconciliation = reconcile(result.gst, result.journal)

    if out_dir:
        write_excel(Path(out_dir) / "compliance_report.xlsx", invoices, findings,
                    result.journal, result.gst, result.reconciliation)
        summary = {
            "invoices": len(invoices),
            "cleared": len(result.cleared),
            "blocked": sorted(blocked),
            "gst_return": {k: f"{v:.3f}" for k, v in result.gst.items()},
            "reconciled": result.reconciliation["reconciled"],
        }
        (Path(out_dir) / "summary.json").write_text(json.dumps(summary, indent=2))
    return result
