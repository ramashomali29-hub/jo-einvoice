"""Build UBL 2.1 XML for an invoice or credit note.

UBL (Universal Business Language) 2.1 is the XML standard that Jordan's
national e-invoicing system (JoFotara) accepts. This module produces the
core UBL 2.1 structure; it is a learning simulation, not a certified
JoFotara integration.
"""
from __future__ import annotations

from lxml import etree

from .models import Invoice
from .tax import EXEMPTION_REASONS, rate_for

NS = {
    None: "urn:oasis:names:specification:ubl:schema:xsd:Invoice-2",
    "cac": "urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2",
    "cbc": "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2",
}
CAC = "{%s}" % NS["cac"]
CBC = "{%s}" % NS["cbc"]


def _cbc(parent, tag, text, **attrs):
    el = etree.SubElement(parent, CBC + tag, **attrs)
    el.text = str(text)
    return el


def _cac(parent, tag):
    return etree.SubElement(parent, CAC + tag)


def _amount(parent, tag, value, currency):
    return _cbc(parent, tag, f"{value:.3f}", currencyID=currency)


def _party(parent, wrapper, name, tax_number, city, country="JO"):
    party = _cac(_cac(parent, wrapper), "Party")
    address = _cac(party, "PostalAddress")
    _cbc(address, "CityName", city)
    _cbc(_cac(address, "Country"), "IdentificationCode", country)
    if tax_number:
        scheme = _cac(party, "PartyTaxScheme")
        _cbc(scheme, "CompanyID", tax_number)
        _cbc(_cac(scheme, "TaxScheme"), "ID", "VAT")
    _cbc(_cac(party, "PartyLegalEntity"), "RegistrationName", name)


def _tax_category(parent, tag, category, rate):
    cat = _cac(parent, tag)
    _cbc(cat, "ID", category)
    _cbc(cat, "Percent", f"{rate:.2f}")
    if category in EXEMPTION_REASONS:
        _cbc(cat, "TaxExemptionReason", EXEMPTION_REASONS[category])
    _cbc(_cac(cat, "TaxScheme"), "ID", "VAT")


def build_invoice_xml(inv: Invoice) -> bytes:
    cur = inv.currency
    root = etree.Element("Invoice", nsmap=NS)

    _cbc(root, "UBLVersionID", "2.1")
    _cbc(root, "ID", inv.number)
    _cbc(root, "UUID", inv.uuid)
    _cbc(root, "IssueDate", inv.issue_date.isoformat())
    _cbc(root, "InvoiceTypeCode", inv.type_code)
    _cbc(root, "Note", f"Source order {inv.source_order}")
    _cbc(root, "DocumentCurrencyCode", cur)
    _cbc(root, "TaxCurrencyCode", cur)

    if inv.reference_invoice:
        ref = _cac(_cac(root, "BillingReference"), "InvoiceDocumentReference")
        _cbc(ref, "ID", inv.reference_invoice)

    _party(root, "AccountingSupplierParty", inv.seller.name, inv.seller.tax_number,
           inv.seller.address.split(",")[0], inv.seller.country)
    _party(root, "AccountingCustomerParty", inv.buyer.name, inv.buyer.tax_number,
           inv.buyer.city)

    tax_total = _cac(root, "TaxTotal")
    _amount(tax_total, "TaxAmount", inv.tax_total, cur)
    for category, (base, tax) in sorted(inv.subtotals_by_category().items()):
        sub = _cac(tax_total, "TaxSubtotal")
        _amount(sub, "TaxableAmount", base, cur)
        _amount(sub, "TaxAmount", tax, cur)
        _tax_category(sub, "TaxCategory", category, rate_for(category))

    totals = _cac(root, "LegalMonetaryTotal")
    _amount(totals, "LineExtensionAmount", inv.net_total, cur)
    _amount(totals, "TaxExclusiveAmount", inv.net_total, cur)
    _amount(totals, "TaxInclusiveAmount", inv.gross_total, cur)
    _amount(totals, "PayableAmount", inv.gross_total, cur)

    for line in inv.lines:
        il = _cac(root, "InvoiceLine")
        _cbc(il, "ID", line.line_no)
        _cbc(il, "InvoicedQuantity", f"{line.quantity}", unitCode="PCE")
        _amount(il, "LineExtensionAmount", line.net_amount, cur)
        if line.discount_amount:
            lac = _cac(il, "AllowanceCharge")
            _cbc(lac, "ChargeIndicator", "false")
            _cbc(lac, "MultiplierFactorNumeric", f"{line.discount_pct}")
            _amount(lac, "Amount", line.discount_amount, cur)
        lt = _cac(il, "TaxTotal")
        _amount(lt, "TaxAmount", line.tax_amount, cur)
        _amount(lt, "RoundingAmount", line.total_amount, cur)
        item = _cac(il, "Item")
        _cbc(item, "Name", line.item.description)
        _cbc(_cac(item, "SellersItemIdentification"), "ID", line.item.item_code)
        _tax_category(item, "ClassifiedTaxCategory", line.item.tax_category, line.tax_rate)
        _amount(_cac(il, "Price"), "PriceAmount", line.item.unit_price, cur)

    return etree.tostring(root, pretty_print=True, xml_declaration=True, encoding="UTF-8")


def parse_totals(xml_bytes: bytes) -> dict:
    """Read the key totals back from the XML (used in tests to prove the XML
    matches the calculation engine)."""
    root = etree.fromstring(xml_bytes)
    ns = {"cbc": NS["cbc"], "cac": NS["cac"]}
    get = lambda path: root.findtext(path, namespaces=ns)
    return {
        "id": get("cbc:ID"),
        "type_code": get("cbc:InvoiceTypeCode"),
        "tax_total": get("cac:TaxTotal/cbc:TaxAmount"),
        "net_total": get("cac:LegalMonetaryTotal/cbc:TaxExclusiveAmount"),
        "payable": get("cac:LegalMonetaryTotal/cbc:PayableAmount"),
        "lines": len(root.findall("cac:InvoiceLine", ns)),
    }
