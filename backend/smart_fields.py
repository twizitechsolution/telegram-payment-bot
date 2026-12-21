"""Server-side mirror of PhoText's Date, Time (12h/24h), and digit-preserving Amount logic."""

from __future__ import annotations

import math
import random
import re
from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any

_MONTHS_SHORT = [
    "Jan", "Feb", "Mar", "Apr", "May", "Jun",
    "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
]
_MONTHS_FULL = [
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
]
_MONTH_INDEX = {
    "jan": 0, "january": 0, "feb": 1, "february": 1, "mar": 2, "march": 2,
    "apr": 3, "april": 3, "may": 4, "jun": 5, "june": 5, "jul": 6, "july": 6,
    "aug": 7, "august": 7, "sep": 8, "sept": 8, "september": 8,
    "oct": 9, "october": 9, "nov": 10, "november": 10, "dec": 11, "december": 11,
}

_NUMERIC_YMD_RE = re.compile(r"(?<![\d/.-])(\d{4})([/.-])(\d{1,2})\2(\d{1,2})(?![\d/.-])")
_NUMERIC_DMY_RE = re.compile(r"(?<![\d/.-])(\d{1,2})([/.-])(\d{1,2})\2(\d{2}|\d{4})(?![\d/.-])")
_TEXT_DMY_RE = re.compile(
    r"(?<![A-Za-z0-9])(\d{1,2})(?:st|nd|rd|th)?([\s-]*)"
    r"(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|"
    r"Aug(?:ust)?|Sep(?:t|tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
    r"(?:([\s,]+)'?(\d{2,4})|()(19\d{2}|20\d{2}))?(?![\d])(?=\b|(?:at|on)(?:[\s\d]|$))",
    re.IGNORECASE,
)
_TEXT_MDY_RE = re.compile(
    r"\b(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|"
    r"Aug(?:ust)?|Sep(?:t|tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\s+"
    r"(\d{1,2})(?:st|nd|rd|th)?(?:(,\s*|\s+)'?(\d{2,4}))?\b",
    re.IGNORECASE,
)

# OCR clock digit confusables (applied ONLY inside validated time tokens)
_OCR_CLOCK_DIGIT_MAP = str.maketrans({
    "l": "1", "I": "1", "|": "1",
    "O": "0", "o": "0", "D": "0", "Q": "0",
    "g": "9", "q": "9",
    "S": "5", "s": "5",
    "B": "8",
    "b": "6",
    "Z": "2", "z": "2",
})


def _decode_ocr_clock_digits(raw: str) -> str:
    return raw.translate(_OCR_CLOCK_DIGIT_MAP)


# Match 12h times including OCR-degraded separators (11.09 AM / 11:09.AM / 11 :09 AM / 11D9AM / l1:O9 AN)
_CLOCK_12H_RE = re.compile(
    r"(?:(?<=[^A-Za-z]at)|(?<=[^A-Za-z]on)|(?<![A-Za-z0-9]))"
    r"([0-9lI|OoDQgq]{1,2})"
    r"(?:"
    r"\s*([:.;,])\s*([0-9lI|OoDQgqSsBbzZ]{2})(?:\s*[:.;]\s*([0-9lI|OoDQgqSsBbzZ]{2}))?"
    r"|\s([0-9lI|OoDQgqSsBbzZ]{2})"
    r"|([0-9lI|OoDQgqSsBbzZ]{2})"
    r")"
    r"([\s.,_-]*)"
    r"(a\.?\s*[mn]\.?|p\.?\s*[mn]\.?|am|pm|4m)\b",
    re.IGNORECASE,
)
_CLOCK_24H_RE = re.compile(
    r"(?:(?<=[^A-Za-z]at)|(?<=[^A-Za-z]on)|(?<![.\d:A-Za-z]))"
    r"([01]?\d|2[0-3]):([0-5]\d)(?::([0-5]\d))?(?![\s.,_-]*(?:a\.?\s*[mn]\.?|p\.?\s*[mn]\.?|am|pm|4m)\b|[.\d])",
    re.IGNORECASE,
)
_DATE_AT_CLOCK_FALLBACK_RE = re.compile(
    r"(?<=\b(?:at|on)\s)([0-2lI|OoDQgqSsBbzZ]{1,2})([:.;,\s]?)([0-5lI|OoDQgqSsBbzZ][0-9lI|OoDQgqSsBbzZ])"
    r"(?:[:.;]([0-9lI|OoDQgqSsBbzZ]{2}))?\b",
    re.IGNORECASE,
)
_RELATIVE_TIMING_RE = re.compile(
    r"(?:^|([·•|]\s*))\b(Just\s+now|Now|\d{1,2}\s*(?:m|min|mins|hr|hrs|h)(?:\s+ago)?)\b(?=\s*(?:$|[·•|]))",
    re.IGNORECASE,
)

_CURRENCY_AMOUNT_RE = re.compile(
    r"((?:[-+]?\s*)?(?:₹|Rs\.?|INR|USD|EUR|GBP|\$|€|£)\s*[-+]?\s*)([\d,]+(?:\.\d{1,2})?)(?![A-Za-z])",
    re.IGNORECASE,
)
_KEYWORD_AMOUNT_RE = re.compile(
    r"((?:\b(?:credited(?:\s+(?:by|with|for))?|debited(?:\s+(?:by|with|for))?|"
    r"paid|sent|received|amount|amt|total|balance|bal)\b)\s*[:\-]?\s*)"
    r"([\d,]+(?:\.\d{1,2})?)(?![A-Za-z])",
    re.IGNORECASE,
)
_STANDALONE_DECIMAL_AMOUNT_RE = re.compile(r"(?<![\d./-])([\d,]+\.\d{2})(?![\d./-])")


def _match_month_casing(sample: str, target: str) -> str:
    if sample.isupper():
        return target.upper()
    if sample.islower():
        return target.lower()
    return target


