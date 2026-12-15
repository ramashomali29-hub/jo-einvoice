"""Streamlit dashboard for the Jordan e-Invoicing & GST Compliance Simulator.

Run with:  streamlit run app.py
"""
from __future__ import annotations

import io
import json
import tempfile
import zipfile
from datetime import date
from decimal import Decimal
from pathlib import Path

import pandas as pd
import streamlit as st

from einvoice.clearance import qr_png_bytes
from einvoice.ledger import ACCOUNTS, is_balanced, trial_balance
from einvoice.pipeline import run
from einvoice.report import write_excel
from einvoice.tax import TAX_CATEGORY_NAMES
from einvoice.validate import RULES

DATA = Path(__file__).resolve().parent / "data"
CSV_FILES = {"sales_orders": "sales_orders.csv", "customers": "customers.csv", "items": "items.csv"}

HOW_TO_FIX = {
    "JO-01": "Add the seller's tax number in the company master data.",
    "JO-02": "Add the buyer's tax number in the customer master data, or mark the customer as B2C.",
    "JO-03": "Check the item's tax category (S, Z or E).",
    "JO-04": "Recalculate the line: quantity x unit price - discount.",
    "JO-05": "Recalculate the invoice header from its lines.",
    "JO-06": "Remove the duplicate or fill the gap in the invoice sequence.",
    "JO-07": "Point the credit note to an existing invoice for the same customer.",
    "JO-08": "Reduce the returned quantity so it does not exceed what was invoiced.",
    "JO-09": "Issue the invoice in Jordanian Dinar (JOD).",
    "JO-10": "Correct the issue date; invoices cannot be dated in the future.",
    "JO-11": "Use a positive quantity and a non-negative price.",
}

STATUS_COLORS = {
    "CLEARED": "background-color: #DCFCE7; color: #166534; font-weight: 600",
    "BLOCKED": "background-color: #FEE2E2; color: #991B1B; font-weight: 600",
    "REJECTED": "background-color: #FEF3C7; color: #92400E; font-weight: 600",
}

st.set_page_config(page_title="Jordan e-Invoicing & GST Compliance", page_icon="🧾", layout="wide")

st.markdown(
    """
    <style>
    .flow {display:flex; gap:6px; align-items:stretch; flex-wrap:wrap; margin: 6px 0 18px 0;}
    .step {flex:1; min-width:120px; border:1px solid #CBD5E1; border-radius:10px; padding:10px 12px;
           background:#F8FAFC;}
    .step .n {font-size:26px; font-weight:700; color:#1F2A44; line-height:1.1;}
    .step .t {font-size:13px; color:#475569;}
    .step.ok {border-color:#86EFAC; background:#F0FDF4;}
    .step.bad {border-color:#FCA5A5; background:#FEF2F2;}
    .arrow {align-self:center; color:#94A3B8; font-size:20px;}
    </style>
    """,
    unsafe_allow_html=True,
)


# ---------------------------------------------------------------- data

def load_sample() -> dict:
    return {k: pd.read_csv(DATA / f, dtype=str, keep_default_na=False) for k, f in CSV_FILES.items()}


if "data" not in st.session_state:
    st.session_state.data = load_sample()
    st.session_state.editor_version = 0

company = json.loads((DATA / "company.json").read_text(encoding="utf-8"))

# ---------------------------------------------------------------- sidebar

with st.sidebar:
    st.title("🧾 JO e-Invoicing")
    st.caption("ERP → GST → Validation → UBL 2.1 → Clearance → Ledger → GST Return")
    st.markdown(f"**Seller:** {company['name']}  \n**Tax no.:** {company['tax_number']}  \n**Currency:** JOD")
    st.divider()
    if st.button("↺ Reset sample data", width="stretch"):
        st.session_state.data = load_sample()
        st.session_state.editor_version += 1
        st.rerun()
    st.info(
        "Clearance with the tax authority is **simulated offline**. "
        "This is a learning project, not a certified JoFotara integration. All data is fictional.",
        icon="ℹ️",
    )

