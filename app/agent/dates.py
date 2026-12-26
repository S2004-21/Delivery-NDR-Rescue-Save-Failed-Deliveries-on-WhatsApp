"""IST date and delivery slot parsing & validation.

Business rules (Asia/Kolkata):
- Allowed re-attempt window: today to +3 days IST.
- Sundays are never allowed (e.g. 27 Dec 2026 is a Sunday).
- Note: "kal" can mean yesterday or tomorrow; per plan, treat it as tomorrow.
"""

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")

_WEEKDAYS: dict[str, int] = {
    "monday": 0, "mon": 0, "somwar": 0, "somvaar": 0, "सोमवार": 0, "திங்கள்": 0,
    "tuesday": 1, "tue": 1, "tues": 1, "mangalwar": 1, "mangalvaar": 1, "मंगलवार": 1, "செவ்வாய்": 1,
    "wednesday": 2, "wed": 2, "budhwar": 2, "budhvaar": 2, "बुधवार": 2, "புதன்": 2,
    "thursday": 3, "thu": 3, "thurs": 3, "guruwar": 3, "guruvaar": 3, "गुरुवार": 3, "வியாழன்": 3,
    "friday": 4, "fri": 4, "shukrawar": 4, "shukravaar": 4, "शुक्रवार": 4, "வெள்ளி": 4,
    "saturday": 5, "sat": 5, "shaniwar": 5, "shanivaar": 5, "शनिवार": 5, "சனி": 5,
    "sunday": 6, "sun": 6, "raviwar": 6, "ravivaar": 6, "itwar": 6, "रविवार": 6, "ஞாயிறு": 6,
}

_MONTHS: dict[str, int] = {
    "jan": 1, "january": 1,
    "feb": 2, "february": 2,
    "mar": 3, "march": 3,
    "apr": 4, "april": 4,
    "may": 5,
    "jun": 6, "june": 6,
    "jul": 7, "july": 7,
    "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10,
    "nov": 11, "november": 11,
    "dec": 12, "december": 12,
}

_SLOT_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "morning",
        re.compile(
            r"(?i)\b(morning|morn|subah|subha|savere|mrng|kaalai|kalai)\b"
            r"|सुबह|सवेरे|காலை"
        ),
    ),
    (
        "afternoon",
        re.compile(
            r"(?i)\b(afternoon|noon|dopahar|dopahr|dupahar|after\s*noon|madhiyam|madiyam)\b"
            r"|दोपहर|மதியம்"
        ),
    ),
    (
        "evening",
        re.compile(
            r"(?i)\b(evening|eve|evng|shaam|sham|shyam|maalai|malai|sayankalam)\b"
            r"|शाम|सांय|மாலை"
        ),
    ),
]


@dataclass(frozen=True)
class DateValidationResult:
    valid: bool
    resolved_date: date | None
    reason: str | None = None  # past | too_far | sunday | unparsed
    valid_options: tuple[date, ...] = ()


def now_ist() -> datetime:
    return datetime.now(IST)


def today_ist() -> date:
    return now_ist().date()


def valid_delivery_dates(
    ref_today: date | None = None,
    max_days_ahead: int = 3,
    disallow_sunday: bool = True,
) -> tuple[date, ...]:
    base = ref_today or today_ist()
    result: list[date] = []
    for offset in range(0, max_days_ahead + 1):
        candidate = base + timedelta(days=offset)
        if disallow_sunday and candidate.weekday() == 6:
            continue
        result.append(candidate)
    return tuple(result)


def format_date_short(d: date) -> str:
    return d.strftime("%a %d %b")


def format_valid_dates(dates: tuple[date, ...]) -> str:
    return ", ".join(format_date_short(d) for d in dates)


def extract_slot(text: str) -> str | None:
    if not text:
        return None
    for slot, pattern in _SLOT_PATTERNS:
        if pattern.search(text):
            return slot
    # Numeric time hints (e.g. "10 am", "2 pm", "6 pm")
    m = re.search(r"(?i)\b(1[0-2]|0?[1-9])\s*(am|pm)\b", text)
    if m:
        hour = int(m.group(1)) % 12
        if m.group(2).lower() == "pm":
            hour += 12
        if 6 <= hour < 12:
            return "morning"
        if 12 <= hour < 17:
            return "afternoon"
        if 17 <= hour <= 22:
            return "evening"
    return None


def _strip_negated_phrases(text: str) -> str:
    """Handle corrections like 'kal nahi, parso shaam' or 'not tomorrow, Monday'."""
    cleaned = re.sub(
        r"(?i)\b(?:kal|tomorrow|aaj|today|parso|parson|naalai|nalai)\s+(?:nahi|nahin|nhi|nai|illa|illai|mat)\b",
        " ",
        text,
    )
    cleaned = re.sub(
        r"(?i)\b(?:not|no)\s+(?:kal|tomorrow|today|day\s+after(?:\s+tomorrow)?)\b",
        " ",
        cleaned,
    )
    cleaned = re.sub(r"(?:कल|आज|परसों)\s*(?:नहीं|ना)", " ", cleaned)
    cleaned = re.sub(r"(?:நாளை|இன்று)\s*(?:இல்லை|வேண்டாம்)", " ", cleaned)
    return cleaned


