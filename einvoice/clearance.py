"""Clearance step: send the UBL XML to the tax authority and get it validated.

In Jordan's clearance model the invoice is sent to JoFotara, validated by
the Income and Sales Tax Department (ISTD), and returned with an official
QR code before it goes to the buyer.

`MockJoFotaraClient` simulates that round trip offline. A real client
would implement the same `submit()` interface against the live API, so the
rest of the pipeline does not change.
"""
from __future__ import annotations

import base64
import hashlib
import json
from dataclasses import dataclass
from typing import Optional, Protocol

from .models import Invoice
from .ubl import parse_totals


@dataclass
class ClearanceResult:
    accepted: bool
    clearance_id: Optional[str]
    qr_payload: Optional[str]
    message: str


class ClearanceClient(Protocol):
    def submit(self, invoice: Invoice, xml: bytes) -> ClearanceResult: ...


class MockJoFotaraClient:
    """Offline stand-in for the tax authority. It re-checks the XML totals
    against the invoice and rejects anything that does not match."""

    def __init__(self):
        self.submitted = set()

    def submit(self, invoice: Invoice, xml: bytes) -> ClearanceResult:
        if invoice.uuid in self.submitted:
            return ClearanceResult(False, None, None, "Duplicate submission (UUID already cleared)")

        totals = parse_totals(xml)
        if totals["payable"] != f"{invoice.gross_total:.3f}":
            return ClearanceResult(False, None, None, "XML payable amount does not match invoice")

        digest = hashlib.sha256(xml).hexdigest()
        clearance_id = f"SIM-{digest[:12].upper()}"
        qr = base64.b64encode(json.dumps({
            "seller_tax_no": invoice.seller.tax_number,
            "invoice_no": invoice.number,
            "uuid": invoice.uuid,
            "date": invoice.issue_date.isoformat(),
            "total": f"{invoice.gross_total:.3f}",
            "tax": f"{invoice.tax_total:.3f}",
            "xml_sha256": digest,
            "clearance_id": clearance_id,
        }, separators=(",", ":")).encode()).decode()

        self.submitted.add(invoice.uuid)
        return ClearanceResult(True, clearance_id, qr, "Cleared (simulated)")


def save_qr_png(payload: str, path) -> bool:
    """Save the QR as a PNG if the optional `qrcode` package is installed."""
    try:
        import qrcode  # type: ignore
    except ImportError:
        return False
    qrcode.make(payload).save(path)
    return True


def qr_png_bytes(payload: str):
    """QR as PNG bytes for display in the UI, or None if `qrcode` is missing."""
    try:
        import qrcode  # type: ignore
    except ImportError:
        return None
    import io
    buf = io.BytesIO()
    qrcode.make(payload).save(buf, format="PNG")
    return buf.getvalue()
