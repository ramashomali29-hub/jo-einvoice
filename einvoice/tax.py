"""Jordan General Sales Tax (GST) rules.

Each item carries a tax category code (UN/CEFACT 5305 codes, as used in UBL):
    S = Standard rated (16%)
    Z = Zero rated (0%, seller can still recover input tax)
    E = Exempt (no GST, seller cannot recover input tax)
"""
from decimal import Decimal, ROUND_HALF_UP

JOD = Decimal("0.001")  # Jordanian Dinar has 3 decimal places (fils)

TAX_RATES = {
    "S": Decimal("16"),
    "Z": Decimal("0"),
    "E": Decimal("0"),
}

TAX_CATEGORY_NAMES = {
    "S": "Standard rated 16%",
    "Z": "Zero rated",
    "E": "Exempt",
}

EXEMPTION_REASONS = {
    "E": "Exempt supply under the General Sales Tax Law",
}


def money(value) -> Decimal:
    """Round to 3 decimals (fils) using half-up rounding."""
    return Decimal(str(value)).quantize(JOD, rounding=ROUND_HALF_UP)


def rate_for(category: str) -> Decimal:
    if category not in TAX_RATES:
        raise ValueError(f"Unknown tax category: {category!r}")
    return TAX_RATES[category]


def tax_amount(base: Decimal, category: str) -> Decimal:
    return money(base * rate_for(category) / Decimal("100"))
