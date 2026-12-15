"""GST return summary, reconciliation, and the Excel compliance report."""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Dict, List

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from .ledger import ACCOUNTS, JournalLine, trial_balance
from .models import Invoice
from .tax import TAX_CATEGORY_NAMES, money
from .validate import RULES, Finding


def gst_return(cleared: List[Invoice]) -> Dict[str, Decimal]:
    """Output-tax side of a sales tax return for the period.
    Credit notes are netted off as negative adjustments."""
    r = {k: Decimal(0) for k in (
        "standard_sales", "standard_tax", "zero_rated_sales", "exempt_sales",
        "credit_note_sales", "credit_note_tax", "net_output_tax")}
    for inv in cleared:
        subs = inv.subtotals_by_category()
        if inv.doc_type == "CRN":
            r["credit_note_sales"] += inv.net_total
            r["credit_note_tax"] += inv.tax_total
            continue
        base, tax = subs.get("S", (Decimal(0), Decimal(0)))
        r["standard_sales"] += base
        r["standard_tax"] += tax
        r["zero_rated_sales"] += subs.get("Z", (Decimal(0), Decimal(0)))[0]
        r["exempt_sales"] += subs.get("E", (Decimal(0), Decimal(0)))[0]
    r["net_output_tax"] = r["standard_tax"] - r["credit_note_tax"]
    return {k: money(v) for k, v in r.items()}


def reconcile(gst: Dict[str, Decimal], journal: List[JournalLine]) -> Dict[str, object]:
    """The tax on the return must equal the GST Payable balance in the ledger."""
    tb = trial_balance(journal).get("2200", {"debit": Decimal(0), "credit": Decimal(0)})
    ledger_gst = money(tb["credit"] - tb["debit"])
    return {
        "return_net_output_tax": gst["net_output_tax"],
        "ledger_gst_payable": ledger_gst,
        "difference": money(gst["net_output_tax"] - ledger_gst),
        "reconciled": gst["net_output_tax"] == ledger_gst,
    }


HEADER_FILL = PatternFill("solid", fgColor="1F2A44")
HEADER_FONT = Font(bold=True, color="FFFFFF")


def _sheet(wb, title, headers, rows):
    ws = wb.create_sheet(title)
    ws.append(headers)
    for c in ws[1]:
        c.fill, c.font = HEADER_FILL, HEADER_FONT
    for row in rows:
        ws.append([float(v) if isinstance(v, Decimal) else v for v in row])
        for c, v in zip(ws[ws.max_row], row):
            if isinstance(v, Decimal):
                c.number_format = "#,##0.000"
    for i, h in enumerate(headers, start=1):
        width = max([len(str(h))] + [len(str(r[i - 1])) for r in rows]) + 2
        ws.column_dimensions[get_column_letter(i)].width = min(width, 60)
    ws.freeze_panes = "A2"
    return ws


def write_excel(path: Path, invoices: List[Invoice], findings: List[Finding],
                journal: List[JournalLine], gst: Dict[str, Decimal], rec: Dict[str, object]):
    wb = Workbook()
    wb.remove(wb.active)

    _sheet(wb, "Invoices",
           ["Number", "Type", "Date", "Customer", "Buyer Tax No", "Net (JOD)", "GST (JOD)",
            "Total (JOD)", "Status", "Clearance ID", "Reference"],
           [[i.number, "Credit note" if i.doc_type == "CRN" else "Tax invoice",
             i.issue_date.isoformat(), i.buyer.name, i.buyer.tax_number or "",
             i.sign * i.net_total, i.sign * i.tax_total, i.sign * i.gross_total,
             i.status, i.clearance_id or "", i.reference_invoice or ""] for i in invoices])

    _sheet(wb, "Validation",
           ["Rule", "Severity", "Invoice", "Rule description", "Finding"],
           [[f.rule, f.severity, f.invoice, RULES[f.rule], f.message] for f in findings]
           or [["-", "-", "-", "-", "All invoices passed"]])

    _sheet(wb, "Journal",
           ["Entry", "Date", "Account", "Account name", "Description", "Debit", "Credit"],
           [[j.entry_id, j.date, j.account, ACCOUNTS[j.account], j.description, j.debit, j.credit]
            for j in journal])

    tb = trial_balance(journal)
    tb_rows = [[a, ACCOUNTS[a], v["debit"], v["credit"]] for a, v in tb.items()]
    tb_rows.append(["", "TOTAL", money(sum((v["debit"] for v in tb.values()), Decimal(0))),
                    money(sum((v["credit"] for v in tb.values()), Decimal(0)))])
    _sheet(wb, "Trial Balance", ["Account", "Name", "Debit", "Credit"], tb_rows)

    labels = {
        "standard_sales": f"Taxable sales - {TAX_CATEGORY_NAMES['S']}",
        "standard_tax": "Output GST on standard-rated sales",
        "zero_rated_sales": "Zero-rated sales",
        "exempt_sales": "Exempt sales",
        "credit_note_sales": "Credit notes - sales reversed",
        "credit_note_tax": "Credit notes - GST reversed",
        "net_output_tax": "NET OUTPUT GST DUE",
    }
    rows = [[labels[k], v] for k, v in gst.items()]
    rows += [["", ""], ["GST Payable per ledger", rec["ledger_gst_payable"]],
             ["Difference", rec["difference"]],
             ["Reconciled", "YES" if rec["reconciled"] else "NO"]]
    _sheet(wb, "GST Return", ["Line", "Amount (JOD)"], rows)

    wb.save(path)
