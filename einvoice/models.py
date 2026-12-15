"""Core data models: master data (company, customers, items) and documents."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import List, Optional

from .tax import money, rate_for, tax_amount


@dataclass(frozen=True)
class Company:
    name: str
    tax_number: str
    address: str
    country: str = "JO"
    currency: str = "JOD"


@dataclass(frozen=True)
class Customer:
    customer_id: str
    name: str
    customer_type: str  # B2B or B2C
    tax_number: Optional[str]
    city: str


@dataclass(frozen=True)
class Item:
    item_code: str
    description: str
    unit_price: Decimal
    tax_category: str


@dataclass
class InvoiceLine:
    line_no: int
    item: Item
    quantity: Decimal
    discount_pct: Decimal = Decimal("0")

    @property
    def gross_amount(self) -> Decimal:
        return money(self.quantity * self.item.unit_price)

    @property
    def discount_amount(self) -> Decimal:
        return money(self.gross_amount * self.discount_pct / Decimal("100"))

    @property
    def net_amount(self) -> Decimal:
        """Line extension amount: quantity x price - discount (excl. tax)."""
        return money(self.gross_amount - self.discount_amount)

    @property
    def tax_rate(self) -> Decimal:
        return rate_for(self.item.tax_category)

    @property
    def tax_amount(self) -> Decimal:
        return tax_amount(self.net_amount, self.item.tax_category)

    @property
    def total_amount(self) -> Decimal:
        return money(self.net_amount + self.tax_amount)


@dataclass
class Invoice:
    number: str
    uuid: str
    issue_date: date
    doc_type: str  # INV = tax invoice, CRN = credit note
    seller: Company
    buyer: Customer
    source_order: str
    lines: List[InvoiceLine] = field(default_factory=list)
    currency: str = "JOD"
    reference_invoice: Optional[str] = None  # credit notes point to the original invoice

    # Filled in by the clearance step
    status: str = "DRAFT"
    clearance_id: Optional[str] = None
    qr_payload: Optional[str] = None

    @property
    def type_code(self) -> str:
        """UN/CEFACT 1001 document type: 388 tax invoice, 381 credit note."""
        return "381" if self.doc_type == "CRN" else "388"

    @property
    def total_discount(self) -> Decimal:
        return money(sum((l.discount_amount for l in self.lines), Decimal("0")))

    @property
    def net_total(self) -> Decimal:
        return money(sum((l.net_amount for l in self.lines), Decimal("0")))

    @property
    def tax_total(self) -> Decimal:
        return money(sum((l.tax_amount for l in self.lines), Decimal("0")))

    @property
    def gross_total(self) -> Decimal:
        return money(self.net_total + self.tax_total)

    def subtotals_by_category(self) -> dict:
        """Taxable base and tax per category, as required in the UBL TaxTotal."""
        out: dict = {}
        for line in self.lines:
            cat = line.item.tax_category
            base, tax = out.get(cat, (Decimal("0"), Decimal("0")))
            out[cat] = (money(base + line.net_amount), money(tax + line.tax_amount))
        return out

    @property
    def sign(self) -> int:
        """Credit notes reduce sales and tax, so they count as negative."""
        return -1 if self.doc_type == "CRN" else 1
