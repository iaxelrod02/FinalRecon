"""The reconciliation tools. Plain functions, pandas tables, and integer cents.

No Streamlit or OpenAI imports belong here. The same functions serve the UI,
the AI tool dispatcher, and the automated answer-key tests.
"""

from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
import math
import re
import unicodedata

import pandas as pd


REQUIRED_COLUMNS = ["id", "date", "account", "amount"]
CLEARED_STATUSES = ["exact_match", "within_tolerance"]
STATUSES = CLEARED_STATUSES + [
    "partial_match", "mismatched", "duplicate_key", "unmatched_source",
    "unmatched_reporting", "invalid_data",
]
DEFAULT_RULES = {
    "key_fields": ["id"],
    "amount_tolerance": 5.0,
    "percent_tolerance": 1.0,
    "tolerance_mode": "OR",
    "date_tolerance_days": 2,
    "date_format": "%Y-%m-%d",
}
RESULT_COLUMNS = [
    "result_id", "match_key", "status", "likely_reason", "supporting_detail",
    "policy_reference", "source_rows", "reporting_rows", "source_count",
    "reporting_count", "source_amount", "reporting_amount", "difference",
    "abs_difference", "percent_difference", "date_difference_days",
    "source_account", "reporting_account", "source_date", "reporting_date",
    "source_cents", "reporting_cents", "difference_cents", "source_known_cents", "reporting_known_cents",
]


def validate_rules(rules=None):
    """Return a validated copy. Percent input 1 means 1%, not 100%."""
    rules = {**DEFAULT_RULES, **(rules or {})}
    if rules["key_fields"] not in (["id"], ["id", "account"]):
        raise ValueError("Match keys must be ID or ID + account.")
    for name, maximum in [("amount_tolerance", 1_000_000), ("percent_tolerance", 100)]:
        value = Decimal(str(rules[name]))
        if not value.is_finite() or not 0 <= value <= maximum:
            raise ValueError(f"{name} must be between 0 and {maximum}.")
        if name == "amount_tolerance" and value != value.quantize(Decimal("0.01")):
            raise ValueError("Dollar tolerance must have at most two decimal places.")
        rules[name] = float(value)
    days = rules["date_tolerance_days"]
    if isinstance(days, bool) or int(days) != days or not 0 <= int(days) <= 365:
        raise ValueError("Date tolerance must be a whole number from 0 to 365.")
    rules["date_tolerance_days"] = int(days)
    if rules["tolerance_mode"] not in ("OR", "AND"):
        raise ValueError("Tolerance combination must be OR or AND.")
    if rules["date_format"] not in ("%Y-%m-%d", "%m/%d/%Y", "%d/%m/%Y"):
        raise ValueError("Choose one of the three supported date formats.")
    return rules


def is_blank(value):
    return value is None or (not isinstance(value, (list, dict)) and bool(pd.isna(value))) or str(value).strip() == ""


def normalize_id(value):
    """Preserve text leading zeros. Only trim/collapse spaces and normalize case."""
    if is_blank(value):
        return None
    if isinstance(value, bool):
        raise ValueError("Boolean values are not valid identifiers.")
    if isinstance(value, (int, float)):
        if not math.isfinite(value) or value != int(value):
            raise ValueError("Numeric identifiers must be whole numbers.")
        value = str(int(value))
    value = " ".join(unicodedata.normalize("NFKC", str(value)).strip().upper().split())
    if len(value) > 100:
        raise ValueError("Identifier exceeds 100 characters.")
    return value


def parse_amount(value):
    """Parse USD formats without guessing decimal-comma currencies or losing cents."""
    if is_blank(value) or isinstance(value, bool):
        raise ValueError("Amount is blank or is not a number.")
    text = str(value).strip()
    negative = text.startswith("(") and text.endswith(")")
    if negative:
        text = text[1:-1].strip()
    text = re.sub(r"^USD\s*", "", text, flags=re.IGNORECASE)
    if text.startswith("$"):
        text = text[1:].strip()
    if negative and text.startswith(("+", "-")):
        raise ValueError("Amount has two signs.")
    if not re.fullmatch(r"[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?", text):
        raise ValueError("Use USD numbers such as 1234.56, $1,234.56, or (123.45).")
    amount = Decimal(text.replace(",", "")) * (-1 if negative else 1)
    if not amount.is_finite() or abs(amount) > Decimal("100000000"):
        raise ValueError("Amount exceeds the supported USD range.")
    if amount != amount.quantize(Decimal("0.01")):
        raise ValueError("Fractional cents require correction; amounts are not silently rounded.")
    return int(amount * 100)


