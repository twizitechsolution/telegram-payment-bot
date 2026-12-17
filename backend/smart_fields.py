"""Server-side mirror of PhoText's Date, Time (12h/24h), and digit-preserving Amount logic."""

from __future__ import annotations

import random
import re
from datetime import datetime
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
    r"\b(\d{1,2})(?:st|nd|rd|th)?([\s-]+)"
    r"(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|"
    r"Aug(?:ust)?|Sep(?:t|tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
    r"(?:([\s,]+)'?(\d{2,4}))?\b",
    re.IGNORECASE,
)
_TEXT_MDY_RE = re.compile(
    r"\b(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|"
    r"Aug(?:ust)?|Sep(?:t|tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\s+"
    r"(\d{1,2})(?:st|nd|rd|th)?(?:(,\s*|\s+)'?(\d{2,4}))?\b",
    re.IGNORECASE,
)

_CLOCK_12H_RE = re.compile(r"\b(1[0-2]|0?[1-9]):([0-5]\d)(?::([0-5]\d))?(\s*)(AM|PM|am|pm)\b")
_CLOCK_24H_RE = re.compile(
    r"(?<![.\d:])([01]?\d|2[0-3]):([0-5]\d)(?::([0-5]\d))?(?!\s*(?:AM|PM|am|pm)|[.\d])"
)
_RELATIVE_TIMING_RE = re.compile(
    r"(?:^|([·•|]\s*))\b(Just\s+now|Now|\d{1,2}\s*(?:m|min|mins|hr|hrs|h)(?:\s+ago)?)\b(?=\s*(?:$|[·•|]))",
    re.IGNORECASE,
)

_CURRENCY_AMOUNT_RE = re.compile(
    r"((?:₹|Rs\.?|INR|USD|EUR|GBP|\$|€|£)\s*)([\d,]+(?:\.\d{1,2})?)(?![A-Za-z])",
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
            d_str, sep1, m_word, sep2, y_str = (
                m.group(1), m.group(2), m.group(3), m.group(4), m.group(5)
            )
            if m_word.lower() not in _MONTH_INDEX or not (1 <= int(d_str) <= 31):
                return m.group(0)
            dd = f"{day_num:02d}" if len(d_str) == 2 else str(day_num)
            target_month = _MONTHS_FULL[now.month - 1] if len(m_word) > 4 else _MONTHS_SHORT[now.month - 1]
            styled = _match_month_casing(m_word, target_month)
            y_suffix = f"{sep2}{year_full if len(y_str) == 4 else year_short}" if y_str else ""
            replaced = f"{dd}{sep1}{styled}{y_suffix}"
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


def detect_document_clock_mode(texts: list[str]) -> str:
    """Infer document-wide '12h' vs '24h' clock format across all lines."""
    has_explicit_ampm = False
    has_unambiguous_24h = False
    has_bare_single_hour = False

    for raw in texts:
        if _CLOCK_12H_RE.search(raw):
            has_explicit_ampm = True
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
    text: str, now: datetime, clock_mode: str = "24h"
) -> tuple[str, list[dict[str, str]]]:
    h24 = now.hour
    h12 = h24 % 12 or 12
    mm = f"{now.minute:02d}"
    ss = f"{now.second:02d}"
    matches: list[dict[str, str]] = []

    def sub_12h(m: re.Match[str]) -> str:
        h_str, s_str, gap, mer = m.group(1), m.group(3), m.group(4), m.group(5)
        hour = f"{h12:02d}" if len(h_str) == 2 else str(h12)
        sec_part = f":{ss}" if s_str else ""
        ampm_raw = "PM" if h24 >= 12 else "AM"
        ampm = ampm_raw.lower() if mer.islower() else ampm_raw
        replaced = f"{hour}:{mm}{sec_part}{gap}{ampm}"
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


def build_smart_field_plan(
    regions: list[dict[str, Any]],
    now: datetime | None = None,
    rng: random.Random | None = None,
) -> dict[str, Any]:
    """Inspect OCR regions and compute automated Date, Time (12h/24h matched), and Amount edits."""
    current_dt = now or datetime.now()
    clock_mode = detect_document_clock_mode([str(r.get("text", "")) for r in regions])
    has_explicit_amount = any(
        find_amount_match(str(r.get("text", "")), allow_standalone_decimal=False) is not None
        for r in regions
    )

    dates: list[dict[str, str]] = []
    times: list[dict[str, str]] = []
    amounts: list[dict[str, str]] = []
    updates: dict[str, str] = {}

    for reg in regions:
        rid = str(reg["id"])
        orig = str(reg.get("text", ""))
        cur = orig

        cur, d_matches = replace_dates_with_system_date(cur, current_dt)
        for m in d_matches:
            dates.append({"regionId": rid, "original": m["original"], "current": m["replaced"]})

        cur, t_matches = replace_times_with_system_time(cur, current_dt, clock_mode)
        for m in t_matches:
            times.append({"regionId": rid, "original": m["original"], "current": m["replaced"]})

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
            updates[rid] = cur

    return {
        "clockMode": clock_mode,
        "dates": dates,
        "times": times,
        "amounts": amounts,
        "updates": updates,
    }