def generate_random_same_digit_amount(
    original_amount: str, rng: random.Random | None = None
) -> str:
    """Generate a random amount keeping exact integer, decimal, and comma digit counts."""
    r = rng or random
    dot_idx = original_amount.find(".")
    digits_total = sum(1 for c in original_amount if c.isdigit())
    if digits_total == 0:
        return original_amount

    int_slice = original_amount[:dot_idx] if dot_idx >= 0 else original_amount
    int_digits = [c for c in int_slice if c.isdigit()]

    for _ in range(8):
        seen_int_digit = False
        chars: list[str] = []
        for idx, ch in enumerate(original_amount):
            if not ch.isdigit():
                chars.append(ch)
                continue
            in_fraction = dot_idx >= 0 and idx > dot_idx
            if not in_fraction and not seen_int_digit:
                seen_int_digit = True
                if len(int_digits) == 1 and int_digits[0] == "0":
                    chars.append("0")
                elif len(int_digits) >= 5:
                    # Keep all generated amounts strictly below 50,000
                    chars.append(str(r.randint(1, 4)))
                else:
                    chars.append(str(r.randint(1, 9)))
            else:
                chars.append(str(r.randint(0, 9)))
        out = "".join(chars)
        if out != original_amount:
            return out
    return original_amount


def replace_dates_with_system_date(
    text: str, now: datetime
) -> tuple[str, list[dict[str, str]]]:
    year_full = f"{now.year:04d}"
    year_short = year_full[-2:]
    month_num = now.month
    day_num = now.day
    matches: list[dict[str, str]] = []

    def sub_ymd(m: re.Match[str]) -> str:
        _, sep, m_str, d_str = m.group(1), m.group(2), m.group(3), m.group(4)
        if not (1 <= int(d_str) <= 31 and 1 <= int(m_str) <= 12):
            return m.group(0)
        mm = f"{month_num:02d}" if len(m_str) == 2 else str(month_num)
        dd = f"{day_num:02d}" if len(d_str) == 2 else str(day_num)
        replaced = f"{year_full}{sep}{mm}{sep}{dd}"
        matches.append({"original": m.group(0), "replaced": replaced})
        return replaced

    def sub_dmy(m: re.Match[str]) -> str:
        d_str, sep, m_str, y_str = m.group(1), m.group(2), m.group(3), m.group(4)
        if not (1 <= int(d_str) <= 31 and 1 <= int(m_str) <= 12):
            return m.group(0)
        dd = f"{day_num:02d}" if len(d_str) == 2 else str(day_num)
        mm = f"{month_num:02d}" if len(m_str) == 2 else str(month_num)
        yy = year_full if len(y_str) == 4 else year_short
        replaced = f"{dd}{sep}{mm}{sep}{yy}"
        matches.append({"original": m.group(0), "replaced": replaced})
        return replaced

    updated = _NUMERIC_YMD_RE.sub(sub_ymd, text)
    updated = _NUMERIC_DMY_RE.sub(sub_dmy, updated)

    if not matches:
        def sub_text_dmy(m: re.Match[str]) -> str:
            d_str, sep1, m_word = m.group(1), m.group(2), m.group(3)
            sep2 = m.group(4) if m.group(4) is not None else (m.group(6) or "")
            y_str = m.group(5) or m.group(7)
            if not sep1 and not m_word[0].isupper():
                return m.group(0)
            if m_word.lower() not in _MONTH_INDEX or not (1 <= int(d_str) <= 31):
                return m.group(0)
            dd = f"{day_num:02d}" if len(d_str) == 2 else str(day_num)
            target_month = _MONTHS_FULL[now.month - 1] if len(m_word) > 4 else _MONTHS_SHORT[now.month - 1]
            styled = _match_month_casing(m_word, target_month)
            out_sep2 = sep2 if sep2 else " "
            y_suffix = f"{out_sep2}{year_full if len(y_str) == 4 else year_short}" if y_str else ""
            out_sep1 = sep1 if sep1 else " "
            replaced = f"{dd}{out_sep1}{styled}{y_suffix}"
            matches.append({"original": m.group(0), "replaced": replaced})
            return replaced

        updated = _TEXT_DMY_RE.sub(sub_text_dmy, updated)

    if not matches:
        def sub_text_mdy(m: re.Match[str]) -> str:
            m_word, d_str, sep2, y_str = m.group(1), m.group(2), m.group(3), m.group(4)
            if not y_str and m_word.isupper():
                return m.group(0)
            if m_word.lower() not in _MONTH_INDEX or not (1 <= int(d_str) <= 31):
                return m.group(0)
            dd = f"{day_num:02d}" if len(d_str) == 2 else str(day_num)
            target_month = _MONTHS_FULL[now.month - 1] if len(m_word) > 4 else _MONTHS_SHORT[now.month - 1]
            styled = _match_month_casing(m_word, target_month)
            y_suffix = f"{sep2}{year_full if len(y_str) == 4 else year_short}" if y_str else ""
            replaced = f"{styled} {dd}{y_suffix}"
            matches.append({"original": m.group(0), "replaced": replaced})
            return replaced

        updated = _TEXT_MDY_RE.sub(sub_text_mdy, updated)

    return updated, matches


def _is_valid_12h_match(m: re.Match[str], text: str) -> bool:
    h_raw = _decode_ocr_clock_digits(m.group(1))
    m_raw = _decode_ocr_clock_digits(m.group(3) or m.group(5) or m.group(6) or "")
    s_raw = _decode_ocr_clock_digits(m.group(4)) if m.group(4) else None
    if not (h_raw.isdigit() and 1 <= int(h_raw) <= 12):
        return False
    if not (m_raw.isdigit() and 0 <= int(m_raw) <= 59):
        return False
    if s_raw is not None and not (s_raw.isdigit() and 0 <= int(s_raw) <= 59):
        return False
    sep_ch = m.group(2)
    mer = m.group(8).lower()
    # Fuzzy meridiem (e.g. 'AN', 'PN', '4M') is only accepted when an explicit clock colon ':' exists
    if "n" in mer or "4" in mer:
        if sep_ch != ":":
            return False
    return True


