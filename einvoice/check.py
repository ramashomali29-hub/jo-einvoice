"""Check one invoice that comes from outside the ERP (typed in, or read from a document).

The engine calculates its own amounts, so amounts printed on the invoice are passed as
`stated_...` and compared with the calculation. That is how arithmetic mistakes are found.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import List, Literal, Optional

from pydantic import BaseModel, Field

from .erp import make_uuid
from .models import Company, Customer, Invoice, InvoiceLine, Item
from .tax import money
from .ubl import build_invoice_xml
from .validate import RULES, Finding, validate_invoice

# These need the other invoices of the company, so one invoice alone cannot be checked against them
BATCH_RULES = ("JO-06", "JO-07", "JO-08")


class LineInput(BaseModel):
    description: str = Field(min_length=1, max_length=300)
    quantity: Decimal = Field(allow_inf_nan=False)
    unit_price: Decimal = Field(allow_inf_nan=False, description="Price of one unit before discount and tax")
    tax_category: Literal["S", "Z", "E"] = Field("S", description="S standard 16%, Z zero rated, E exempt")
    discount_pct: Decimal = Field(Decimal(0), ge=0, le=100)
    stated_tax_rate: Optional[Decimal] = Field(None, description="Tax rate printed on the invoice, for example 16")
    stated_net: Optional[Decimal] = Field(None, description="Line amount before tax, as printed on the invoice")


class InvoiceInput(BaseModel):
    number: str = Field(min_length=1, max_length=60)
    issue_date: date
    seller_name: str
    seller_tax_number: Optional[str] = None
    buyer_name: str
    buyer_type: Literal["B2B", "B2C"] = Field(description="B2B if the buyer is a business, B2C if a person")
    buyer_tax_number: Optional[str] = None
    city: str = "Amman"
    currency: str = "JOD"
    lines: List[LineInput] = Field(min_length=1, max_length=200)
    stated_net_total: Optional[Decimal] = Field(None, description="Total before tax, as printed")
    stated_tax_total: Optional[Decimal] = Field(None, description="Total tax, as printed")
    stated_total: Optional[Decimal] = Field(None, description="Total with tax, as printed")


def to_invoice(data: InvoiceInput) -> Invoice:
    tax_number = (data.seller_tax_number or "").strip()
    inv = Invoice(
        number=data.number, uuid=make_uuid(tax_number, data.number), issue_date=data.issue_date, doc_type="INV",
        seller=Company(data.seller_name, tax_number, data.city, currency=data.currency),
        buyer=Customer("EXT", data.buyer_name, data.buyer_type, (data.buyer_tax_number or "").strip() or None, data.city),
        source_order="EXTERNAL", currency=data.currency.strip().upper(),
    )
    for i, line in enumerate(data.lines, start=1):
        item = Item(f"LINE-{i}", line.description, line.unit_price, line.tax_category)
        inv.lines.append(InvoiceLine(i, item, line.quantity, line.discount_pct))
    return inv


def _differs(stated: Optional[Decimal], calculated: Decimal) -> bool:
    # invoices often print 2 decimals while the engine keeps 3, so half a cent is not a mistake
    return stated is not None and abs(money(stated) - calculated) > Decimal("0.005")


def check_invoice(data: InvoiceInput, today: Optional[date] = None) -> dict:
    """Run the single-invoice rules and compare the printed amounts with the calculated ones."""
    inv = to_invoice(data)
    findings = validate_invoice(inv, today)

    def add(rule, message):
        findings.append(Finding(rule, "ERROR", inv.number, message))

    for given, line in zip(data.lines, inv.lines):
        if given.stated_tax_rate is not None and given.stated_tax_rate != line.tax_rate:
            add("JO-03", f"Line {line.line_no}: invoice shows {given.stated_tax_rate}% tax, expected {line.tax_rate}%")
        if _differs(given.stated_net, line.net_amount):
            add("JO-04", f"Line {line.line_no}: invoice shows {given.stated_net}, calculated {line.net_amount}")
    for name, stated, calculated in (("net total", data.stated_net_total, inv.net_total),
                                     ("tax total", data.stated_tax_total, inv.tax_total),
                                     ("total", data.stated_total, inv.gross_total)):
        if _differs(stated, calculated):
            add("JO-05", f"Invoice shows {name} {stated}, calculated {calculated}")

    return {
        "invoice": inv.number,
        "passed": not findings,
        "findings": [{"rule": f.rule, "rule_text": RULES[f.rule], "problem": f.message} for f in findings],
        "calculated": {"net_total": str(inv.net_total), "tax_total": str(inv.tax_total),
                       "total": str(inv.gross_total), "currency": inv.currency},
        "rules_not_checked": {r: RULES[r] for r in BATCH_RULES},
    }


def invoice_xml(data: InvoiceInput, today: Optional[date] = None) -> dict:
    """UBL 2.1 XML, only for an invoice that passes the check."""
    result = check_invoice(data, today)
    if not result["passed"]:
        return {"created": False, "reason": "Fix the findings first.", "findings": result["findings"]}
    return {"created": True, "xml": build_invoice_xml(to_invoice(data)).decode("utf-8")}
