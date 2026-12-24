"""Test the three agents on the fictional invoices in samples/.

    python evals/run_evals.py --delay 15     # wait between invoices (free-tier rate limits)

Reported for each invoice:
  fields   printed values that the reader copied correctly
  verdict  the status and the exact set of failed rules are right
"""
import argparse
import json
import sys
import time
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

TODAY = date(2026, 12, 31)  # fixed, so the "future date" sample does not change


def grade(expected, report):
    """Return (correct fields, all fields, verdict)."""
    right = sum(report["reading"].get(k) == v for k, v in expected["fields"].items())
    verdict = (report["status"] == expected["status"]
               and {f["rule"] for f in report["findings"]} == set(expected["rules"]))
    return right, len(expected["fields"]), verdict


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--delay", type=float, default=0)
    args = p.parse_args()
    from einvoice.assistant import review_invoice
    from einvoice.llm import llm_settings
    provider, model, _ = llm_settings()

    samples = ROOT / "samples"
    rows, fields_ok, fields_all = [], 0, 0
    for i, (name, expected) in enumerate(json.loads((samples / "expected.json").read_text(encoding="utf-8")).items()):
        if i:
            time.sleep(args.delay)
        start = time.time()
        try:
            report = review_invoice((samples / name).read_bytes(), today=TODAY)
        except Exception as e:  # quota or network: reported, not counted as a wrong answer
            print(f"ERROR  {name}  {type(e).__name__}")
            rows.append({"file": name, "error": type(e).__name__})
            continue
        right, total, verdict = grade(expected, report)
        fields_ok, fields_all = fields_ok + right, fields_all + total
        rules = ",".join(sorted({f["rule"] for f in report["findings"]})) or "-"
        print(f"{'ok' if verdict else 'WRONG':6} {name}  fields {right}/{total}  {report['status']}  {rules}")
        report.pop("xml")
        rows.append({"file": name, "verdict": verdict, "fields": f"{right}/{total}",
                     "seconds": round(time.time() - start, 1), **report})
    done = [r for r in rows if "error" not in r]
    summary = {"model": f"{provider}/{model}", "invoices": len(rows), "errors": len(rows) - len(done),
               "correct_verdicts": sum(r["verdict"] for r in done), "correct_fields": f"{fields_ok}/{fields_all}",
               "explanations_by_model": sum(any(t.get("written_by") == "model" for t in r["trace"]) for r in done)}
    print(json.dumps(summary, indent=2))
    out = ROOT / "evals" / "results"
    out.mkdir(exist_ok=True)
    path = out / f"{datetime.now():%Y%m%d_%H%M%S}.json"
    path.write_text(json.dumps({"summary": summary, "rows": rows}, ensure_ascii=False, indent=2), encoding="utf-8")
    print("Saved", path.relative_to(ROOT))


if __name__ == "__main__":
    main()