st.title("Jordan e-Invoicing & GST Compliance Simulator")
st.caption("Turns ERP sales data into validated UBL 2.1 e-invoices and a reconciled General Sales Tax return.")

tab_dash, tab_inv, tab_val, tab_acc, tab_gst, tab_data = st.tabs(
    ["📊 Dashboard", "🧾 Invoices", "✅ Validation", "📒 Accounting", "🏛️ GST Return", "✏️ ERP Data"]
)

# ---------------------------------------------------------------- ERP data editor (runs first)

with tab_data:
    st.subheader("ERP extract")
    st.write(
        "Edit the data and every other tab updates instantly. Things to try: "
        "remove a B2B customer's tax number, return more items than were sold, "
        "or change an item's tax category."
    )
    v = st.session_state.editor_version
    st.markdown("**Sales orders & returns** (`doc_type`: INV = invoice, CRN = credit note)")
    orders = st.data_editor(st.session_state.data["sales_orders"], num_rows="dynamic",
                            width="stretch", key=f"orders_{v}")
    c1, c2 = st.columns(2)
    with c1:
        st.markdown("**Customers** (`customer_type`: B2B or B2C)")
        customers = st.data_editor(st.session_state.data["customers"], num_rows="dynamic",
                                   width="stretch", key=f"customers_{v}")
    with c2:
        st.markdown("**Items** (`tax_category`: S = 16%, Z = zero rated, E = exempt)")
        items = st.data_editor(st.session_state.data["items"], num_rows="dynamic",
                               width="stretch", key=f"items_{v}")

# ---------------------------------------------------------------- run the pipeline

workdir = Path(tempfile.mkdtemp(prefix="joeinv_"))
(workdir / "company.json").write_text(json.dumps(company), encoding="utf-8")
for name, df in {"sales_orders": orders, "customers": customers, "items": items}.items():
    df.fillna("").to_csv(workdir / CSV_FILES[name], index=False)

try:
    result = run(workdir, today=date.today())
except (ValueError, KeyError, ArithmeticError) as exc:
    for tab in (tab_dash, tab_inv, tab_val, tab_acc, tab_gst):
        with tab:
            st.error(f"The ERP data could not be processed: {exc}. Fix it in the ✏️ ERP Data tab.")
    st.stop()

invoices = result.invoices
cleared = result.cleared
blocked = [i for i in invoices if i.status == "BLOCKED"]
gst = result.gst
rec = result.reconciliation
n_orders = orders["order_id"].replace("", pd.NA).dropna().nunique()


def money(x) -> str:
    return f"{x:,.3f}"


# ---------------------------------------------------------------- dashboard

with tab_dash:
    m = st.columns(4)
    m[0].metric("Documents", len(invoices))
    m[1].metric("Cleared", len(cleared))
    m[2].metric("Blocked before submission", len(blocked))
    m[3].metric("Net GST due (JOD)", money(gst["net_output_tax"]))

    passed = len(invoices) - len(blocked)
    steps = [
        (n_orders, "ERP orders", ""),
        (len(invoices), "Invoices created", ""),
        (passed, "Passed validation", "bad" if blocked else "ok"),
        (len(cleared), "Cleared (simulated)", "ok"),
        (len(result.journal), "Journal lines posted", "ok" if is_balanced(result.journal) else "bad"),
        ("✓" if rec["reconciled"] else "✗", "GST reconciled", "ok" if rec["reconciled"] else "bad"),
    ]
    html = '<div class="flow">' + '<div class="arrow">→</div>'.join(
        f'<div class="step {cls}"><div class="n">{n}</div><div class="t">{t}</div></div>'
        for n, t, cls in steps) + "</div>"
    st.markdown(html, unsafe_allow_html=True)

    left, right = st.columns([3, 2])
    with left:
        st.subheader("Sales by tax category (cleared invoices, JOD)")
        chart = pd.DataFrame({
            "Category": ["Standard 16%", "Zero rated", "Exempt"],
            "Net sales": [float(gst["standard_sales"]), float(gst["zero_rated_sales"]),
                          float(gst["exempt_sales"])],
        }).set_index("Category")
        st.bar_chart(chart)
    with right:
        st.subheader("Needs attention")
        if not result.findings:
            st.success("All documents passed validation.")
        for f in result.findings:
            st.error(f"**{f.invoice}** · {f.rule}  \n{f.message}")

