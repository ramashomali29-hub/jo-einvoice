"""Command line entry point:  python -m einvoice --data data --out output"""
import argparse
from pathlib import Path

from .pipeline import run
from .validate import RULES


def main():
    ap = argparse.ArgumentParser(description="Jordan e-invoicing & GST compliance simulator")
    ap.add_argument("--data", default="data", help="folder with the ERP extract")
    ap.add_argument("--out", default="output", help="folder for XML, QR codes and reports")
    args = ap.parse_args()

    r = run(Path(args.data), Path(args.out))

    print(f"\nProcessed {len(r.invoices)} documents from the ERP extract\n")
    print(f"{'Number':<16}{'Customer':<26}{'Total JOD':>12}  Status")
    print("-" * 66)
    for i in r.invoices:
        print(f"{i.number:<16}{i.buyer.name[:24]:<26}{i.sign * i.gross_total:>12,.3f}  {i.status}")

    if r.findings:
        print("\nValidation findings (blocked before submission):")
        for f in r.findings:
            print(f"  [{f.rule}] {f.invoice}: {f.message}  ({RULES[f.rule]})")

    g = r.gst
    print("\nGST return (output tax)")
    print(f"  Standard-rated sales   {g['standard_sales']:>12,.3f}")
    print(f"  Output GST at 16%      {g['standard_tax']:>12,.3f}")
    print(f"  Zero-rated sales       {g['zero_rated_sales']:>12,.3f}")
    print(f"  Exempt sales           {g['exempt_sales']:>12,.3f}")
    print(f"  Credit notes (GST)     {-g['credit_note_tax']:>12,.3f}")
    print(f"  Net output GST due     {g['net_output_tax']:>12,.3f}")
    rec = r.reconciliation
    print(f"\nLedger reconciliation: {'OK' if rec['reconciled'] else 'MISMATCH'} "
          f"(difference {rec['difference']:.3f})")
    print(f"\nOutputs written to: {Path(args.out).resolve()}")


if __name__ == "__main__":
    main()
