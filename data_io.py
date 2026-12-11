"""File boundaries and the fourth tool, export_exceptions."""

from io import BytesIO
import json
import math
from pathlib import Path
from zipfile import BadZipFile, ZipFile

import pandas as pd
from openpyxl import load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from reconciliation import CLEARED_STATUSES, REQUIRED_COLUMNS, summarize_exceptions


MAX_FILE_BYTES = 10 * 1024 * 1024


def _check_workbook(data):
    if not data or len(data) > MAX_FILE_BYTES:
        raise ValueError("Choose a nonempty .xlsx file no larger than 10 MB.")
    try:
        with ZipFile(BytesIO(data)) as archive:
            if sum(item.file_size for item in archive.infolist()) > 100 * 1024 * 1024:
                raise ValueError("Expanded workbook exceeds 100 MB.")
    except BadZipFile as exc:
        raise ValueError("File is not a valid .xlsx workbook. Re-save it in Excel.") from exc


def workbook_sheets(data):
    _check_workbook(data)
    try:
        book = load_workbook(BytesIO(data), read_only=True, data_only=False, keep_links=False)
        names = book.sheetnames
        book.close()
        return names
    except Exception as exc:
        raise ValueError("Cannot read workbook. Use an unencrypted .xlsx file.") from exc


def read_dataset(data, sheet_name):
    """Reject formulas, excessive rows, and duplicated headers before pandas reads."""
    _check_workbook(data)
    try:
        book = load_workbook(BytesIO(data), read_only=True, data_only=False, keep_links=False)
        try:
            sheet = book[sheet_name]
            if sheet.max_row > 20_001 or sheet.max_column > 100:
                raise ValueError("Use at most 20,000 data rows and 100 columns per sheet.")
            rows = []
            for row in sheet.iter_rows():
                if any(cell.data_type == "f" for cell in row):
                    raise ValueError("Formula cells are not accepted. In Excel, copy and paste values before upload.")
                rows.append([cell.value for cell in row])
        finally:
            book.close()
    except (KeyError, OSError) as exc:
        raise ValueError("The selected sheet cannot be read.") from exc
    if not rows:
        raise ValueError("The worksheet is empty.")
    while rows and all(value is None for value in rows[-1]):
        rows.pop()
    if not rows:
        raise ValueError("The worksheet is empty.")
    headers = [str(value).strip() if value is not None else "" for value in rows[0]]
    if any(not name for name in headers) or len(headers) != len(set(headers)):
        raise ValueError("Every column needs a distinct, nonblank heading in the first row.")
    return pd.DataFrame(rows[1:], columns=headers, dtype=object)


def guess_mapping(columns):
    aliases = {
        "id": ["id", "transaction_id", "transaction id", "txn_id", "txn id"],
        "date": ["date", "posting_date", "posting date", "transaction_date"],
        "account": ["account", "account_id", "gl_account", "gl account"],
        "amount": ["amount", "balance", "value", "transaction_amount"],
    }
    lower = {str(c).strip().lower(): c for c in columns}
    return {field: next((lower[a] for a in aliases[field] if a in lower), None) for field in REQUIRED_COLUMNS}


def _safe_cell(value):
    # Prevent spreadsheet formula injection from IDs and reviewer notes.
    if isinstance(value, str):
        text = "".join(ch for ch in value if ord(ch) >= 32 or ch in "\t\n\r")[:32000]
        return "'" + text if text.lstrip().startswith(("=", "+", "-", "@")) else text
    return value


