from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from lxml import etree

from einvoice import erp
from einvoice.clearance import MockJoFotaraClient
from einvoice.ledger import is_balanced, post_invoice, trial_balance
from einvoice.models import Company, Customer, Invoice, InvoiceLine, Item
from einvoice.pipeline import run
from einvoice.tax import money, tax_amount
from einvoice.ubl import build_invoice_xml, parse_totals
from einvoice.validate import validate_batch, validate_invoice

DATA = Path(__file__).resolve().parent.parent / "data"
TODAY = date(2026, 12, 31)

SELLER = Company("Demo Co", "12345678", "Amman, Jordan")
B2B = Customer("C1", "Buyer LLC", "B2B", "87654321", "Amman")
LAPTOP = Item("LAP", "Laptop", Decimal("650.000"), "S")
RACK = Item("EXP", "Export rack", Decimal("2400.000"), "Z")
CONSULT = Item("MED", "Consultation", Decimal("50.000"), "E")


def make_invoice(lines, number="INV-2026-0001", buyer=B2B, doc_type="INV", ref=None):
    inv = Invoice(number, erp.make_uuid(SELLER.tax_number, number), date(2026, 12, 1),
                  doc_type, SELLER, buyer, "SO-TEST", reference_invoice=ref)
    for i, (item, qty, disc) in enumerate(lines, start=1):
        inv.lines.append(InvoiceLine(i, item, Decimal(qty), Decimal(disc)))
    return inv


# ---------- tax engine ----------

def test_standard_rate_is_16_percent():
    assert tax_amount(Decimal("100"), "S") == Decimal("16.000")


def test_zero_rated_and_exempt_carry_no_tax():
    assert tax_amount(Decimal("100"), "Z") == Decimal("0.000")
    assert tax_amount(Decimal("100"), "E") == Decimal("0.000")


def test_jod_rounds_to_three_decimals_half_up():
    assert money("1.0005") == Decimal("1.001")
    assert money("1.0004") == Decimal("1.000")


def test_unknown_tax_category_raises():
    with pytest.raises(ValueError):
        tax_amount(Decimal("10"), "X")


def test_line_discount_applied_before_tax():
    inv = make_invoice([(LAPTOP, "3", "5")])
    line = inv.lines[0]
    assert line.net_amount == Decimal("1852.500")   # 1950 - 5%
    assert line.tax_amount == Decimal("296.400")    # 16% of the discounted amount
    assert inv.gross_total == Decimal("2148.900")


def test_mixed_categories_subtotals():
    inv = make_invoice([(LAPTOP, "1", "0"), (RACK, "1", "0"), (CONSULT, "2", "0")])
    subs = inv.subtotals_by_category()
    assert subs["S"] == (Decimal("650.000"), Decimal("104.000"))
    assert subs["Z"] == (Decimal("2400.000"), Decimal("0.000"))
    assert subs["E"] == (Decimal("100.000"), Decimal("0.000"))
    assert inv.tax_total == Decimal("104.000")


# ---------- UBL 2.1 XML ----------

def test_xml_totals_match_engine():
    inv = make_invoice([(LAPTOP, "2", "10"), (RACK, "1", "0")])
    totals = parse_totals(build_invoice_xml(inv))
    assert totals["payable"] == f"{inv.gross_total:.3f}"
    assert totals["tax_total"] == f"{inv.tax_total:.3f}"
    assert totals["lines"] == 2
    assert totals["type_code"] == "388"


def test_credit_note_has_type_381_and_billing_reference():
    crn = make_invoice([(LAPTOP, "1", "0")], number="CRN-2026-0001", doc_type="CRN",
                       ref="INV-2026-0001")
    xml = build_invoice_xml(crn)
    root = etree.fromstring(xml)
    ns = {"cbc": "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2",
          "cac": "urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"}
    assert root.findtext("cbc:InvoiceTypeCode", namespaces=ns) == "381"
    assert root.findtext("cac:BillingReference/cac:InvoiceDocumentReference/cbc:ID",
                         namespaces=ns) == "INV-2026-0001"


def test_exempt_line_carries_exemption_reason():
    xml = build_invoice_xml(make_invoice([(CONSULT, "1", "0")])).decode()
    assert "<cbc:TaxExemptionReason>" in xml


def test_uuid_is_deterministic():
    assert erp.make_uuid("1", "INV-1") == erp.make_uuid("1", "INV-1")
    assert erp.make_uuid("1", "INV-1") != erp.make_uuid("1", "INV-2")


# ---------- validation ----------

