"""Session workflow shared by Streamlit and the four AI tools."""

from datetime import datetime, timezone
from hashlib import sha256
import json

from data_io import export_exceptions
from reconciliation import (
    CLEARED_STATUSES, REQUIRED_COLUMNS, match_records, summarize_exceptions,
    validate_and_clean, validate_rules,
)


def create_context(source, reporting, rules=None, source_mapping=None, reporting_mapping=None,
                   source_name="source.xlsx", reporting_name="reporting.xlsx"):
    rules = validate_rules(rules)
    source_mapping = source_mapping or {name: name for name in REQUIRED_COLUMNS}
    reporting_mapping = reporting_mapping or {name: name for name in REQUIRED_COLUMNS}
    signature = json.dumps({"rules": rules, "source_mapping": source_mapping,
                            "reporting_mapping": reporting_mapping}, sort_keys=True)
    signature += source.to_json(orient="split", date_format="iso")
    signature += reporting.to_json(orient="split", date_format="iso")
    return {
        "run_id": sha256(signature.encode()).hexdigest()[:16],
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source_raw": source.copy(), "reporting_raw": reporting.copy(),
        "source_name": source_name, "reporting_name": reporting_name,
        "source_mapping": dict(source_mapping), "reporting_mapping": dict(reporting_mapping),
        "rules": rules, "results": None, "reviews": {}, "review_audit": [],
        "tool_log": [], "export_bytes": None,
    }


def execute_tool(name, arguments, context):
    """Allowlisted dispatch: the model cannot supply code, paths, or change rules."""
    if not isinstance(arguments, dict):
        raise ValueError("Tool arguments must be a JSON object.")
    allowed = {"validate_and_clean": set(),
        "match_records": set(),
        "summarize_exceptions": {"top_n"},
        "lookup_transaction": {"transaction_id"},
        "export_exceptions": set(),}
    if name not in allowed or set(arguments) - allowed[name]:
        raise ValueError("Unknown tool or unsupported arguments.")
    if name == "validate_and_clean":
        outputs = {}
        for side in ("source", "reporting"):
            outputs[side] = validate_and_clean(
                context[f"{side}_raw"], context[f"{side}_mapping"], context["rules"]["date_format"])
        # Commit both sides together only after structural validation succeeds.
        for side, output in outputs.items():
            context[f"{side}_clean"] = output["clean"]
            context[f"{side}_issues"] = output["issues"]
        result = {side: {**output["stats"], "first_issues": output["issues"].head(10).to_dict("records")}
                  for side, output in outputs.items()}
    elif name == "match_records":
        if "source_clean" not in context:
            raise ValueError("Call validate_and_clean first.")
        if context["results"] is None:
            context["results"] = match_records(context["source_clean"], context["reporting_clean"], context["rules"])
        result = summarize_exceptions(context["results"], top_n=5)
    elif name == "summarize_exceptions":
        if context["results"] is None:
            raise ValueError("Call match_records first.")
        top_n = arguments.get("top_n", 10)
        if type(top_n) is not int or not 1 <= top_n <= 50:
            raise ValueError("top_n must be an integer from 1 to 50.")
        result = summarize_exceptions(context["results"], top_n)
    elif name == "lookup_transaction":
        results = context.get("results")
        if results is None:
            raise ValueError("Select Run reconciliation before looking up a transaction.")

        transaction_id = arguments.get("transaction_id")
        if not isinstance(transaction_id, str) or not transaction_id.strip():
            raise ValueError("Enter a transaction ID, such as TXN-00996.")

        key = transaction_id.strip().casefold()
        match_keys = results["match_key"].str.casefold()
        matches_id = match_keys.eq(key) | results["result_id"].str.casefold().eq(key)

        # With ID + account matching, one transaction can have multiple groups.
        if context["rules"]["key_fields"] == ["id", "account"]:
            matches_id |= match_keys.str.startswith(key + " / ")

        matches = results.loc[matches_id]
        if matches.empty:
            raise ValueError(f"No transaction matching '{transaction_id}' was found in this run.")

        fields = [
            "result_id", "match_key", "status",
            "source_amount", "reporting_amount", "difference",
            "source_rows", "reporting_rows", "likely_reason", "supporting_detail",
        ]
        result = []
        for row in matches[fields].to_dict("records"):
            review = context["reviews"].get(row["result_id"], {})
            default_status = "Cleared" if row["status"] in CLEARED_STATUSES else "Open"
            row["review_status"] = review.get("review_status", default_status)

            for field in ("source_amount", "reporting_amount", "difference"):
                if row[field] != row[field]:  # Missing numeric value (NaN)
                    row[field] = None

            result.append(row)
    else:
        context["export_bytes"] = export_exceptions(context)
        result = {"status": "ready", "filename": f"reconciliation_{context['run_id']}.xlsx",
                  "download_location": "Use the Excel download button in the Export tab.",
                  "bytes": len(context["export_bytes"])}
    context["tool_log"].append({"tool": name, "arguments": arguments, "status": "success"})
    return result


def run_reconciliation(context):
    execute_tool("validate_and_clean", {}, context)
    execute_tool("match_records", {}, context)
    return execute_tool("summarize_exceptions", {"top_n": 10}, context)


def save_review(context, result_id, review_status, reviewer, note):
    if context.get("results") is None:
        raise ValueError("Run reconciliation first.")
    row = context["results"].loc[context["results"].result_id == result_id]
    if row.empty or row.iloc[0].status in CLEARED_STATUSES:
        raise ValueError("Select an exception from this run.")
    if review_status not in ("Open", "In review", "Resolved"):
        raise ValueError("Unknown review status.")
    reviewer, note = reviewer.strip(), note.strip()
    if not reviewer:
        raise ValueError("Enter the reviewer's name.")
    if review_status == "Resolved" and not note:
        raise ValueError("Add a resolution note before marking an item resolved.")
    if len(reviewer) > 100 or len(note) > 2000:
        raise ValueError("Reviewer name is limited to 100 characters and notes to 2,000.")
    record = {"result_id": result_id, "review_status": review_status, "reviewer": reviewer,
              "note": note, "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    context["reviews"][result_id] = record.copy()
    context["review_audit"].append(record)
    context["export_bytes"] = None  # Never serve a workbook with stale reviewer notes.
    return record


def source_evidence(context, result_id, side):
    result = context["results"].loc[context["results"].result_id == result_id].iloc[0]
    row_numbers = [int(x.strip()) for x in result[f"{side}_rows"].split(",") if x.strip()]
    raw = context[f"{side}_raw"].copy()
    raw.insert(0, "Excel row", range(2, len(raw) + 2))
    return raw[raw["Excel row"].isin(row_numbers)]
