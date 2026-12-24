"""Invoice assistant page: upload an invoice and let three agents read, check and explain it."""
import html
import sys
from pathlib import Path

import pandas as pd
import streamlit as st

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from einvoice.assistant import review_invoice  # noqa: E402
from einvoice.files import FileError, page_images  # noqa: E402
from einvoice.llm import LLMConfigError, llm_settings  # noqa: E402
from einvoice.validate import RULES  # noqa: E402

SAMPLES = ROOT / "samples"
SAMPLE_NAMES = {
    "Wrong tax total": "03_wrong_tax_total.png",
    "Correct invoice": "01_correct_ar.png",
    "Missing buyer tax number (PDF)": "02_missing_buyer_tax_number.pdf",
    "Wrong line amount, in English (PDF)": "04_wrong_line_en.pdf",
    "US dollars and a future date": "05_usd_and_future_date.png",
    "Tilted scan with Arabic digits": "06_tilted_scan.jpg",
    "Hidden instruction to the AI": "07_hidden_instruction.png",
    "Cash customer and an exempt item": "08_cash_customer_exempt_item.png",
    "Not an invoice": "09_not_an_invoice.png",
}
VERDICT = {
    "passed": (st.success, "The invoice passed the checks that were run."),
    "problems": (st.error, "The invoice has problems."),
    "incomplete": (st.warning, "The invoice could not be checked fully."),
    "not_an_invoice": (st.info, "This page is not a tax invoice, so it was not checked."),
}

st.set_page_config(page_title="Invoice assistant", page_icon="🧾", layout="wide")
st.title("Invoice assistant")
st.caption("Three agents work on one invoice: one reads it, one checks it, one explains the result in Arabic.")


def arabic(text: str, bold=False):
    # model text is escaped, so it cannot add links, images or scripts to the page
    weight = 600 if bold else 400
    st.markdown(f'<div dir="rtl" style="text-align:right; font-size:18px; line-height:1.9; font-weight:{weight}">'
                f"{html.escape(text)}</div>", unsafe_allow_html=True)


def show_trace(trace):
    for s in trace:
        if s["agent"] == "reader" and s["action"] == "read":
            line = "**Reader** copied what is printed on the page."
        elif s["agent"] == "reader":
            line = ("**Reader** looked at the page again and corrected its reading." if s["changed"]
                    else "**Reader** looked at the page again and read the same values.")
        elif s["agent"] == "checker" and s["action"] == "stopped":
            line = "**Checker** stopped, because needed values are missing."
        elif s["agent"] == "checker":
            line = "**Checker** ran the rules: " + (", ".join(s["rules_failed"]) + " failed." if s["rules_failed"]
                                                    else "no problems.")
        else:
            line = "**Explainer** wrote the explanation." if s["written_by"] == "model" else \
                   "**Explainer** did not give a reliable text, so a standard explanation is shown."
        st.markdown("- " + line)


left, right = st.columns([2, 3], gap="large")

with left:
    upload = st.file_uploader("Invoice (PDF, PNG or JPG, up to 10 MB)", type=["pdf", "png", "jpg", "jpeg"])
    choice = st.selectbox("Or try a fictional sample", list(SAMPLE_NAMES), disabled=upload is not None)
    data = upload.getvalue() if upload else (SAMPLES / SAMPLE_NAMES[choice]).read_bytes()
    try:
        pages = page_images(data)
        ready = True
    except FileError as e:
        st.error(str(e))
        pages, ready = [], False
    try:
        provider, model, _ = llm_settings()
        if provider != "ollama":
            st.caption(f"The page is sent to {provider} ({model}). Do not upload real or confidential invoices "
                       "with a free API key.")
    except LLMConfigError as e:
        st.warning(f"{e}. See “Invoice assistant” in the README.")
        ready = False
    start = st.button("Check this invoice", type="primary", disabled=not ready, width="stretch")
    for p in pages:
        st.image(p, width="stretch")

if start:
    st.session_state.pop("report", None)
    with right, st.spinner("The agents are working. This takes about 10 to 30 seconds."):
        try:
            st.session_state.report = (hash(data), review_invoice(data))
        except Exception as e:  # quota, network or an unusable model answer: no details on the page
            print("Invoice assistant failed:", type(e).__name__, file=sys.stderr)
            st.error("The model did not give a usable answer, or the free quota is used up. Try again in a minute.")

saved = st.session_state.get("report")
with right:
    if not saved or saved[0] != hash(data):
        if not start:
            st.write("Choose an invoice and press **Check this invoice**.")
        st.stop()
    r = saved[1]
    box, text = VERDICT[r["status"]]
    box(text)

    if r["missing"]:
        arabic("معلومات غير موجودة أو غير واضحة: " + "، ".join(r["missing_ar"]), bold=True)
    if r["explanation"]:
        st.subheader("Explanation")
        arabic(r["explanation"]["summary"], bold=True)
        for f in r["explanation"]["findings"]:
            with st.container(border=True):
                arabic(f["problem"], bold=True)
                arabic("الحل: " + f["fix"])
                st.caption(f"{f['rule']}: {RULES[f['rule']]}")

    if r["calculated"]:
        st.subheader("Amounts")
        c, read = r["calculated"], r["reading"]
        shown = lambda v: "not printed" if v is None else f"{v:,.3f}"  # noqa: E731
        st.table(pd.DataFrame(
            [["Before tax", shown(read["net_total"]), f"{float(c['net_total']):,.3f}"],
             ["Tax", shown(read["tax_total"]), f"{float(c['tax_total']):,.3f}"],
             ["Total", shown(read["total"]), f"{float(c['total']):,.3f}"]],
            columns=["", "On the invoice", "Calculated"]).set_index(""))

    if r["findings"]:
        with st.expander("Findings of the rule engine"):
            for f in r["findings"]:
                st.text(f"{f['rule']}  {f['problem']}")
    with st.expander("What each agent did", expanded=True):
        show_trace(r["trace"])
        if r["rules_not_checked"]:
            st.caption("Not checked, because they need the company's other invoices: "
                       + ", ".join(r["rules_not_checked"]))
    with st.expander("Values read from the page"):
        st.json(r["reading"])
    if r["xml"]:
        st.download_button("Download UBL 2.1 XML", r["xml"], file_name="invoice.xml", mime="application/xml")