# ---------------------------------------------------------------- invoices

with tab_inv:
    table = pd.DataFrame([{
        "Number": i.number,
        "Type": "Credit note" if i.doc_type == "CRN" else "Tax invoice",
        "Date": i.issue_date.isoformat(),
        "Customer": i.buyer.name,
        "Buyer tax no.": i.buyer.tax_number or "—",
        "Net (JOD)": float(i.sign * i.net_total),
        "GST (JOD)": float(i.sign * i.tax_total),
        "Total (JOD)": float(i.sign * i.gross_total),
        "Status": i.status,
    } for i in invoices])
    styled = table.style.apply(lambda col: [STATUS_COLORS.get(v, "") for v in col], subset=["Status"]) \
                        .format({"Net (JOD)": "{:,.3f}", "GST (JOD)": "{:,.3f}", "Total (JOD)": "{:,.3f}"})
    st.dataframe(styled, width="stretch", hide_index=True)

    st.subheader("Invoice details")
    pick = st.selectbox("Choose a document", [i.number for i in invoices])
    inv = next(i for i in invoices if i.number == pick)

    a, b = st.columns([3, 1])
    with a:
        st.markdown(
            f"**{inv.number}** · {'Credit note' if inv.doc_type == 'CRN' else 'Tax invoice'} · "
            f"{inv.issue_date.isoformat()}  \n**Buyer:** {inv.buyer.name} "
            f"({inv.buyer.customer_type}, tax no. {inv.buyer.tax_number or '—'})"
            + (f"  \n**Credits invoice:** {inv.reference_invoice}" if inv.reference_invoice else "")
        )
        lines = pd.DataFrame([{
            "#": l.line_no, "Item": l.item.description,
            "Tax": TAX_CATEGORY_NAMES[l.item.tax_category],
            "Qty": float(l.quantity), "Unit price": float(l.item.unit_price),
            "Discount %": float(l.discount_pct), "Net": float(l.net_amount),
            "GST": float(l.tax_amount), "Total": float(l.total_amount),
        } for l in inv.lines])
        st.dataframe(lines.style.format({**{c: "{:,.3f}" for c in ["Unit price", "Net", "GST", "Total"]},
                                         "Qty": "{:g}", "Discount %": "{:g}"}),
                     width="stretch", hide_index=True)
        t = st.columns(3)
        t[0].metric("Net", money(inv.net_total))
        t[1].metric("GST", money(inv.tax_total))
        t[2].metric("Total payable", money(inv.gross_total))
    with b:
        if inv.status == "CLEARED":
            st.success(f"Cleared  \n`{inv.clearance_id}`")
            png = qr_png_bytes(inv.qr_payload)
            if png:
                st.image(png, caption="QR (simulated)", width="stretch")
        elif inv.status == "BLOCKED":
            st.error("Blocked before submission")
            for f in (f for f in result.findings if f.invoice == inv.number):
                st.caption(f"{f.rule}: {f.message}")
        else:
            st.warning(inv.status)

    if inv.number in result.xml:
        xml = result.xml[inv.number]
        with st.expander("View UBL 2.1 XML"):
            st.code(xml.decode("utf-8"), language="xml")
        st.download_button("⬇ Download XML", xml, file_name=f"{inv.number}.xml", mime="application/xml")

# ---------------------------------------------------------------- validation

