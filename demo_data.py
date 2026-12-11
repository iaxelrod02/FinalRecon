"""Deterministic, planted cases. Expected labels are assigned before the engine runs."""

from datetime import date, timedelta
from pathlib import Path
import random

import pandas as pd

from data_io import write_workbook


def make_demo_data():
    rng = random.Random(20261109)
    source, reporting, answers = [], [], []
    for number in range(1, 1001):
        transaction_id = f"TXN-{number:05d}"
        cents = rng.randint(10_000, 200_000)
        posted = date(2026, 11, 1) + timedelta(days=(number - 1) % 7)
        left = {"id": transaction_id, "date": posted, "account": str(5000 + (number % 5) * 100), "amount": cents / 100}
        right = left.copy()
        status, difference = "exact_match", 0.0
        if 701 <= number <= 780:
            right["amount"] = (cents + 200) / 100
            status, difference = "within_tolerance", 2.0
        elif 781 <= number <= 800:
            right["date"] = posted + timedelta(days=1)
            status = "within_tolerance"
        elif 801 <= number <= 850:
            right["amount"] = (cents + 20_000) / 100
            status, difference = "mismatched", 200.0
        elif 851 <= number <= 875:
            left["account"] = right["account"] = "6100"
            right["date"] = posted + timedelta(days=7)
            status = "partial_match"
        elif 876 <= number <= 900:
            left["account"], right["account"] = "5200", "5290"
            status = "partial_match"
        elif 901 <= number <= 925:
            status, difference = "unmatched_source", None
        elif 926 <= number <= 950:
            status, difference = "duplicate_key", -cents / 100
        elif 951 <= number <= 975:
            status, difference = "duplicate_key", cents / 100
        elif 976 <= number <= 985:
            status = "invalid_data"
            if number % 2:
                left["amount"] = "unknown"
                difference = None
            else:
                left["date"] = "2026-13-50"
        elif 986 <= number <= 990:
            left["amount"] = right["amount"] = 0.0
        elif 991 <= number <= 995:
            left["amount"] = f"({cents / 100:,.2f})"
            right["amount"] = -cents / 100
        elif number >= 996:
            right["amount"] = -cents / 100
            status, difference = "mismatched", -2 * cents / 100
        # Formatting-only differences should still clear after standardization.
        if number <= 30:
            left["id"] = f"  {transaction_id.lower()}  "
            left["amount"] = f"${cents / 100:,.2f}"
        source.append(left)
        if status != "unmatched_source":
            reporting.append(right)
        if 926 <= number <= 950:
            source.append(left.copy())
        if 951 <= number <= 975:
            reporting.append(right.copy())
        answers.append({"match_key": transaction_id, "expected_status": status, "expected_difference": difference})
    for number in range(1001, 1026):
        transaction_id = f"TXN-{number:05d}"
        reporting.append({"id": transaction_id, "date": date(2026, 11, 7), "account": "5100", "amount": 300.0})
        answers.append({"match_key": transaction_id, "expected_status": "unmatched_reporting", "expected_difference": None})
    return pd.DataFrame(source), pd.DataFrame(reporting), pd.DataFrame(answers)


def write_demo_files(directory=None):
    directory = Path(directory or Path(__file__).resolve().parent / "sample_data")
    directory.mkdir(parents=True, exist_ok=True)
    source, reporting, answers = make_demo_data()
    for name, frame in [("source_ledger.xlsx", source), ("reporting_extract.xlsx", reporting)]:
        (directory / name).write_bytes(write_workbook({"Transactions": frame}))
    answers.to_csv(directory / "expected_results.csv", index=False)
    return len(source), len(reporting), len(answers)


if __name__ == "__main__":
    print("Created source rows, reporting rows, and answer-key items:", write_demo_files())
