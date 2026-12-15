"""General ledger posting: every cleared invoice creates a double-entry
journal entry, exactly as an ERP does when an invoice is posted.

    Tax invoice                       Credit note (reverses it)
    Dr 1100 Accounts Receivable       Dr 4xxx Sales Revenue
       Cr 4xxx Sales Revenue          Dr 2200 GST Payable
       Cr 2200 GST Payable               Cr 1100 Accounts Receivable
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Dict, List

from .models import Invoice
from .tax import money

ACCOUNTS = {
    "1100": "Accounts Receivable",
    "2200": "GST Payable (Output Tax)",
    "4000": "Sales Revenue - Standard Rated",
    "4010": "Sales Revenue - Zero Rated",
    "4020": "Sales Revenue - Exempt",
}
REVENUE_ACCOUNT = {"S": "4000", "Z": "4010", "E": "4020"}


@dataclass
class JournalLine:
    entry_id: str
    date: str
    account: str
    description: str
    debit: Decimal
    credit: Decimal


def post_invoice(inv: Invoice) -> List[JournalLine]:
    entry = f"JE-{inv.number}"
    d = inv.issue_date.isoformat()
    desc = f"{inv.number} {inv.buyer.name}"
    lines: List[JournalLine] = []

    def add(account, amount, side):
        if amount == 0:
            return
        # A credit note flips every side of the original entry.
        if inv.doc_type == "CRN":
            side = "credit" if side == "debit" else "debit"
        lines.append(JournalLine(entry, d, account, desc,
                                 amount if side == "debit" else Decimal(0),
                                 amount if side == "credit" else Decimal(0)))

    add("1100", inv.gross_total, "debit")
    for category, (base, _tax) in sorted(inv.subtotals_by_category().items()):
        add(REVENUE_ACCOUNT[category], base, "credit")
    add("2200", inv.tax_total, "credit")
    return lines


def trial_balance(journal: List[JournalLine]) -> Dict[str, Dict[str, Decimal]]:
    tb: Dict[str, Dict[str, Decimal]] = {}
    for jl in journal:
        row = tb.setdefault(jl.account, {"debit": Decimal(0), "credit": Decimal(0)})
        row["debit"] = money(row["debit"] + jl.debit)
        row["credit"] = money(row["credit"] + jl.credit)
    return dict(sorted(tb.items()))


def is_balanced(journal: List[JournalLine]) -> bool:
    return money(sum((j.debit for j in journal), Decimal(0))) == money(sum((j.credit for j in journal), Decimal(0)))
