"""Mini ERP: loads master data and sales orders exported from an ERP
(the kind of CSV extract you would pull from SAP, Oracle or Dynamics)
and runs the Order-to-Cash step that turns sales orders into invoices.
"""
from __future__ import annotations

import csv
import json
import uuid
from collections import OrderedDict
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Dict, List

from .models import Company, Customer, Invoice, InvoiceLine, Item

UUID_NAMESPACE = uuid.UUID("6f1c2a4e-0000-4000-8000-4a4f46415441")


def load_company(path: Path) -> Company:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return Company(**data)


def load_customers(path: Path) -> Dict[str, Customer]:
    with open(path, newline="", encoding="utf-8") as f:
        return {
            r["customer_id"]: Customer(
                customer_id=r["customer_id"],
                name=r["name"],
                customer_type=r["customer_type"].strip().upper(),
                tax_number=r["tax_number"].strip() or None,
                city=r["city"],
            )
            for r in csv.DictReader(f)
        }


def load_items(path: Path) -> Dict[str, Item]:
    with open(path, newline="", encoding="utf-8") as f:
        return {
            r["item_code"]: Item(
                item_code=r["item_code"],
                description=r["description"],
                unit_price=Decimal(r["unit_price"]),
                tax_category=r["tax_category"].strip().upper(),
            )
            for r in csv.DictReader(f)
        }


def make_uuid(seller_tax_number: str, invoice_number: str) -> str:
    """Deterministic UUID so re-running the batch never creates a different ID
    for the same invoice (important for idempotent submission)."""
    return str(uuid.uuid5(UUID_NAMESPACE, f"{seller_tax_number}:{invoice_number}"))


def orders_to_invoices(
    orders_csv: Path,
    company: Company,
    customers: Dict[str, Customer],
    items: Dict[str, Item],
    year: int = 2026,
) -> List[Invoice]:
    """Group order lines by order_id and create one invoice (or credit note) per order."""
    with open(orders_csv, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))

    grouped: "OrderedDict[str, list]" = OrderedDict()
    for r in rows:
        grouped.setdefault(r["order_id"], []).append(r)

    invoices: List[Invoice] = []
    order_to_invoice: Dict[str, str] = {}
    counters = {"INV": 0, "CRN": 0}

    for order_id, lines in grouped.items():
        head = lines[0]
        doc_type = head["doc_type"].strip().upper()
        if doc_type not in counters:
            raise ValueError(f"Order {order_id}: doc_type must be INV or CRN, got {doc_type!r}")
        counters[doc_type] += 1
        number = f"{doc_type}-{year}-{counters[doc_type]:04d}"

        if head["customer_id"] not in customers:
            raise ValueError(f"Order {order_id}: unknown customer {head['customer_id']!r}")
        customer = customers[head["customer_id"]]
        ref_order = head.get("reference_invoice", "").strip() or None

        invoice = Invoice(
            number=number,
            uuid=make_uuid(company.tax_number, number),
            issue_date=date.fromisoformat(head["order_date"]),
            doc_type=doc_type,
            seller=company,
            buyer=customer,
            source_order=order_id,
            currency=company.currency,
            reference_invoice=order_to_invoice.get(ref_order, ref_order) if ref_order else None,
        )
        for i, r in enumerate(lines, start=1):
            if r["item_code"] not in items:
                raise ValueError(f"Order {order_id}: unknown item {r['item_code']!r}")
            invoice.lines.append(
                InvoiceLine(
                    line_no=i,
                    item=items[r["item_code"]],
                    quantity=Decimal(r["quantity"]),
                    discount_pct=Decimal(r["discount_pct"] or "0"),
                )
            )
        invoices.append(invoice)
        order_to_invoice[order_id] = number

    return invoices