with tab_val:
    st.subheader("Pre-submission compliance checks")
    st.write("Invoices that fail any rule are blocked locally, so they never reach the tax authority.")
    failed = {}
    for f in result.findings:
        failed.setdefault(f.rule, []).append(f.invoice)
    rules = pd.DataFrame([{
        "Rule": r, "Check": desc,
        "Result": "❌ Failed" if r in failed else "✅ Passed",
        "Documents": ", ".join(failed.get(r, [])) or "—",
    } for r, desc in RULES.items()])
    st.dataframe(rules, width="stretch", hide_index=True)

    if result.findings:
        st.subheader("How to fix")
        for f in result.findings:
            st.error(f"**{f.invoice} · {f.rule}**: {f.message}  \n👉 {HOW_TO_FIX[f.rule]}")

# ---------------------------------------------------------------- accounting

with tab_acc:
    st.subheader("Journal entries")
    st.caption("Each cleared invoice posts Dr Accounts Receivable / Cr Revenue / Cr GST Payable. "
               "Credit notes post the reverse.")
    journal = pd.DataFrame([{
        "Entry": j.entry_id, "Date": j.date, "Account": j.account,
        "Account name": ACCOUNTS[j.account], "Description": j.description,
        "Debit": float(j.debit), "Credit": float(j.credit),
    } for j in result.journal])
    st.dataframe(journal.style.format({"Debit": "{:,.3f}", "Credit": "{:,.3f}"}),
                 width="stretch", hide_index=True)

    st.subheader("Trial balance")
    tb = trial_balance(result.journal)
    tbdf = pd.DataFrame([{"Account": a, "Name": ACCOUNTS[a], "Debit": float(v["debit"]),
                          "Credit": float(v["credit"])} for a, v in tb.items()])
    st.dataframe(tbdf.style.format({"Debit": "{:,.3f}", "Credit": "{:,.3f}"}),
                 width="stretch", hide_index=True)
    total_dr = sum((v["debit"] for v in tb.values()), Decimal(0))
    total_cr = sum((v["credit"] for v in tb.values()), Decimal(0))
    if is_balanced(result.journal):
        st.success(f"Balanced: total debits = total credits = {money(total_dr)} JOD")
    else:
        st.error(f"Not balanced: debits {money(total_dr)} vs credits {money(total_cr)}")

# ---------------------------------------------------------------- GST return

with tab_gst:
    st.subheader("General Sales Tax return (output tax)")
    rows = [
        ("Taxable sales, standard rated 16%", gst["standard_sales"]),
        ("Output GST on standard-rated sales", gst["standard_tax"]),
        ("Zero-rated sales", gst["zero_rated_sales"]),
        ("Exempt sales", gst["exempt_sales"]),
        ("Credit notes: sales reversed", -gst["credit_note_sales"]),
        ("Credit notes: GST reversed", -gst["credit_note_tax"]),
        ("NET OUTPUT GST DUE", gst["net_output_tax"]),
    ]
    st.dataframe(pd.DataFrame([{"Line": l, "Amount (JOD)": float(v)} for l, v in rows])
                 .style.format({"Amount (JOD)": "{:,.3f}"}), width="stretch", hide_index=True)

    st.subheader("Reconciliation with the general ledger")
    r = st.columns(3)
    r[0].metric("GST per return", money(rec["return_net_output_tax"]))
    r[1].metric("GST Payable per ledger", money(rec["ledger_gst_payable"]))
    r[2].metric("Difference", money(rec["difference"]))
    if rec["reconciled"]:
        st.success("Reconciled: the tax on the return matches the books.")
    else:
        st.error("Mismatch between the return and the ledger. Investigate before filing.")

# ---------------------------------------------------------------- downloads

with st.sidebar:
    st.divider()
    st.subheader("Downloads")
    xlsx_path = workdir / "compliance_report.xlsx"
    write_excel(xlsx_path, invoices, result.findings, result.journal, gst, rec)
    st.download_button("⬇ Excel compliance report", xlsx_path.read_bytes(),
                       file_name="compliance_report.xlsx", width="stretch",
                       mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for inv in cleared:
            z.writestr(f"{inv.number}.xml", result.xml[inv.number])
    st.download_button("⬇ Cleared XML invoices (.zip)", buf.getvalue(),
                       file_name="ubl_invoices.zip", mime="application/zip", width="stretch")
