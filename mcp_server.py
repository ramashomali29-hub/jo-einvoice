"""MCP server: gives any MCP client (Claude Desktop, VS Code, ...) the e-invoicing tools.

    python mcp_server.py      # the client starts it and talks to it over stdin/stdout

All tools are read-only: nothing is saved or sent to the tax authority.
Nothing may print to stdout, because that is the protocol channel.
"""
from typing import Any

from mcp.server import MCPServer
from mcp.types import ToolAnnotations

from einvoice import check
from einvoice.check import InvoiceInput
from einvoice.validate import RULES

server = MCPServer(
    "jordan-einvoice",
    instructions=(
        "Checks Jordan sales invoices against 11 compliance rules and builds UBL 2.1 XML. "
        "Copy amounts exactly as printed into the stated_ fields; do not correct them, because the check "
        "looks for mistakes. Ask the user for missing facts instead of guessing them. "
        "This is a simulation: it is not connected to JoFotara and not certified."
    ),
)
READ_ONLY = ToolAnnotations(read_only_hint=True, open_world_hint=False)


@server.tool(title="List the invoice rules", annotations=READ_ONLY)
def list_rules() -> dict[str, str]:
    """List the 11 compliance rules by code."""
    return RULES


@server.tool(title="Check an invoice", annotations=READ_ONLY)
def check_invoice(invoice: InvoiceInput) -> dict[str, Any]:
    """Check one Jordan invoice: missing tax numbers, wrong tax rate, currency, date and wrong amounts.

    Returns the problems found and the correct amounts. Rules that need the company's other
    invoices (numbering and credit notes) are listed as not checked.
    """
    return check.check_invoice(invoice)


@server.tool(title="Build the e-invoice XML", annotations=READ_ONLY)
def build_invoice_xml(invoice: InvoiceInput) -> dict[str, Any]:
    """Build UBL 2.1 XML for an invoice that passes the check. Simulation only, nothing is submitted."""
    return check.invoice_xml(invoice)


if __name__ == "__main__":
    server.run()