def write_workbook(tables):
    """Create an in-memory XLSX using the pandas tool specified by the use case."""
    output = BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        for sheet_name, frame in tables.items():
            safe = frame.map(_safe_cell)
            safe.to_excel(writer, sheet_name=sheet_name, index=False)
            sheet = writer.sheets[sheet_name]
            sheet.freeze_panes = "A2"
            sheet.auto_filter.ref = sheet.dimensions
            sheet.sheet_view.showGridLines = False
            sheet.row_dimensions[1].height = 45
            for cell in sheet[1]:
                cell.fill = PatternFill("solid", fgColor="142D4E")
                cell.font = Font(color="FFFFFF", bold=True, size=11)
                cell.alignment = Alignment(vertical="center", wrap_text=True)
            for j, column in enumerate(frame.columns, start=1):
                max_len = max([len(str(column)), *[len(str(x)) for x in frame[column].head(100) if pd.notna(x)]])
                sheet.column_dimensions[get_column_letter(j)].width = min(54, max(16, max_len + 2))
                for row in sheet.iter_rows(min_row=2, min_col=j, max_col=j):
                    cell = row[0]
                    cell.alignment = Alignment(vertical="top", wrap_text=True)
                    cell.font = Font(name="Calibri", size=11)
                    if "amount" in str(column) or "usd" in str(column) or column in ("difference", "abs_difference"):
                        cell.number_format = '#,##0.00;[Red](#,##0.00);0.00'
                    if "percent" in str(column):
                        cell.number_format = '0.00"%"'
                    if row[0].row % 2 == 0:
                        cell.fill = PatternFill("solid", fgColor="F1F5FA")
            for i in range(2, len(frame) + 2):
                lines = 1
                for cell in sheet[i]:
                    width = sheet.column_dimensions[cell.column_letter].width - 3
                    text_lines = str(cell.value or "").split("\n")
                    lines = max(lines, sum(max(1, math.ceil(len(line) / width)) for line in text_lines))
                sheet.row_dimensions[i].height = min(409, max(24, lines * 15 + 8))
    return output.getvalue()


def results_with_reviews(results, reviews):
    frame = results.drop(columns=["source_cents", "reporting_cents", "difference_cents", "source_known_cents", "reporting_known_cents"]).copy()
    for field in ["review_status", "reviewer", "note", "updated_at"]:
        frame[field] = frame.result_id.map(lambda rid: reviews.get(rid, {}).get(field, "Open" if field == "review_status" else ""))
    frame.loc[frame.status.isin(CLEARED_STATUSES), "review_status"] = "Cleared by rule"
    return frame


def export_exceptions(context):
    """Tool 4: summary, exceptions, cleared items, evidence, rules, and audit log."""
    if context.get("results") is None:
        raise ValueError("Run matching before exporting.")
    summary = summarize_exceptions(context["results"])
    all_results = results_with_reviews(context["results"], context.get("reviews", {}))
    exceptions = all_results[~all_results.status.isin(CLEARED_STATUSES)]
    metrics = {key: value for key, value in summary.items() if key not in ("categories", "largest_differences")}
    metrics["run_id"] = context["run_id"]
    metrics["resolved_items"] = int((exceptions.review_status == "Resolved").sum())
    metrics["open_or_in_review_items"] = int((exceptions.review_status != "Resolved").sum())
    metrics["source_file"] = context["source_name"]
    metrics["reporting_file"] = context["reporting_name"]
    for side in ("source", "reporting"):
        clean = context[f"{side}_clean"]
        metrics[f"{side}_known_input_total_usd"] = int(clean.amount_cents.sum()) / 100
        metrics[f"{side}_invalid_amount_rows"] = int(clean.amount_cents.isna().sum())
    rule_rows = [{"setting": k, "value": json.dumps(v) if isinstance(v, (dict, list)) else v} for k, v in context["rules"].items()]
    rule_rows.extend([
        {"setting": "currency", "value": "USD only"},
        {"setting": "difference", "value": "Reporting minus source; blank if either amount is missing"},
        {"setting": "percentage_denominator", "value": "Absolute source amount; zero source only passes percent test for zero difference"},
        {"setting": "source_mapping", "value": json.dumps(context["source_mapping"])},
        {"setting": "reporting_mapping", "value": json.dumps(context["reporting_mapping"])},
        {"setting": "policy_version", "value": "Brexel reconciliation policy 1.0 (fictional)"},
        {"setting": "created_at_utc", "value": context["created_at"]},
        {"setting": "cause_labels", "value": "Rule-based hypotheses; not confirmed root causes"},
    ])
    evidence = {}
    for side in ("source", "reporting"):
        clean = context[f"{side}_clean"].copy()
        clean["amount"] = clean.amount_cents.map(lambda x: int(x) / 100 if pd.notna(x) else None)
        evidence[side.title() + " evidence"] = clean.drop(columns="amount_cents")
    tables = {
        "Summary": pd.DataFrame(metrics.items(), columns=["metric", "value"]),
        "By category": pd.DataFrame(summary["categories"]),
        "Exceptions": exceptions,
        "Cleared": all_results[all_results.status.isin(CLEARED_STATUSES)],
        **evidence,
        "Rules": pd.DataFrame(rule_rows),
        "Review audit": pd.DataFrame(context.get("review_audit", []), columns=["result_id", "review_status", "reviewer", "note", "updated_at"]),
    }
    return write_workbook(tables)