def test_b2b_without_tax_number_is_blocked():
    buyer = Customer("C9", "No Tax LLC", "B2B", None, "Irbid")
    rules = {f.rule for f in validate_invoice(make_invoice([(LAPTOP, "1", "0")], buyer=buyer), TODAY)}
    assert "JO-02" in rules


def test_b2c_without_tax_number_is_allowed():
    buyer = Customer("C3", "Walk-in", "B2C", None, "Amman")
    assert validate_invoice(make_invoice([(LAPTOP, "1", "0")], buyer=buyer), TODAY) == []


def test_future_dated_invoice_is_blocked():
    rules = {f.rule for f in validate_invoice(make_invoice([(LAPTOP, "1", "0")]), date(2026, 11, 1))}
    assert "JO-10" in rules


def test_credit_note_cannot_exceed_invoiced_quantity():
    inv = make_invoice([(LAPTOP, "2", "0")])
    crn = make_invoice([(LAPTOP, "3", "0")], number="CRN-2026-0001", doc_type="CRN",
                       ref="INV-2026-0001")
    assert "JO-08" in {f.rule for f in validate_batch([inv, crn], TODAY)}


def test_credit_note_must_reference_existing_invoice():
    crn = make_invoice([(LAPTOP, "1", "0")], number="CRN-2026-0001", doc_type="CRN",
                       ref="INV-2026-0999")
    assert "JO-07" in {f.rule for f in validate_batch([crn], TODAY)}


def test_numbering_gap_is_detected():
    a = make_invoice([(LAPTOP, "1", "0")], number="INV-2026-0001")
    b = make_invoice([(LAPTOP, "1", "0")], number="INV-2026-0003")
    assert "JO-06" in {f.rule for f in validate_batch([a, b], TODAY)}


# ---------- clearance ----------

def test_clearance_rejects_duplicate_submission():
    client = MockJoFotaraClient()
    inv = make_invoice([(LAPTOP, "1", "0")])
    xml = build_invoice_xml(inv)
    assert client.submit(inv, xml).accepted
    assert not client.submit(inv, xml).accepted


def test_clearance_rejects_tampered_xml():
    inv = make_invoice([(LAPTOP, "1", "0")])
    xml = build_invoice_xml(inv).replace(b">754.000<", b">700.000<")
    assert not MockJoFotaraClient().submit(inv, xml).accepted


# ---------- ledger ----------

def test_invoice_journal_is_balanced_and_correct():
    inv = make_invoice([(LAPTOP, "1", "0"), (RACK, "1", "0")])
    journal = post_invoice(inv)
    assert is_balanced(journal)
    tb = trial_balance(journal)
    assert tb["1100"]["debit"] == Decimal("3154.000")
    assert tb["4000"]["credit"] == Decimal("650.000")
    assert tb["4010"]["credit"] == Decimal("2400.000")
    assert tb["2200"]["credit"] == Decimal("104.000")


def test_credit_note_reverses_the_entry():
    crn = make_invoice([(LAPTOP, "1", "0")], number="CRN-2026-0001", doc_type="CRN",
                       ref="INV-2026-0001")
    tb = trial_balance(post_invoice(crn))
    assert tb["1100"]["credit"] == Decimal("754.000")
    assert tb["2200"]["debit"] == Decimal("104.000")


# ---------- end to end ----------

def test_full_pipeline_on_sample_data(tmp_path):
    r = run(DATA, tmp_path, today=TODAY)
    status = {i.number: i.status for i in r.invoices}
    assert status["INV-2026-0004"] == "BLOCKED"   # B2B without tax number
    assert status["CRN-2026-0002"] == "BLOCKED"   # returns more than was sold
    assert status["INV-2026-0001"] == "CLEARED"
    assert r.gst["standard_tax"] == Decimal("454.960")
    assert r.gst["net_output_tax"] == Decimal("426.160")
    assert r.reconciliation["reconciled"] is True
    assert (tmp_path / "compliance_report.xlsx").exists()
    assert len(list((tmp_path / "xml").glob("*.xml"))) == len(r.cleared)


def test_unknown_customer_gives_clear_error(tmp_path):
    for f in ("company.json", "customers.csv", "items.csv"):
        (tmp_path / f).write_text((DATA / f).read_text())
    (tmp_path / "sales_orders.csv").write_text(
        "order_id,order_date,customer_id,item_code,quantity,discount_pct,doc_type,reference_invoice\n"
        "SO-1,2026-12-01,C999,LAP-01,1,0,INV,\n")
    with pytest.raises(ValueError, match="unknown customer"):
        run(tmp_path, today=TODAY)