def parse_date(value, date_format):
    if is_blank(value):
        raise ValueError("Date is blank.")
    if isinstance(value, (datetime, date, pd.Timestamp)):
        result = pd.Timestamp(value).date()
    elif isinstance(value, (int, float)):
        # Plain numbers are deliberately not guessed as Excel serials.
        raise ValueError("Format Excel date cells as dates, or use the selected text format.")
    else:
        try:
            result = datetime.strptime(str(value).strip(), date_format).date()
        except ValueError as exc:
            raise ValueError(f"Date must follow {date_format}.") from exc
    if not date(1900, 1, 1) <= result <= date(2100, 12, 31):
        raise ValueError("Date is outside 1900-2100.")
    return result.isoformat()


def validate_and_clean(frame, mapping=None, date_format="%Y-%m-%d"):
    """Tool 1: validate columns; retain every row and its original values.

    Structural errors stop a run. Row errors are quarantined in invalid_data.
    Returns a dict with clean, issues, and stats, rather than mutating the input.
    """
    if frame.empty:
        raise ValueError("The selected worksheet has no data rows.")
    if len(frame) > 20_000:
        raise ValueError("This classroom app accepts up to 20,000 rows per file.")
    if frame.columns.duplicated().any():
        raise ValueError("Duplicate column headings are not supported.")
    mapping = mapping or {name: name for name in REQUIRED_COLUMNS}
    if set(mapping) != set(REQUIRED_COLUMNS):
        raise ValueError("Map ID, date, account, and amount.")
    if len(set(mapping.values())) != 4:
        raise ValueError("Each required field must use a different column.")
    missing = [column for column in mapping.values() if column not in frame.columns]
    if missing:
        raise ValueError(f"Missing required columns: {', '.join(missing)}")
    if date_format not in ("%Y-%m-%d", "%m/%d/%Y", "%d/%m/%Y"):
        raise ValueError("Unsupported text date format.")
    currency_columns = [c for c in frame.columns if str(c).strip().lower() == "currency"]
    cleaned, issues = [], []
    for position, (_, row) in enumerate(frame.iterrows(), start=2):
        out = {"row_number": position}
        errors = []
        for field in REQUIRED_COLUMNS:
            original = row[mapping[field]]
            out[f"original_{field}"] = "" if is_blank(original) else str(original)
            try:
                if field in ("id", "account"):
                    parsed = normalize_id(original)
                    if parsed is None:
                        raise ValueError(f"{field.upper()} is blank.")
                elif field == "date":
                    parsed = parse_date(original, date_format)
                else:
                    parsed = parse_amount(original)
                out["amount_cents" if field == "amount" else field] = parsed
            except (ValueError, InvalidOperation, OverflowError) as exc:
                out["amount_cents" if field == "amount" else field] = None
                errors.append(f"{field}: {exc}")
        for column in currency_columns:
            if str(row[column]).strip().upper() != "USD":
                errors.append("currency: only USD is supported; convert and document FX upstream.")
        out["valid"] = not errors
        out["validation_errors"] = "; ".join(errors)
        cleaned.append(out)
        if errors:
            issues.append({"row_number": position, "id": out["id"], "issue": out["validation_errors"]})
    clean = pd.DataFrame(cleaned)
    clean["amount_cents"] = pd.array(clean["amount_cents"], dtype="Int64")
    return {
        "clean": clean,
        "issues": pd.DataFrame(issues, columns=["row_number", "id", "issue"]),
        "stats": {"rows": len(clean), "valid_rows": int(clean.valid.sum()), "invalid_rows": int((~clean.valid).sum())},
    }