def detect_document_clock_mode(texts: list[str]) -> str:
    """Infer document-wide '12h' vs '24h' clock format across all lines."""
    has_explicit_ampm = False
    has_unambiguous_24h = False
    has_bare_single_hour = False

    for raw in texts:
        for m12 in _CLOCK_12H_RE.finditer(raw):
            if _is_valid_12h_match(m12, raw):
                has_explicit_ampm = True
                break
        for m in _CLOCK_24H_RE.finditer(raw):
            h_str = m.group(1)
            h_num = int(h_str)
            if h_num == 0 or h_num >= 13:
                has_unambiguous_24h = True
            elif len(h_str) == 1:
                has_bare_single_hour = True

    if has_explicit_ampm and not has_unambiguous_24h:
        return "12h"
    if not has_explicit_ampm and not has_unambiguous_24h and has_bare_single_hour:
        return "12h"
    return "24h"


def replace_times_with_system_time(
    text: str,
    now: datetime,
    clock_mode: str = "24h",
    has_date_context: bool = False,
) -> tuple[str, list[dict[str, str]]]:
    h24 = now.hour
    h12 = h24 % 12 or 12
    mm = f"{now.minute:02d}"
    ss = f"{now.second:02d}"
    matches: list[dict[str, str]] = []

    def sub_12h(m: re.Match[str]) -> str:
        if not _is_valid_12h_match(m, text):
            return m.group(0)
        h_str, sep_ch, s_str, gap, mer = m.group(1), m.group(2), m.group(4), m.group(7), m.group(8)
        hour = f"{h12:02d}" if len(h_str) == 2 else str(h12)
        sec_part = f":{ss}" if s_str else ""
        ampm_raw = "PM" if h24 >= 12 else "AM"
        if "." in mer:
            ampm = "p.m." if h24 >= 12 else "a.m."
            if mer.isupper():
                ampm = ampm.upper()
        else:
            ampm = ampm_raw.lower() if mer.islower() else ampm_raw
        effective_gap = gap if (gap in ("", " ") and sep_ch == ":") else " "
        replaced = f"{hour}:{mm}{sec_part}{effective_gap}{ampm}"
        matches.append({"original": m.group(0), "replaced": replaced})
        return replaced

    updated = _CLOCK_12H_RE.sub(sub_12h, text)

    if not matches:
        def sub_24h(m: re.Match[str]) -> str:
            h_str, s_str = m.group(1), m.group(3)
            target_h = h12 if clock_mode == "12h" else h24
            hour = f"{target_h:02d}" if len(h_str) == 2 else str(target_h)
            sec_part = f":{ss}" if s_str else ""
            replaced = f"{hour}:{mm}{sec_part}"
            matches.append({"original": m.group(0), "replaced": replaced})
            return replaced

        updated = _CLOCK_24H_RE.sub(sub_24h, updated)

    if not matches and has_date_context:
        def sub_date_at_fallback(m: re.Match[str]) -> str:
            h_dec = _decode_ocr_clock_digits(m.group(1))
            sep_ch = m.group(2)
            m_dec = _decode_ocr_clock_digits(m.group(3))
            s_dec = _decode_ocr_clock_digits(m.group(4)) if m.group(4) else None
            if not (h_dec.isdigit() and m_dec.isdigit()):
                return m.group(0)
            h_num, m_num = int(h_dec), int(m_dec)
            if not (0 <= h_num <= 23 and 0 <= m_num <= 59):
                return m.group(0)
            if s_dec is not None and not (s_dec.isdigit() and 0 <= int(s_dec) <= 59):
                return m.group(0)
            if not sep_ch and len(m.group(1) + m.group(3)) not in (3, 4):
                return m.group(0)
            target_h = h12 if clock_mode == "12h" else h24
            hour = f"{target_h:02d}" if len(m.group(1)) == 2 else str(target_h)
            sec_part = f":{ss}" if s_dec else ""
            replaced = f"{hour}:{mm}{sec_part}"
            matches.append({"original": m.group(0), "replaced": replaced})
            return replaced

        updated = _DATE_AT_CLOCK_FALLBACK_RE.sub(sub_date_at_fallback, updated)

    if not matches:
        def sub_rel(m: re.Match[str]) -> str:
            prefix = m.group(1) or ""
            orig_tok = m.group(2)
            ampm = "PM" if h24 >= 12 else "AM"
            replaced = f"{h12}:{mm} {ampm}"
            matches.append({"original": orig_tok, "replaced": replaced})
            return f"{prefix}{replaced}"

        updated = _RELATIVE_TIMING_RE.sub(sub_rel, updated)

    return updated, matches


def find_amount_match(
    text: str, allow_standalone_decimal: bool = True
) -> dict[str, Any] | None:
    for regex in (_CURRENCY_AMOUNT_RE, _KEYWORD_AMOUNT_RE):
        m = regex.search(text)
        if m:
            prefix = m.group(1)
            num = m.group(2)
            start_idx = m.start() + len(prefix)
            return {
                "prefix": prefix.strip(),
                "originalAmount": num,
                "startIndex": start_idx,
                "endIndex": start_idx + len(num),
            }

    if allow_standalone_decimal:
        m = _STANDALONE_DECIMAL_AMOUNT_RE.search(text)
        if m:
            return {
                "prefix": "",
                "originalAmount": m.group(1),
                "startIndex": m.start(1),
                "endIndex": m.end(1),
            }
    return None


def replace_amount_with_random(
    text: str,
    rng: random.Random | None = None,
    allow_standalone_decimal: bool = True,
) -> tuple[str, dict[str, str] | None]:
    found = find_amount_match(text, allow_standalone_decimal)
    if not found:
        return text, None
    replaced = generate_random_same_digit_amount(found["originalAmount"], rng)
    next_text = text[: found["startIndex"]] + replaced + text[found["endIndex"] :]
    return next_text, {
        "prefix": found["prefix"],
        "original": found["originalAmount"],
        "replaced": replaced,
    }


