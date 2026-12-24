"""The three agents with a scripted model: no API key and no network needed."""
import io
import json
from datetime import date
from pathlib import Path

import pytest
from PIL import Image

from einvoice.assistant import Explanation, Meaning, Reading, review_invoice
from einvoice.files import FileError, page_images

ROOT = Path(__file__).resolve().parent.parent
TODAY = date(2026, 12, 31)
SAMPLE = (ROOT / "samples" / "03_wrong_tax_total.png").read_bytes()

GOOD = dict(document_type="invoice", number="7", issue_date="2026-12-10", seller_name="البائع", seller_tax_number="123",
            buyer_name="شركة", buyer_tax_number="456", currency="JOD",
            lines=[dict(description="لابتوب", quantity=2, unit_price=500, tax_rate=16, net_amount=1000)],
            net_total=1000, tax_total=160, total=1160)
WRONG = {**GOOD, "tax_total": 150, "total": 1150}
B2B = Meaning(buyer_type="B2B", tax_categories=["S"], reason="شركة")


def explain(*rules, summary="شرح", problem="مشكلة", fix="حل"):
    return Explanation(summary=summary, findings=[dict(rule=r, problem=problem, fix=fix) for r in rules])


class ScriptedLLM:
    """Answers each agent from its own list and records what it was sent."""

    def __init__(self, readings, meanings=(B2B,) * 3, explanations=()):
        self.answers = {Reading: [Reading(**r) for r in readings], Meaning: list(meanings),
                        Explanation: list(explanations)}
        self.sent = []

    def with_structured_output(self, schema, method=None):
        outer = self

        class Agent:
            def invoke(self, messages):
                outer.sent.append((schema, messages))
                return outer.answers[schema].pop(0)
        return Agent()


def review(llm):
    return review_invoice(SAMPLE, llm=llm, today=TODAY)


def test_correct_invoice_passes_and_gives_xml():
    r = review(ScriptedLLM([GOOD], explanations=[explain()]))
    assert r["status"] == "passed" and "<cbc:ID>7</cbc:ID>" in r["xml"]
    assert [t["agent"] for t in r["trace"]] == ["reader", "checker", "explainer"]


def test_wrong_amount_is_confirmed_by_a_second_look():
    r = review(ScriptedLLM([WRONG, WRONG], explanations=[explain("JO-05")]))
    assert r["status"] == "problems" and {f["rule"] for f in r["findings"]} == {"JO-05"}
    assert [t["agent"] for t in r["trace"]] == ["reader", "checker", "reader", "checker", "explainer"]
    assert r["trace"][2]["changed"] is False


def test_misread_digit_is_corrected_by_the_second_look():
    r = review(ScriptedLLM([WRONG, GOOD], explanations=[explain()]))
    assert r["status"] == "passed" and r["trace"][2]["changed"] is True


def test_second_look_does_not_reveal_the_expected_amount():
    llm = ScriptedLLM([WRONG, WRONG], explanations=[explain("JO-05")])
    review(llm)
    prompts = [m[-1][1][0]["text"] for schema, m in llm.sent if schema is Reading]
    assert len(prompts) == 2 and "160" not in prompts[1]


@pytest.mark.parametrize("printed,code", [
    ("دينار", "JOD"), ("دينار أردني", "JOD"), ("د.أ.", "JOD"), ("jod", "JOD"), ("$", "USD"),
    ("دينار كويتي", "دينار كويتي"), ("", None), (None, None),
])
def test_currency_names_become_codes(printed, code):
    assert Reading(**{**GOOD, "currency": printed}).currency == code


def test_missing_tax_number_needs_no_second_look():
    r = review(ScriptedLLM([{**GOOD, "buyer_tax_number": None}], explanations=[explain("JO-02")]))
    assert {f["rule"] for f in r["findings"]} == {"JO-02"} and len(r["trace"]) == 3


def test_zero_tax_without_a_reason_is_reported():
    line = {**GOOD["lines"][0], "tax_rate": 0}
    r = review(ScriptedLLM([{**GOOD, "lines": [line], "tax_total": 0, "total": 1000}] * 2,
                           explanations=[explain("JO-03", "JO-05")]))
    assert {f["rule"] for f in r["findings"]} == {"JO-03", "JO-05"}


def test_unreadable_lines_are_incomplete_not_passed():
    bad = {**GOOD, "lines": [{"description": "x", "quantity": None, "unit_price": 5}]}
    r = review(ScriptedLLM([bad, bad]))
    assert r["status"] == "incomplete" and "lines" in r["missing"] and r["explanation"] is None


def test_missing_date_is_incomplete_not_passed():
    r = review(ScriptedLLM([{**GOOD, "issue_date": None}], explanations=[explain()]))
    assert r["status"] == "incomplete" and r["xml"] is None


def test_other_documents_are_not_checked():
    r = review(ScriptedLLM([dict(document_type="other")]))
    assert r["status"] == "not_an_invoice" and len(r["trace"]) == 1


@pytest.mark.parametrize("bad", [
    explain(),                                       # hides the problem
    explain("JO-05", "JO-01"),                       # adds a problem
    explain("JO-05", problem="الضريبة الصحيحة 999"),   # invents an amount
])
def test_unreliable_explanation_is_replaced(bad):
    r = review(ScriptedLLM([WRONG, WRONG], explanations=[bad]))
    assert r["trace"][-1]["written_by"] == "template"
    assert [f["rule"] for f in r["explanation"]["findings"]] == ["JO-05"]


def test_explanation_may_state_the_difference():
    r = review(ScriptedLLM([WRONG, WRONG], explanations=[explain("JO-05", problem="الضريبة 150 وهي أقل بمقدار 10 من ١٦٠")]))
    assert r["trace"][-1]["written_by"] == "model"


def test_explainer_never_sees_the_invoice_image():
    llm = ScriptedLLM([WRONG, WRONG], explanations=[explain("JO-05")])
    review(llm)
    content = next(m[-1][1] for schema, m in llm.sent if schema is Explanation)
    assert isinstance(content, str) and "لابتوب" not in content


# ---------- files ----------

def test_pdf_and_images_become_jpeg_pages():
    for name in ("02_missing_buyer_tax_number.pdf", "06_tilted_scan.jpg", "01_correct_ar.png"):
        pages = page_images((ROOT / "samples" / name).read_bytes())
        assert len(pages) == 1 and pages[0].startswith(b"\xff\xd8\xff")


def test_location_data_is_removed_from_photos():
    exif = Image.Exif()
    exif[0x010E] = "secret place"
    buf = io.BytesIO()
    Image.new("RGB", (50, 50)).save(buf, "JPEG", exif=exif)
    assert b"secret place" in buf.getvalue() and b"secret place" not in page_images(buf.getvalue())[0]


@pytest.mark.parametrize("data", [b"hello", b"%PDF-1.4 broken", b"\x89PNG\r\n\x1a\nbroken", b"%PDF" + b"0" * 10_500_000])
def test_bad_files_are_rejected(data):
    with pytest.raises(FileError):
        page_images(data)


def test_samples_match_their_expected_file():
    expected = json.loads((ROOT / "samples" / "expected.json").read_text(encoding="utf-8"))
    assert set(expected) == {p.name for p in (ROOT / "samples").glob("0*")}
