"""LangChain tools bound to one active Streamlit reconciliation session."""

import json

from langchain.tools import tool

from workflow import execute_tool


def make_recon_tools(context, trace):
    """Create Scout-style @tool functions without sharing one user's data globally."""

    def run(name, arguments):
        print(f"\nTOOL CALLED: {name}", flush=True)
        print(f"ARGUMENTS: {json.dumps(arguments)}", flush=True)

        try:
            result = execute_tool(name, arguments, context)
        except (ValueError, KeyError, TypeError) as exc:
            error = str(exc)
            trace.append({
                "tool": name,
                "arguments": arguments,
                "status": "error",
                "message": error,
            })
            output = json.dumps({"error": error})
        else:
            trace.append({
                "tool": name,
                "arguments": arguments,
                "status": "success",
            })
            output = json.dumps(result, default=str)

        print(f"TOOL RETURN [{name}]: {output}", flush=True)
        return output

    @tool
    def summarize_exceptions(top_n: int = 10) -> str:
        """Get counts, totals, and the largest differences for the current run.
        Use for questions about the whole run. Use lookup_transaction for one ID.
        """
        return run("summarize_exceptions", {"top_n": top_n})

    @tool
    def lookup_transaction(transaction_id: str) -> str:
        """Look up one transaction by its ID, match key, or result ID.
        Use when a reviewer asks about a specific transaction's amounts,
        discrepancy, spreadsheet rows, or review status.
        """
        return run("lookup_transaction", {"transaction_id": transaction_id})

    return [summarize_exceptions, lookup_transaction]