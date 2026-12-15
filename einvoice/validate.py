"""Pre-submission validation.

A tax authority rejects invoices that break its rules, and a rejected
invoice means the sale cannot be legally invoiced until it is fixed.
These checks catch the common problems *before* submission, the way a
tax-technology team would in a real ERP integration.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Dict, List, Optional

from .models import Invoice
from .tax import TAX_RATES, money


@dataclass
class Finding:
    rule: str
    severity: str  # ERROR blocks submission, WARNING does not
    invoice: str
    message: str


RULES = {
    "JO-01": "Seller tax number is required",
    "JO-02": "B2B buyer must have a tax number",
    "JO-03": "Line tax rate must match the item's tax category",
    "JO-04": "Line amount must equal quantity x price - discount",
    "JO-05": "Invoice totals must equal the sum of its lines",
    "JO-06": "Invoice numbers must be unique and sequential",
    "JO-07": "Credit note must reference an existing invoice",
    "JO-08": "Credited quantity cannot exceed the invoiced quantity",
    "JO-09": "Currency must be JOD",
    "JO-10": "Issue date cannot be in the future",
    "JO-11": "Quantity must be positive and price non-negative",
}


def _f(rule, inv, msg, severity="ERROR") -> Finding:
    return Finding(rule, severity, inv.number, msg)


def validate_invoice(inv: Invoice, today: Optional[date] = None) -> List[Finding]:
    today = today or date.today()
    out: List[Finding] = []

    if not inv.seller.tax_number:
        out.append(_f("JO-01", inv, "Seller has no tax number"))
    if inv.buyer.customer_type == "B2B" and not inv.buyer.tax_number:
        out.append(_f("JO-02", inv, f"B2B customer '{inv.buyer.name}' has no tax number"))
    if inv.currency != "JOD":
        out.append(_f("JO-09", inv, f"Currency is {inv.currency}, expected JOD"))
    if inv.issue_date > today:
        out.append(_f("JO-10", inv, f"Issue date {inv.issue_date} is in the future"))

    for line in inv.lines:
        if line.quantity <= 0 or line.item.unit_price < 0:
            out.append(_f("JO-11", inv, f"Line {line.line_no}: invalid quantity or price"))
        expected_rate = TAX_RATES.get(line.item.tax_category)
        if expected_rate is None or line.tax_rate != expected_rate:
            out.append(_f("JO-03", inv, f"Line {line.line_no}: unexpected tax rate {line.tax_rate}"))
        expected_net = money(line.quantity * line.item.unit_price * (1 - line.discount_pct / Decimal(100)))
        if abs(expected_net - line.net_amount) > Decimal("0.001"):
            out.append(_f("JO-04", inv, f"Line {line.line_no}: amount {line.net_amount} != {expected_net}"))

    line_tax = money(sum((l.tax_amount for l in inv.lines), Decimal(0)))
    line_net = money(sum((l.net_amount for l in inv.lines), Decimal(0)))
    if line_tax != inv.tax_total or line_net != inv.net_total:
        out.append(_f("JO-05", inv, "Header totals do not match line totals"))

    return out


def _invoiced_qty(inv: Invoice) -> Dict[str, Decimal]:
    qty: Dict[str, Decimal] = {}
    for l in inv.lines:
        qty[l.item.item_code] = qty.get(l.item.item_code, Decimal(0)) + l.quantity
    return qty


def validate_batch(invoices: List[Invoice], today: Optional[date] = None) -> List[Finding]:
    """Rules that need to see the whole batch: numbering and credit notes."""
    findings: List[Finding] = []
    for inv in invoices:
        findings.extend(validate_invoice(inv, today))

    seen = set()
    expected_seq = {"INV": 1, "CRN": 1}
    for inv in invoices:
        if inv.number in seen:
            findings.append(_f("JO-06", inv, "Duplicate invoice number"))
        seen.add(inv.number)
        seq = int(inv.number.rsplit("-", 1)[-1])
        if seq != expected_seq[inv.doc_type]:
            findings.append(_f("JO-06", inv, f"Gap in numbering: expected {expected_seq[inv.doc_type]:04d}"))
        expected_seq[inv.doc_type] = seq + 1

    by_number = {i.number: i for i in invoices if i.doc_type == "INV"}
    credited: Dict[str, Dict[str, Decimal]] = {}
    for crn in (i for i in invoices if i.doc_type == "CRN"):
        original = by_number.get(crn.reference_invoice or "")
        if original is None:
            findings.append(_f("JO-07", crn, f"Referenced invoice {crn.reference_invoice!r} not found"))
            continue
        if crn.buyer.customer_id != original.buyer.customer_id:
            findings.append(_f("JO-07", crn, "Credit note buyer differs from the original invoice"))
        invoiced = _invoiced_qty(original)
        already = credited.setdefault(original.number, {})
        for line in crn.lines:
            code = line.item.item_code
            total = already.get(code, Decimal(0)) + line.quantity
            if total > invoiced.get(code, Decimal(0)):
                findings.append(_f(
                    "JO-08", crn,
                    f"{code}: crediting {total} but only {invoiced.get(code, 0)} invoiced on {original.number}",
                ))
            already[code] = total

    return findings


def blocking(findings: List[Finding]) -> set:
    """Invoice numbers that must not be submitted."""
    return {f.invoice for f in findings if f.severity == "ERROR"}
