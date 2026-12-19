"""
ImageSense - South African Bank-Statement Parser Adapters & Running-Balance Auditor
Supports: FNB, Capitec, Standard Bank, Nedbank, Absa, plus Generic fallback.
"""

import os
import re
from abc import ABC, abstractmethod
from typing import List, Dict, Any, Optional, Tuple, Set

from imagesense.accounting import audit_engine

VERIFIED_BANK_PARSERS: Set[str] = {
    b.strip().lower()
    for b in os.environ.get("VERIFIED_BANK_PARSERS", "").split(",")
    if b.strip()
}


def get_bank_parser_status(bank_id: str) -> str:
    if bank_id.lower() in VERIFIED_BANK_PARSERS:
        return "verified"
    return "Beta / Generic Table Mode"


def parse_bank_amount(val: Any, decimal_locale: str = "auto") -> Optional[float]:
    """
    Parses SA bank statement amounts including:
    - R 1 250,50 / R1,250.50
    - CR / DR suffixes (e.g. "2 500,00 CR" -> +2500.0, "150,00 DR" -> -150.0)
    - Parentheses negatives (150.00)
    """
    if val is None:
        return None
    s = str(val).strip()
    if not s:
        return None

    is_dr = False
    upper = s.upper()
    if upper.endswith("DR"):
        is_dr = True
        s = s[:-2].strip()
    elif upper.endswith("CR"):
        s = s[:-2].strip()

    parsed = audit_engine.parse_number_safe(s, decimal_locale=decimal_locale)
    if parsed is None:
        return None
    return -abs(parsed) if is_dr else parsed


class BankStatementAdapter(ABC):
    bank_id: str = "generic_bank"
    display_name: str = "Generic Bank Statement"

    @abstractmethod
    def detect(self, text: str, filename: str = "") -> bool:
        pass

    def parse(self, rows: List[List[str]], raw_text: str = "") -> List[List[str]]:
        """
        Normalizes bank statement rows into canonical 5-column format:
        ["Date", "Description", "Debit", "Credit", "Balance"]
        Handles both separate Debit/Credit columns and single signed Amount columns.
        """
        if not rows or len(rows) < 2:
            return rows

        headers = [str(h).strip().lower() for h in rows[0]]
        date_idx = _find_col(headers, ["date", "txn date", "trans date", "value date"])
        desc_idx = _find_col(headers, ["description", "details", "particulars", "narration", "reference"])
        debit_idx = _find_col(headers, ["debit", "dr", "withdrawal", "paid out", "outflow", "fee"])
        credit_idx = _find_col(headers, ["credit", "cr", "deposit", "paid in", "inflow"])
        amt_idx = _find_col(headers, ["amount", "amt", "value", "money in/out"])
        bal_idx = _find_col(headers, ["balance", "running balance", "closing balance", "bal"])

        out: List[List[str]] = [["Date", "Description", "Debit", "Credit", "Balance"]]
        for r in rows[1:]:
            raw_date = r[date_idx] if (date_idx is not None and date_idx < len(r)) else ""
            iso_date, valid_date = audit_engine.parse_date_safe(raw_date)
            date_val = iso_date if (valid_date and iso_date) else str(raw_date).strip()

            desc_val = str(r[desc_idx]).strip() if (desc_idx is not None and desc_idx < len(r)) else ""

            debit_val = ""
            credit_val = ""
            if debit_idx is not None or credit_idx is not None:
                if debit_idx is not None and debit_idx < len(r):
                    d_num = parse_bank_amount(r[debit_idx])
                    if d_num is not None and abs(d_num) > 0:
                        debit_val = f"{abs(d_num):.2f}"
                if credit_idx is not None and credit_idx < len(r):
                    c_num = parse_bank_amount(r[credit_idx])
                    if c_num is not None and abs(c_num) > 0:
                        credit_val = f"{abs(c_num):.2f}"
            elif amt_idx is not None and amt_idx < len(r):
                a_num = parse_bank_amount(r[amt_idx])
                if a_num is not None:
                    if a_num < 0:
                        debit_val = f"{abs(a_num):.2f}"
                    elif a_num > 0:
                        credit_val = f"{a_num:.2f}"

            bal_val = ""
            if bal_idx is not None and bal_idx < len(r):
                b_num = parse_bank_amount(r[bal_idx])
                bal_val = f"{b_num:.2f}" if b_num is not None else str(r[bal_idx]).strip()

            out.append([date_val, desc_val, debit_val, credit_val, bal_val])
        return out


def _find_col(headers: List[str], keywords: List[str]) -> Optional[int]:
    for idx, h in enumerate(headers):
        if any(kw == h or kw in h for kw in keywords):
            return idx
    return None


class FnbBankAdapter(BankStatementAdapter):
    bank_id = "fnb"
    display_name = "FNB (First National Bank)"

    def detect(self, text: str, filename: str = "") -> bool:
        hay = f"{text} {filename}".lower()
        return "first national bank" in hay or re.search(r"\bfnb\b", hay) is not None