_BANK_WITHDRAWAL_LABEL_RE = re.compile(r"\bbank\s*withdrawal\b", re.IGNORECASE)
_REQUESTED_LABEL_RE = re.compile(r"^\s*requested(?:\s+amount)?\s*:?\s*$", re.IGNORECASE)
_FEE_LABEL_RE = re.compile(
    r"\bfee(?:s)?\s*(?:\(\s*(\d+(?:\.\d+)?)\s*%\s*\))?", re.IGNORECASE
)
_CREDITED_LABEL_RE = re.compile(
    r"^\s*(?:net\s+)?credit(?:ed)?(?:\s+amount)?\s*:?\s*$", re.IGNORECASE
)


def _parse_amount_cents(num_str: str) -> int | None:
    clean = num_str.replace(",", "").strip()
    if not clean:
        return None
    try:
        dec = Decimal(clean)
    except InvalidOperation:
        return None
    return int((dec * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _format_amount_cents(
    cents: int, template: str, prefix: str = "", force_decimals: bool = True
) -> str:
    abs_cents = abs(int(cents))
    whole = abs_cents // 100
    frac = abs_cents % 100
    use_comma = "," in template
    is_inr = (
        "₹" in prefix
        or "rs" in prefix.lower()
        or "inr" in prefix.lower()
        or bool(re.search(r"\d+,\d{2},\d{3}", template))
    )
    raw_whole = str(whole)
    if use_comma and len(raw_whole) > 3:
        if is_inr:
            head, tail = raw_whole[:-3], raw_whole[-3:]
            head_grouped = re.sub(r"\B(?=(\d{2})+(?!\d))", ",", head)
            whole_str = f"{head_grouped},{tail}"
        else:
            whole_str = f"{whole:,}"
    else:
        whole_str = raw_whole

    had_dot = "." in template
    if had_dot or force_decimals or frac != 0:
        return f"{whole_str}.{frac:02d}"
    return whole_str


_RECIPIENT_NAMES = (
    "Aman", "Rohit", "Priya", "Vikas", "Sneha", "Arjun", "Neha", "Deepak",
    "Pooja", "Karan", "Anjali", "Rohan", "Nisha", "Suresh", "Kavita", "Amit",
    "Manish", "Ritu", "Sandeep", "Meena", "Aakash", "Divya", "Harsh", "Komal",
    "Nitin", "Payal", "Rahul", "Simran", "Tarun", "Yash", "Abhishek", "Aditi",
    "Ajay", "Akash", "Alok", "Ananya", "Anil", "Ankita", "Ankur", "Anu",
    "Archana", "Arvind", "Asha", "Ashish", "Ayush", "Bhavna", "Chetan", "Darshan",
    "Deepika", "Dev", "Dheeraj", "Dinesh", "Ekta", "Gaurav", "Geeta", "Gopal",
    "Hemant", "Hitesh", "Isha", "Jatin", "Jyoti", "Kajal", "Kamal", "Kapil",
    "Kartik", "Kiran", "Kishore", "Kunal", "Lakshmi", "Lokesh", "Madhu", "Mahesh",
    "Mamta", "Manoj", "Mayank", "Mohit", "Mukesh", "Nandini", "Naveen", "Neelam",
    "Nikhil", "Nirmal", "Pankaj", "Paras", "Pawan", "Pradeep", "Prakash", "Pranav",
    "Prashant", "Pratik", "Preeti", "Puneet", "Rachna", "Rajesh", "Rakesh", "Ramesh",
    "Rani", "Ravi", "Rekha", "Rishabh", "Ritika", "Sachin", "Sagar", "Sahil",
    "Sameer", "Sanjay", "Santosh", "Sapna", "Sarita", "Saurabh", "Seema", "Shalini",
    "Shankar", "Shivam", "Shruti", "Shubham", "Sonal", "Sonu", "Sumit", "Sunil",
    "Sunita", "Suraj", "Swati", "Tanvi", "Tushar", "Umesh", "Varun", "Vijay",
    "Vinay", "Vinod", "Vishal", "Vivek", "Yogesh",
)
_NAME_DECK: list[str] = []
_LAST_PICKED_NAME: str = ""
_RECIPIENT_TO_RE = re.compile(
    r"^\s*(To\s*:?\s*)([A-Za-z][A-Za-z .'-]{1,28})\s*$", re.IGNORECASE
)
_NON_NAME_WORDS = {
    "account", "acc", "ac", "bank", "imps", "neft", "rtgs", "upi",
    "wallet", "merchant", "user", "customer", "self", "beneficiary",
    "pay", "payment", "paytm", "phonepe", "gpay", "card",
}


def replace_recipient_name(
    text: str, rng: random.Random | None = None
) -> tuple[str, dict[str, str] | None]:
    """Detect and replace 'To: <Name>' recipient lines with a unique Indian name (non-repeating shuffled deck)."""
    global _NAME_DECK, _LAST_PICKED_NAME
    m = _RECIPIENT_TO_RE.match(text)
    if not m:
        return text, None
    prefix, orig_name = m.group(1), m.group(2).strip()
    if ":" not in prefix and len(orig_name.split()) > 2:
        return text, None
    lower_words = {w.lower().strip(".,") for w in orig_name.split()}
    if lower_words & _NON_NAME_WORDS:
        return text, None
    r = rng or random
    if not _NAME_DECK:
        _NAME_DECK = list(_RECIPIENT_NAMES)
        r.shuffle(_NAME_DECK)
        if len(_NAME_DECK) > 1 and _LAST_PICKED_NAME and _NAME_DECK[0].lower() == _LAST_PICKED_NAME.lower():
            _NAME_DECK[0], _NAME_DECK[-1] = _NAME_DECK[-1], _NAME_DECK[0]
    pick_idx = 0
    for idx, cand in enumerate(_NAME_DECK):
        if cand.lower() != orig_name.lower() and cand.lower() != _LAST_PICKED_NAME.lower():
            pick_idx = idx
            break
    new_name = _NAME_DECK.pop(pick_idx)
    _LAST_PICKED_NAME = new_name
    return f"{prefix}{new_name}", {"prefix": prefix.strip(), "original": orig_name, "replaced": new_name}


_AMOUNT_BUCKETS = (
    (500, 2999),
    (3000, 7999),
    (8000, 14999),
    (15000, 24999),
    (25000, 34999),
    (35000, 49999),
)


def _generate_linked_withdrawal_cents(
    orig_req_str: str,
    orig_cred_str: str | None,
    fee_rate: float,
    rng: random.Random | None = None,
) -> int:
    r = rng or random
    orig_cents = _parse_amount_cents(orig_req_str) or 3594700
    preserve_whole_rupees = "." not in orig_req_str or orig_req_str.endswith(".00")
    for _ in range(12):
        lo, hi = r.choice(_AMOUNT_BUCKETS)
        whole = r.randint(lo, hi)
        frac = 0 if preserve_whole_rupees else r.randint(0, 99)
        cents = whole * 100 + frac
        if cents != orig_cents:
            return cents
    return orig_cents if 50000 <= orig_cents < 5000000 else 1250000


def classify_payment_category(regions_or_texts: list[Any]) -> str:
    """Distinguish 'Application Payment' records from bank/SMS 'Withdrawal Payment' proofs."""
    texts: list[str] = []
    for item in regions_or_texts:
        if isinstance(item, str):
            texts.append(item)
        elif isinstance(item, dict):
            texts.append(str(item.get("text", "")))
    joined = " \n ".join(texts).lower()

    has_requested = any(_REQUESTED_LABEL_RE.search(t.strip()) or "requested" in t.lower() for t in texts)
    has_fee = any("fee" in t.lower() for t in texts)
    has_credited_lbl = any(_CREDITED_LABEL_RE.search(t.strip()) or t.strip().lower() == "credited" for t in texts)
    has_account_records = "account records" in joined
    has_app_tabs = ("recharge" in joined and "withdraw" in joined)
    has_bank_withdrawal = any(_BANK_WITHDRAWAL_LABEL_RE.search(t) for t in texts)

    if has_account_records or (has_requested and (has_fee or has_credited_lbl)):
        return "Application Payment"
    if has_app_tabs and (has_bank_withdrawal or "success" in joined):
        return "Application Payment"
    return "Withdrawal Payment"


def _find_withdrawal_breakdown(regions: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Locate linked Bank Withdrawal -> Requested -> Fee(%) -> Credited regions cleanly."""
    amt_entries: list[dict[str, Any]] = []
    for idx, reg in enumerate(regions):
        rid = str(reg.get("id", f"reg_{idx}"))
        txt = str(reg.get("text", ""))
        found = find_amount_match(txt, allow_standalone_decimal=True)
        if not found:
            continue
        cents = _parse_amount_cents(found["originalAmount"])
        if cents is None or cents <= 0:
            continue
        has_coords = reg.get("x") is not None and reg.get("y") is not None
        x = float(reg.get("x") or 0.0)
        y = float(reg.get("y") or 0.0)
        w = float(reg.get("width") or 0.0)
        h = float(reg.get("height") or 0.0)
        amt_entries.append({
            "idx": idx,
            "id": rid,
            "text": txt,
            "match": found,
            "cents": cents,
            "hasCoords": has_coords,
            "x": x,
            "y": y,
            "w": w,
            "h": h,
            "cx": x + w / 2.0,
            "cy": y + h / 2.0,
        })

    if len(amt_entries) < 2:
        return None

    req_lbl: dict[str, Any] | None = None
    fee_lbl: dict[str, Any] | None = None
    cred_lbl: dict[str, Any] | None = None
    bank_lbl: dict[str, Any] | None = None
    fee_rate = 10.0

    for idx, reg in enumerate(regions):
        txt = str(reg.get("text", "")).strip()
        if not txt:
            continue
        info = {
            "idx": idx,
            "text": txt,
            "hasCoords": reg.get("x") is not None and reg.get("y") is not None,
            "x": float(reg.get("x") or 0.0),
            "y": float(reg.get("y") or 0.0),
            "w": float(reg.get("width") or 0.0),
            "h": float(reg.get("height") or 0.0),
        }
        info["cx"] = info["x"] + info["w"] / 2.0
        info["cy"] = info["y"] + info["h"] / 2.0

        if req_lbl is None and _REQUESTED_LABEL_RE.search(txt):
            req_lbl = info
        elif fee_lbl is None:
            fm = _FEE_LABEL_RE.search(txt)
            if fm and len(txt) <= 24:
                fee_lbl = info
                if fm.group(1):
                    parsed_rate = float(fm.group(1))
                    if 0.0 < parsed_rate < 100.0:
                        fee_rate = parsed_rate
        if cred_lbl is None and _CREDITED_LABEL_RE.search(txt):
            cred_lbl = info
        if bank_lbl is None and _BANK_WITHDRAWAL_LABEL_RE.search(txt) and "via" not in txt.lower():
            bank_lbl = info

    if req_lbl is None and fee_lbl is None and cred_lbl is None:
        return None

    def pick_below(lbl: dict[str, Any] | None, exclude_ids: set[str]) -> dict[str, Any] | None:
        if lbl is None:
            return None
        if lbl["hasCoords"]:
            # First check same horizontal row to the right (e.g. Withdrawal History: "Requested Amount   ₹700.00")
            row_cands: list[tuple[float, dict[str, Any]]] = []
            for a in amt_entries:
                if a["id"] in exclude_ids or not a["hasCoords"]:
                    continue
                max_h = max(lbl["h"], a["h"], 16.0)
                if abs(a["cy"] - lbl["cy"]) <= max_h * 0.65 and a["x"] > lbl["x"]:
                    row_cands.append((abs(a["cy"] - lbl["cy"]) + a["x"] * 0.005, a))
            if row_cands:
                row_cands.sort(key=lambda item: item[0])
                return row_cands[0][1]

            cands: list[tuple[float, dict[str, Any]]] = []
            for a in amt_entries:
                if a["id"] in exclude_ids or not a["hasCoords"]:
                    continue
                dy = a["y"] - lbl["y"]
                max_h = max(lbl["h"], a["h"], 16.0)
                if dy < -max_h * 0.25 or dy > max_h * 4.5:
                    continue
                dx = min(abs(a["cx"] - lbl["cx"]), abs(a["x"] - lbl["x"]))
                tol_x = max(lbl["w"], a["w"], 80.0) * 1.15
                if dx <= tol_x:
                    cands.append((abs(dy) + dx * 0.5, a))
            if cands:
                cands.sort(key=lambda item: item[0])
                return cands[0][1]
        # Order fallback for coordinate-less test payloads
        for a in amt_entries:
            if a["id"] not in exclude_ids and a["idx"] > lbl["idx"] and (a["idx"] - lbl["idx"]) <= 5:
                return a
        return None

    used: set[str] = set()
    req_entry = pick_below(req_lbl, used)
    if req_entry:
        used.add(req_entry["id"])
    fee_entry = pick_below(fee_lbl, used)
    if fee_entry:
        used.add(fee_entry["id"])
    cred_entry = pick_below(cred_lbl, used)
    if cred_entry:
        used.add(cred_entry["id"])

    if not req_entry or not (fee_entry or cred_entry):
        return None

    primary_entry: dict[str, Any] | None = None
    if bank_lbl is not None and bank_lbl["hasCoords"]:
        row_cands: list[tuple[float, dict[str, Any]]] = []
        for a in amt_entries:
            if a["id"] in used or not a["hasCoords"]:
                continue
            max_h = max(bank_lbl["h"], a["h"], 16.0)
            if abs(a["cy"] - bank_lbl["cy"]) <= max_h * 1.35 and a["x"] > bank_lbl["x"]:
                row_cands.append((abs(a["cy"] - bank_lbl["cy"]) + a["x"] * 0.01, a))
        if row_cands:
            row_cands.sort(key=lambda item: item[0])
            primary_entry = row_cands[0][1]

    if primary_entry is None:
        for a in amt_entries:
            if a["id"] not in used and abs(a["cents"] - req_entry["cents"]) <= 1:
                primary_entry = a
                used.add(a["id"])
                break

    # Withdrawal History layout: top big amount above "To: <Name>" is the final NET CREDITED amount
    if cred_entry is None and fee_entry is not None:
        expected_net = req_entry["cents"] - fee_entry["cents"]
        for a in amt_entries:
            if a["id"] not in used and abs(a["cents"] - expected_net) <= 200:
                cred_entry = a
                used.add(a["id"])
                break
        if cred_entry is None and primary_entry is None:
            above_cands = [
                a for a in amt_entries
                if a["id"] not in used and a["hasCoords"] and req_entry["hasCoords"] and a["y"] < req_entry["y"]
            ]
            if above_cands:
                above_cands.sort(key=lambda item: item["y"])
                cred_entry = above_cands[0]
                used.add(cred_entry["id"])

    roles: dict[str, dict[str, Any]] = {"requested": req_entry}
    if primary_entry is not None:
        roles["primary"] = primary_entry
    if fee_entry is not None:
        roles["fee"] = fee_entry
    if cred_entry is not None:
        roles["credited"] = cred_entry
    return {"feeRate": fee_rate, "roles": roles}


def _recalculate_breakdown_texts(
    breakdown: dict[str, Any], req_cents: int, current_texts: dict[str, str] | None = None
) -> tuple[dict[str, str], dict[str, dict[str, str]]]:
    roles = breakdown["roles"]
    fee_rate = float(breakdown["feeRate"])
    rate_dec = Decimal(str(fee_rate)) / Decimal("100")
    fee_cents = int((Decimal(req_cents) * rate_dec).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    cred_cents = max(0, req_cents - fee_cents)

    role_cents = {
        "primary": req_cents,
        "requested": req_cents,
        "fee": fee_cents,
        "credited": cred_cents,
    }
    role_names = {
        "primary": "Bank Withdrawal",
        "requested": "Requested",
        "fee": f"Fee ({int(fee_rate) if fee_rate.is_integer() else fee_rate}%)",
        "credited": "Credited",
    }

    updates: dict[str, str] = {}
    meta_by_rid: dict[str, dict[str, str]] = {}
    for rkey, entry in roles.items():
        rid = entry["id"]
        src_text = (current_texts or {}).get(rid, entry["text"])
        found = find_amount_match(src_text, allow_standalone_decimal=True) or entry["match"]
        next_num = _format_amount_cents(
            role_cents[rkey],
            entry["match"]["originalAmount"],
            prefix=found["prefix"],
            force_decimals=("." in entry["match"]["originalAmount"]),
        )
        updates[rid] = src_text[: found["startIndex"]] + next_num + src_text[found["endIndex"] :]
        meta_by_rid[rid] = {
            "prefix": found["prefix"],
            "original": entry["match"]["originalAmount"],
            "current": next_num,
            "roleLabel": role_names[rkey],
        }
    return updates, meta_by_rid


_BALANCE_CONTEXT_RE = re.compile(
    r"\b(?:aval\.?\s*bal(?:ance)?|avl\.?\s*bal(?:ance)?|available\s+bal(?:ance)?|"
    r"closing\s+bal(?:ance)?|curr(?:ent)?\s+bal(?:ance)?|total\s+bal(?:ance)?|bal(?:ance)?)\b",
    re.IGNORECASE,
)
_TX_CREDITED_CONTEXT_RE = re.compile(
    r"\b(?:credited|credit|received|transferred|paid|deposited|payout|withdrawal|sent)\b",
    re.IGNORECASE,
)


def _generate_balance_greater_than_cents(
    min_cents: int, template_str: str, rng: random.Random | None = None
) -> int:
    r = rng or random
    base = max(0, int(min_cents))
    preserve_whole = "." not in template_str or template_str.endswith(".00")
    max_cap_cents = 4999900 if preserve_whole else 4999999
    if base < max_cap_cents - 1000:
        headroom_whole = (max_cap_cents - base) // 100
        min_extra_whole = min(max(150, int(base * 0.08) // 100), max(1, headroom_whole // 2))
        extra_whole = r.randint(max(1, min_extra_whole), max(1, headroom_whole))
        extra_frac = 0 if preserve_whole else r.randint(0, 99)
        cand = base + extra_whole * 100 + extra_frac
        if cand >= 5000000:
            cand = base + extra_whole * 100
        return cand if base < cand < 5000000 else min(max_cap_cents, base + 50000)

    min_extra = max(15000, int(base * 0.08))
    max_extra = max(min_extra + 50000, int(max(base, 100000) * 0.75))
    extra_whole = r.randint(max(1, min_extra // 100), max(2, max_extra // 100))
    extra_frac = 0 if preserve_whole else r.randint(0, 99)
    cand = base + extra_whole * 100 + extra_frac
    return cand if cand > base else base + 50000


def _find_withdrawal_proof_roles(
    regions: list[dict[str, Any]], allow_standalone_decimal: bool
) -> dict[str, Any]:
    """Identify the primary transaction/credited region and any Available Balance region."""
    amt_entries: list[dict[str, Any]] = []
    for idx, reg in enumerate(regions):
        txt = str(reg.get("text", ""))
        found = find_amount_match(txt, allow_standalone_decimal=allow_standalone_decimal)
        if not found:
            continue
        prev_txt = str(regions[idx - 1].get("text", "")) if idx > 0 else ""
        is_balance = bool(_BALANCE_CONTEXT_RE.search(txt) or _BALANCE_CONTEXT_RE.search(prev_txt))
        is_tx_hint = bool(
            not is_balance
            and (_TX_CREDITED_CONTEXT_RE.search(txt) or _TX_CREDITED_CONTEXT_RE.search(prev_txt))
        )
        amt_entries.append({
            "idx": idx,
            "id": str(reg["id"]),
            "text": txt,
            "match": found,
            "isBalance": is_balance,
            "isTxHint": is_tx_hint,
        })

    tx_target: dict[str, Any] | None = None
    non_bal = [e for e in amt_entries if not e["isBalance"]]
    for e in non_bal:
        if e["isTxHint"]:
            tx_target = e
            break
    if tx_target is None and non_bal:
        tx_target = non_bal[0]
    if tx_target is None and amt_entries:
        tx_target = amt_entries[0]

    tx_orig_cents = (
        _parse_amount_cents(tx_target["match"]["originalAmount"])
        if tx_target is not None
        else None
    )
    balance_ids = {
        e["id"]
        for e in amt_entries
        if e["isBalance"] and (tx_target is None or e["id"] != tx_target["id"])
    }
    duplicate_tx_ids = {
        e["id"]
        for e in non_bal
        if tx_target is not None
        and e["id"] != tx_target["id"]
        and tx_orig_cents is not None
        and (_parse_amount_cents(e["match"]["originalAmount"]) or -1) // 100 == tx_orig_cents // 100
    }
    return {
        "txTargetId": tx_target["id"] if tx_target else None,
        "duplicateTxIds": duplicate_tx_ids,
        "balanceIds": balance_ids,
    }


def extract_credited_cents_from_plan(plan: dict[str, Any]) -> int | None:
    """Return final Credited cents from a computed smart-field plan (or primary amount)."""
    amounts = plan.get("amounts") or []
    for item in amounts:
        if str(item.get("roleLabel") or "").lower() == "credited":
            return _parse_amount_cents(str(item.get("current") or ""))
    if amounts:
        return _parse_amount_cents(str(amounts[-1].get("current") or ""))
    return None


def build_smart_field_plan(
    regions: list[dict[str, Any]],
    now: datetime | None = None,
    rng: random.Random | None = None,
    override_credited_cents: int | None = None,
) -> dict[str, Any]:
    """Inspect OCR regions and compute automated Date, Time (12h/24h matched), and Amount edits."""
    current_dt = now or datetime.now()
    clock_mode = detect_document_clock_mode([str(r.get("text", "")) for r in regions])
    has_explicit_amount = any(
        find_amount_match(str(r.get("text", "")), allow_standalone_decimal=False) is not None
        for r in regions
    )

    breakdown = _find_withdrawal_breakdown(regions) if override_credited_cents is None else None
    linked_updates: dict[str, str] = {}
    linked_meta: dict[str, dict[str, str]] = {}
    if breakdown is not None:
        roles = breakdown["roles"]
        anchor = roles.get("primary") or roles["requested"]
        cred = roles.get("credited")
        req_cents = _generate_linked_withdrawal_cents(
            anchor["match"]["originalAmount"],
            cred["match"]["originalAmount"] if cred else None,
            breakdown["feeRate"],
            rng=rng,
        )
        linked_updates, linked_meta = _recalculate_breakdown_texts(breakdown, req_cents)

    proof_roles = (
        _find_withdrawal_proof_roles(regions, allow_standalone_decimal=not has_explicit_amount)
        if override_credited_cents is not None
        else {"txTargetId": None, "duplicateTxIds": set(), "balanceIds": set()}
    )

    dates: list[dict[str, str]] = []
    times: list[dict[str, str]] = []
    amounts: list[dict[str, str]] = []
    names: list[dict[str, str]] = []
    updates: dict[str, str] = {}

    for reg in regions:
        rid = str(reg["id"])
        orig = str(reg.get("text", ""))
        cur = orig

        cur, n_match = replace_recipient_name(cur, rng=rng)
        if n_match:
            names.append({
                "regionId": rid,
                "prefix": n_match["prefix"],
                "original": n_match["original"],
                "current": n_match["replaced"],
            })

        cur, d_matches = replace_dates_with_system_date(cur, current_dt)
        for m in d_matches:
            dates.append({"regionId": rid, "original": m["original"], "current": m["replaced"]})

        cur, t_matches = replace_times_with_system_time(
            cur, current_dt, clock_mode, has_date_context=bool(d_matches)
        )
        for m in t_matches:
            times.append({"regionId": rid, "original": m["original"], "current": m["replaced"]})

        if rid in linked_meta and rid in linked_updates:
            meta = linked_meta[rid]
            if not d_matches and not t_matches:
                cur = linked_updates[rid]
            else:
                found_here = find_amount_match(cur, allow_standalone_decimal=True)
                if found_here:
                    cur = cur[: found_here["startIndex"]] + meta["current"] + cur[found_here["endIndex"] :]
            amounts.append(
                {
                    "regionId": rid,
                    "prefix": meta["prefix"],
                    "original": meta["original"],
                    "current": meta["current"],
                    "roleLabel": meta["roleLabel"],
                }
            )
        elif override_credited_cents is not None and rid == proof_roles["txTargetId"]:
            found_tx = find_amount_match(cur, allow_standalone_decimal=not has_explicit_amount)
            if found_tx:
                next_num = _format_amount_cents(
                    override_credited_cents,
                    found_tx["originalAmount"],
                    prefix=found_tx["prefix"],
                    force_decimals=("." in found_tx["originalAmount"]),
                )
                cur = cur[: found_tx["startIndex"]] + next_num + cur[found_tx["endIndex"] :]
                amounts.append(
                    {
                        "regionId": rid,
                        "prefix": found_tx["prefix"],
                        "original": found_tx["originalAmount"],
                        "current": next_num,
                        "roleLabel": "Credited Match",
                    }
                )
        elif override_credited_cents is not None and rid in proof_roles.get("duplicateTxIds", set()):
            found_dup = find_amount_match(cur, allow_standalone_decimal=not has_explicit_amount)
            if found_dup:
                has_dec = "." in found_dup["originalAmount"]
                target_dup_cents = override_credited_cents if has_dec else int(round(override_credited_cents / 100.0)) * 100
                next_dup = _format_amount_cents(
                    target_dup_cents,
                    found_dup["originalAmount"],
                    prefix=found_dup["prefix"],
                    force_decimals=has_dec,
                )
                cur = cur[: found_dup["startIndex"]] + next_dup + cur[found_dup["endIndex"] :]
                amounts.append(
                    {
                        "regionId": rid,
                        "prefix": found_dup["prefix"],
                        "original": found_dup["originalAmount"],
                        "current": next_dup,
                        "roleLabel": "Credited Match",
                    }
                )
        elif override_credited_cents is not None and rid in proof_roles["balanceIds"]:
            found_bal = find_amount_match(cur, allow_standalone_decimal=not has_explicit_amount)
            if found_bal:
                bal_cents = _generate_balance_greater_than_cents(
                    override_credited_cents, found_bal["originalAmount"], rng=rng
                )
                next_bal = _format_amount_cents(
                    bal_cents,
                    found_bal["originalAmount"],
                    prefix=found_bal["prefix"],
                    force_decimals=("." in found_bal["originalAmount"]),
                )
                cur = cur[: found_bal["startIndex"]] + next_bal + cur[found_bal["endIndex"] :]
                amounts.append(
                    {
                        "regionId": rid,
                        "prefix": found_bal["prefix"],
                        "original": found_bal["originalAmount"],
                        "current": next_bal,
                        "roleLabel": "Balance (> Credited)",
                    }
                )
        else:
            cur, a_match = replace_amount_with_random(
                cur, rng=rng, allow_standalone_decimal=not has_explicit_amount
            )
            if a_match:
                amounts.append(
                    {
                        "regionId": rid,
                        "prefix": a_match["prefix"],
                        "original": a_match["original"],
                        "current": a_match["replaced"],
                    }
                )

        if cur != orig:
            cur = re.sub(r"(\b(?:19|20)\d{2})(at|on)(?=\s*\d{1,2}:)", r"\1 \2", cur, flags=re.IGNORECASE)
            cur = re.sub(r"(?<![A-Za-z])(at|on)(\d{1,2}:)", r"\1 \2", cur, flags=re.IGNORECASE)
            updates[rid] = cur

    # Join line-wrapped DMY dates like "... 15-12-" on line i + "2026 ..." on line i+1
    for i in range(len(regions) - 1):
        rid_a = str(regions[i]["id"])
        rid_b = str(regions[i + 1]["id"])
        orig_a = str(regions[i].get("text", ""))
        orig_b = str(regions[i + 1].get("text", ""))
        m_a = re.search(r"(?<![\d/.-])(\d{1,2})([/.-])(\d{1,2})\2\s*$", orig_a)
        m_b = re.match(r"^(\d{2}|\d{4})(?![\d/.-])", orig_b)
        if not m_a or not m_b:
            continue
        d_val, sep_ch, m_val = int(m_a.group(1)), m_a.group(2), int(m_a.group(3))
        if not (1 <= d_val <= 31 and 1 <= m_val <= 12):
            continue
        y_tok = m_b.group(1)
        dd_str = f"{current_dt.day:02d}" if len(m_a.group(1)) == 2 else str(current_dt.day)
        mm_str = f"{current_dt.month:02d}" if len(m_a.group(3)) == 2 else str(current_dt.month)
        yy_str = str(current_dt.year) if len(y_tok) == 4 else f"{current_dt.year % 100:02d}"
        cur_a = updates.get(rid_a, orig_a)
        cur_b = updates.get(rid_b, orig_b)
        upd_a = re.sub(
            r"(?<![\d/.-])(\d{1,2})([/.-])(\d{1,2})\2(\s*)$",
            lambda m: f"{dd_str}{m.group(2)}{mm_str}{m.group(2)}{m.group(4)}",
            cur_a,
        )
        upd_b = re.sub(r"^(\d{2}|\d{4})(?![\d/.-])", yy_str, cur_b)
        if upd_a != cur_a:
            updates[rid_a] = upd_a
        if upd_b != cur_b:
            updates[rid_b] = upd_b
        dates.append({
            "regionId": rid_a,
            "original": f"{m_a.group(1)}{sep_ch}{m_a.group(3)}{sep_ch}{y_tok}",
            "current": f"{dd_str}{sep_ch}{mm_str}{sep_ch}{yy_str}",
        })

    return {
        "clockMode": clock_mode,
        "linkedWithdrawal": breakdown is not None,
        "category": classify_payment_category(regions),
        "dates": dates,
        "times": times,
        "amounts": amounts,
        "names": names,
        "updates": updates,
    }
