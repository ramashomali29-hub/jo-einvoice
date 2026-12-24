"""Checking outside invoices, called through a real MCP client in the same process."""
import asyncio
from datetime import date

from lxml import etree
from mcp import Client

import mcp_server
from einvoice.check import InvoiceInput, check_invoice

GOOD = {
    "number": "A-77", "issue_date": "2026-12-01", "seller_name": "Demo Co", "seller_tax_number": "12345678",
    "buyer_name": "Buyer LLC", "buyer_type": "B2B", "buyer_tax_number": "87654321",
    "lines": [{"description": "Laptop", "quantity": 2, "unit_price": 650, "discount_pct": 5,
               "stated_tax_rate": 16, "stated_net": 1235}],
    "stated_net_total": 1235, "stated_tax_total": 197.6, "stated_total": 1432.6,
}
TODAY = date(2026, 12, 31)


def call(tool, args):
    async def run():
        async with Client(mcp_server.server) as client:
            return await client.call_tool(tool, args)
    return asyncio.run(run())


def rules(**changes):
    return {f["rule"] for f in check_invoice(InvoiceInput(**{**GOOD, **changes}), TODAY)["findings"]}


def test_correct_invoice_passes():
    r = check_invoice(InvoiceInput(**GOOD), TODAY)
    assert r["passed"] and r["calculated"]["total"] == "1432.600"
    assert set(r["rules_not_checked"]) == {"JO-06", "JO-07", "JO-08"}


def test_each_problem_is_reported():
    assert rules(seller_tax_number=None) == {"JO-01"}
    assert rules(buyer_tax_number="") == {"JO-02"}
    assert rules(currency="USD") == {"JO-09"}
    assert rules(issue_date="2027-05-01") == {"JO-10"}
    assert rules(stated_total=1500) == {"JO-05"}
    line = GOOD["lines"][0]
    assert rules(lines=[{**line, "stated_tax_rate": 10}]) == {"JO-03"}
    assert rules(lines=[{**line, "stated_net": 1300}]) == {"JO-04"}


def test_check_through_mcp():
    r = call("check_invoice", {"invoice": {**GOOD, "buyer_tax_number": None}})
    assert not r.is_error
    assert r.structured_content["findings"][0]["rule"] == "JO-02"


def test_xml_only_for_a_valid_invoice():
    ok = call("build_invoice_xml", {"invoice": GOOD}).structured_content
    assert ok["created"] and etree.fromstring(ok["xml"].encode()).tag.endswith("Invoice")
    assert not call("build_invoice_xml", {"invoice": {**GOOD, "currency": "USD"}}).structured_content["created"]


def test_rules_are_listed():
    assert len(call("list_rules", {}).structured_content) == 11


def test_wrong_input_is_an_error():
    assert call("check_invoice", {"invoice": {**GOOD, "lines": []}}).is_error