def amount_is_within_tolerance(source_cents, reporting_cents, rules):
    difference = abs(reporting_cents - source_cents)
    dollars_ok = Decimal(difference) <= Decimal(str(rules["amount_tolerance"])) * 100
    percentage_ok = (
        Decimal(difference) * 100 <= Decimal(abs(source_cents)) * Decimal(str(rules["percent_tolerance"]))
        if source_cents else difference == 0
    )
    return dollars_ok or percentage_ok if rules["tolerance_mode"] == "OR" else dollars_ok and percentage_ok


def _total_cents(rows):
    if not rows or any(is_blank(row["amount_cents"]) for row in rows):
        return None
    return sum(int(row["amount_cents"]) for row in rows)


def _join_values(rows, field):
    return ", ".join(dict.fromkeys(str(r[field]) for r in rows if not is_blank(r[field])))


def match_records(source, reporting, rules=None):
    """Tool 2: one result per key group, with no many-to-many joins.

    Duplicate groups are retained as a single review item with every input row.
    Missing keys get separate invalid review items and never match each other.
    """
    rules = validate_rules(rules)
    groups = {}
    for side, frame in [("source", source), ("reporting", reporting)]:
        for row in frame.to_dict("records"):
            key_values = tuple(row[field] for field in rules["key_fields"])
            key = ("key", *key_values) if all(not is_blank(x) for x in key_values) else ("invalid", side, row["row_number"])
            groups.setdefault(key, {"source": [], "reporting": []})[side].append(row)
    results = []
    for key, group in groups.items():
        left, right = group["source"], group["reporting"]
        source_cents, reporting_cents = _total_cents(left), _total_cents(right)
        difference = reporting_cents - source_cents if source_cents is not None and reporting_cents is not None else None
        days = None
        if len(left) == len(right) == 1 and left[0]["date"] and right[0]["date"]:
            days = abs((date.fromisoformat(right[0]["date"]) - date.fromisoformat(left[0]["date"])).days)
        percentage = abs(difference) / abs(source_cents) * 100 if difference is not None and source_cents else (0.0 if difference == 0 else None)
        if any(not row["valid"] for row in left + right):
            status, reason, ref = "invalid_data", "Invalid or missing required data", "POL-02 / EXC-06"
            detail = " | ".join(row["validation_errors"] for row in left + right if not row["valid"])
        elif len(left) > 1 or len(right) > 1:
            status, reason, ref = "duplicate_key", "Possible duplicate posting or non-unique key", "POL-04 / EXC-02"
            detail = f"{len(left)} source rows; {len(right)} reporting rows. Totals are informational; pairing is ambiguous."
        elif not right:
            status, reason, ref = "unmatched_source", "Possible missing downstream posting", "POL-04 / EXC-05"
            detail = "Source key has no reporting counterpart. Check cutoff, missing postings, and ID entry."
        elif not left:
            status, reason, ref = "unmatched_reporting", "Possible extra downstream posting", "POL-04 / EXC-05"
            detail = "Reporting key has no source counterpart. Check cutoff, extra postings, and ID entry."
        elif left[0]["account"] != right[0]["account"] or days > rules["date_tolerance_days"]:
            status, reason, ref = "partial_match", "Key matched; account or date needs review", "POL-03 / EXC-01 / EXC-04"
            parts = []
            if left[0]["account"] != right[0]["account"]:
                parts.append("Account differs: possible mapping or keying error.")
            if days > rules["date_tolerance_days"]:
                parts.append(f"Dates differ by {days} days: possible timing difference.")
            if not amount_is_within_tolerance(source_cents, reporting_cents, rules):
                parts.append("Amount also exceeds tolerance.")
            detail = " ".join(parts)
        elif source_cents * reporting_cents < 0:
            status, reason, ref = "mismatched", "Possible sign reversal", "POL-03 / EXC-04"
            detail = "Nonzero amounts have opposite signs; this always requires review."
        elif not amount_is_within_tolerance(source_cents, reporting_cents, rules):
            status, reason, ref = "mismatched", "Amount difference exceeds tolerance", "POL-03 / EXC-03 / EXC-04"
            detail = "Check posting value, keying, fees, or upstream conversion. A cause is not proven by the difference alone."
        elif difference == 0 and days == 0:
            status, reason, ref = "exact_match", "All compared fields agree", "POL-03"
            detail = "Unique key, account, date, and amount agree after standardization."
        else:
            status, reason, ref = "within_tolerance", "Differences accepted by current rules", "POL-03"
            detail = "Unique key and account agree; amount and date meet the selected tolerances."
        result_id = "R-" + sha256(json.dumps(key, ensure_ascii=True).encode()).hexdigest()[:12]
        results.append({
            "result_id": result_id, "match_key": " / ".join(str(x) for x in key[1:]),
            "status": status, "likely_reason": reason, "supporting_detail": detail,
            "policy_reference": ref,
            "source_rows": ", ".join(str(r["row_number"]) for r in left),
            "reporting_rows": ", ".join(str(r["row_number"]) for r in right),
            "source_count": len(left), "reporting_count": len(right),
            "source_amount": source_cents / 100 if source_cents is not None else None,
            "reporting_amount": reporting_cents / 100 if reporting_cents is not None else None,
            "difference": difference / 100 if difference is not None else None,
            "abs_difference": abs(difference) / 100 if difference is not None else None,
            "percent_difference": percentage, "date_difference_days": days,
            "source_account": _join_values(left, "account"), "reporting_account": _join_values(right, "account"),
            "source_date": _join_values(left, "date"), "reporting_date": _join_values(right, "date"),
            "source_cents": source_cents, "reporting_cents": reporting_cents, "difference_cents": difference,
            "source_known_cents": sum(int(r["amount_cents"]) for r in left if not is_blank(r["amount_cents"])),
            "reporting_known_cents": sum(int(r["amount_cents"]) for r in right if not is_blank(r["amount_cents"])),
        })
    result = pd.DataFrame(results, columns=RESULT_COLUMNS)
    for column in ("source_cents", "reporting_cents", "difference_cents"):
        result[column] = pd.array(result[column], dtype="Int64")
    for column in ("source_amount", "reporting_amount", "difference", "abs_difference", "percent_difference", "date_difference_days"):
        result[column] = pd.to_numeric(result[column], errors="coerce")
    return result


