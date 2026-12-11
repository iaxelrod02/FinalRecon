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
    def validate_and_clean() -> str:
        """Validate and standardize BOTH uploaded worksheets using the selected UI mapping and date format. Call before match_records. Takes no arguments and never edits source files."""
        return run("validate_and_clean", {})

    @tool
    def match_records() -> str:
        """Match validated source and reporting records under the active UI rules. Call after validate_and_clean. Returns real counts; never invent a match or change thresholds."""
        return run("match_records", {})

    @tool
    def summarize_exceptions(top_n: int = 10) -> str:
        """Return actual category counts, amounts, and top differences for an already matched run. top_n is an integer from 1 to 50; defaults to 10."""
        return run("summarize_exceptions", {"top_n": top_n})

    @tool
    def export_exceptions() -> str:
        """Prepare an Excel reconciliation report for the Export tab after matching. Takes no arguments, never emails or posts records, and does not resolve exceptions."""
        return run("export_exceptions", {})

    return [validate_and_clean, match_records, summarize_exceptions, export_exceptions]