def parse_date_phrase(text: str, ref_today: date | None = None) -> date | None:
    """Extract a target date from English, Hindi, Hinglish, or Tamil text."""
    if not text:
        return None
    base = ref_today or today_ist()
    cleaned = _strip_negated_phrases(text)
    low = cleaned.lower()

    # Check ISO date YYYY-MM-DD
    m = re.search(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b", low)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None

    # Check DD/MM(/YYYY) or DD-MM(-YYYY)
    m = re.search(r"\b(\d{1,2})[/-](\d{1,2})(?:[/-](\d{2,4}))?\b", low)
    if m:
        day, month = int(m.group(1)), int(m.group(2))
        year_raw = m.group(3)
        year = base.year
        if year_raw:
            y = int(year_raw)
            year = y + 2000 if y < 100 else y
        try:
            parsed = date(year, month, day)
            if not year_raw and (parsed - base).days < -180:
                parsed = date(year + 1, month, day)
            return parsed
        except ValueError:
            return None

    # Check "28 Dec" / "Dec 28"
    month_names = "|".join(sorted(_MONTHS.keys(), key=len, reverse=True))
    m = re.search(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+({month_names})\b", low)
    if m:
        day, month = int(m.group(1)), _MONTHS[m.group(2)]
        try:
            parsed = date(base.year, month, day)
            if (parsed - base).days < -180:
                parsed = date(base.year + 1, month, day)
            return parsed
        except ValueError:
            return None
    m = re.search(rf"\b({month_names})\s+(\d{{1,2}})(?:st|nd|rd|th)?\b", low)
    if m:
        month, day = _MONTHS[m.group(1)], int(m.group(2))
        try:
            parsed = date(base.year, month, day)
            if (parsed - base).days < -180:
                parsed = date(base.year + 1, month, day)
            return parsed
        except ValueError:
            return None

    # Check "in N days" / "N din baad"
    m = re.search(r"\bin\s+(\d{1,2})\s+days?\b|\b(\d{1,2})\s+din\s+baad\b", low)
    if m:
        days = int(m.group(1) or m.group(2))
        return base + timedelta(days=days)

    # Check day-after-tomorrow BEFORE tomorrow/kal so "naalai marunal" matches +2
    if re.search(
        r"\b(day\s+after(?:\s+tomorrow)?|overmorrow|parso|parson|naalai\s+maruna?l|naalaikku\s+maruna?l|maruna?l)\b"
        r"|परसों|परसो|நாளை\s*மறுநாள்|மறுநாள்",
        low,
    ):
        return base + timedelta(days=2)

    # Yesterday (explicit past check)
    if re.search(r"\byesterday\b|\bneetru\b|\bnetru\b|நேற்று", low):
        return base - timedelta(days=1)

    # Tomorrow (including "kal" per implementation plan)
    if re.search(r"\b(tomorrow|tmrw|tmr|kal|naalai|nalai|naalaikku|nalaikku)\b|कल|நாளைக்கு|நாளை", low):
        return base + timedelta(days=1)

    # Today
    if re.search(r"\b(today|tdy|aaj|aj|indru|innaikku|inaikku)\b|आज|இன்று|இன்னைக்கு", low):
        return base

    # Weekday names
    for name, target_weekday in _WEEKDAYS.items():
        if name.isascii():
            if re.search(rf"\b{re.escape(name)}\b", low):
                delta = (target_weekday - base.weekday()) % 7
                return base + timedelta(days=delta)
        else:
            if name in cleaned:
                delta = (target_weekday - base.weekday()) % 7
                return base + timedelta(days=delta)

    return None


def validate_reattempt_date(
    target: date | None,
    *,
    ref_today: date | None = None,
    max_days_ahead: int = 3,
    disallow_sunday: bool = True,
) -> DateValidationResult:
    base = ref_today or today_ist()
    options = valid_delivery_dates(base, max_days_ahead=max_days_ahead, disallow_sunday=disallow_sunday)
    if target is None:
        return DateValidationResult(False, None, "unparsed", options)
    delta = (target - base).days
    if delta < 0:
        return DateValidationResult(False, target, "past", options)
    if delta > max_days_ahead:
        return DateValidationResult(False, target, "too_far", options)
    if disallow_sunday and target.weekday() == 6:
        return DateValidationResult(False, target, "sunday", options)
    return DateValidationResult(True, target, None, options)