class CapitecBankAdapter(BankStatementAdapter):
    bank_id = "capitec"
    display_name = "Capitec Bank"

    def detect(self, text: str, filename: str = "") -> bool:
        hay = f"{text} {filename}".lower()
        return "capitec" in hay


class StandardBankAdapter(BankStatementAdapter):
    bank_id = "standard_bank"
    display_name = "Standard Bank"

    def detect(self, text: str, filename: str = "") -> bool:
        hay = f"{text} {filename}".lower()
        return "standard bank" in hay or "standardbank" in hay


class NedbankAdapter(BankStatementAdapter):
    bank_id = "nedbank"
    display_name = "Nedbank"

    def detect(self, text: str, filename: str = "") -> bool:
        hay = f"{text} {filename}".lower()
        return "nedbank" in hay


class AbsaBankAdapter(BankStatementAdapter):
    bank_id = "absa"
    display_name = "Absa Bank"

    def detect(self, text: str, filename: str = "") -> bool:
        hay = f"{text} {filename}".lower()
        return re.search(r"\babsa\b", hay) is not None


class GenericBankAdapter(BankStatementAdapter):
    bank_id = "generic_bank"
    display_name = "Generic Bank Statement"

    def detect(self, text: str, filename: str = "") -> bool:
        return True


ADAPTERS: List[BankStatementAdapter] = [
    FnbBankAdapter(),
    CapitecBankAdapter(),
    StandardBankAdapter(),
    NedbankAdapter(),
    AbsaBankAdapter(),
    GenericBankAdapter(),
]


def detect_and_parse_bank_statement(
    rows: List[List[str]],
    raw_text: str = "",
    filename: str = ""
) -> Dict[str, Any]:
    adapter = next((a for a in ADAPTERS if a.detect(raw_text, filename)), ADAPTERS[-1])
    normalized = adapter.parse(rows, raw_text)
    return {
        "bank_id": adapter.bank_id,
        "bank_name": adapter.display_name,
        "parser_status": get_bank_parser_status(adapter.bank_id),
        "table_data": normalized,
    }


def verify_running_balance(
    table_data: List[List[str]],
    decimal_locale: str = "auto"
) -> Tuple[List[Dict[str, Any]], Dict[str, int], List[Dict[str, Any]]]:
    """
    Verifies running balance across consecutive bank statement rows:
        previous_balance + credit - debit == current_balance
    Returns (checks, stats, flagged_cells).
    """
    checks: List[Dict[str, Any]] = []
    stats = {"total_rows": 0, "passed": 0, "failed": 0, "skipped": 0}
    flagged: List[Dict[str, Any]] = []

    if not table_data or len(table_data) < 3:
        return checks, stats, flagged

    headers = [str(h).strip().lower() for h in table_data[0]]
    debit_idx = _find_col(headers, ["debit", "dr", "withdrawal", "paid out"])
    credit_idx = _find_col(headers, ["credit", "cr", "deposit", "paid in"])
    bal_idx = _find_col(headers, ["balance", "running balance", "closing balance", "bal"])

    if bal_idx is None or (debit_idx is None and credit_idx is None):
        return checks, stats, flagged

    prev_bal = parse_bank_amount(table_data[1][bal_idx] if bal_idx < len(table_data[1]) else None, decimal_locale)

    for r_idx in range(2, len(table_data)):
        row = table_data[r_idx]
        curr_bal = parse_bank_amount(row[bal_idx] if bal_idx < len(row) else None, decimal_locale)
        if prev_bal is None or curr_bal is None:
            stats["skipped"] += 1
            prev_bal = curr_bal if curr_bal is not None else prev_bal
            continue

        debit = abs(parse_bank_amount(row[debit_idx], decimal_locale) or 0.0) if (debit_idx is not None and debit_idx < len(row)) else 0.0
        credit = abs(parse_bank_amount(row[credit_idx], decimal_locale) or 0.0) if (credit_idx is not None and credit_idx < len(row)) else 0.0

        stats["total_rows"] += 1
        expected = round(prev_bal + credit - debit, 2)
        diff = round(abs(expected - curr_bal), 2)
        passed = diff <= 0.05

        if passed:
            stats["passed"] += 1
        else:
            stats["failed"] += 1
            flagged.append({
                "row": r_idx,
                "col": bal_idx,
                "reason": f"Balance mismatch: {prev_bal:.2f} + {credit:.2f} - {debit:.2f} = {expected:.2f} (reported {curr_bal:.2f})",
                "severity": "error",
            })

        checks.append({
            "row_index": r_idx,
            "previous_balance": prev_bal,
            "debit": debit,
            "credit": credit,
            "reported_balance": curr_bal,
            "expected_balance": expected,
            "difference": diff,
            "passed": passed,
            "status": "PASS" if passed else "MISMATCH",
            "expression": f"{prev_bal:.2f} + {credit:.2f} - {debit:.2f} = {expected:.2f} (reported: {curr_bal:.2f})",
        })
        prev_bal = curr_bal

    return checks, stats, flagged