def summarize_exceptions(results, top_n=10):
    """Tool 3: counts and totals by status, without assigning zero to missing sides."""
    if not 1 <= int(top_n) <= 50:
        raise ValueError("top_n must be from 1 to 50.")
    exceptions = results[~results.status.isin(CLEARED_STATUSES)]
    categories = []
    for status in STATUSES:
        subset = results[results.status == status]
        if subset.empty:
            continue
        categories.append({
            "status": status, "review_items": len(subset),
            "source_rows": int(subset.source_count.sum()), "reporting_rows": int(subset.reporting_count.sum()),
            "known_source_amount_usd": int(subset.source_known_cents.sum()) / 100,
            "known_reporting_amount_usd": int(subset.reporting_known_cents.sum()) / 100,
            "known_net_difference_usd": int(subset.difference_cents.sum()) / 100,
            "known_absolute_difference_usd": int(subset.difference_cents.abs().sum()) / 100,
            "items_without_difference": int(subset.difference_cents.isna().sum()),
        })
    largest = exceptions.dropna(subset=["abs_difference"]).nlargest(int(top_n), "abs_difference")
    keep = ["result_id", "match_key", "status", "source_amount", "reporting_amount", "difference", "likely_reason"]
    return {
        "review_items": len(results), "cleared_items": int(results.status.isin(CLEARED_STATUSES).sum()),
        "exception_items": len(exceptions),
        "source_rows": int(results.source_count.sum()), "reporting_rows": int(results.reporting_count.sum()),
        "known_absolute_exception_difference_usd": int(exceptions.difference_cents.abs().sum()) / 100,
        "exceptions_without_difference": int(exceptions.difference_cents.isna().sum()),
        "categories": categories,
        "largest_differences": json.loads(largest[keep].to_json(orient="records")),
        "definition": "Counts are key groups, not input rows. Known differences exclude missing/invalid amounts. Unmatched balances are reported separately; they are not fabricated zero-side differences.",
    }
