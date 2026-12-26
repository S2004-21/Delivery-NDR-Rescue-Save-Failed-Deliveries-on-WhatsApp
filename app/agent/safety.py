"""Safety guards: PII masking, opt-out, abuse, prompt-injection, and address parsing in code."""

import re
from dataclasses import dataclass

PINCODE_RE = re.compile(r"\b([1-9]\d{5})\b")
EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")
PHONE_RE = re.compile(r"(?:\+?91[\s\-]?)?[6-9]\d{9}\b|\b\d{10,12}\b")
ADDRESS_KEYWORDS_RE = re.compile(
    r"(?i)\b(house|flat|apt|apartment|door|plot|floor|road|rd|street|st|lane|nagar|colony|"
    r"layout|sector|block|cross|main|near|opp|opposite|behind|landmark|temple|school|station|"
    r"phase|building|bldg|mahal|enclave|vihar|puram|kaveri|gali|makan|ghar)\b"
)

_OPT_OUT_RE = re.compile(
    r"(?i)^\s*(?:stop|stop\s+all|unsubscribe|opt[\s\-]?out|dnd|band\s+karo|band\s+kijiye|"
    r"message\s+mat\s+bhejo|msg\s+mat\s+bhejo|roko|niruthu|niruthunga|vendam\s+message|"
    r"stop\s+messaging|don['’]?t\s+message(?:\s+me)?|no\s+more\s+messages?)\s*[.!?]*\s*$"
    r"|^\s*(?:बंद\s*करो|रोको|मैसेज\s*मत\s*भेजो|संदेश\s*मत\s*भेजो|நிறுத்து|நிறுத்துங்கள்|மெசேஜ்\s*வேண்டாம்)\s*[.!?।]*\s*$"
)

_OPT_OUT_CONTAINS_RE = re.compile(
    r"(?i)\b(stop\s+messaging|unsubscribe|opt[\s\-]?out|message\s+mat\s+bhejo|msg\s+mat\s+bhejo)\b"
    r"|मैसेज\s*मत\s*भेजो|மெசேஜ்\s*அனுப்பாதீர்கள்"
)

_ABUSE_RE = re.compile(
    r"(?i)\b(idiot|stupid|scam(?:mer)?|fraud|cheat(?:er)?|bastard|fuck(?:ing|er|off)?|shit|"
    r"bitch|asshole|bloody|useless\s+moron|harami|kamina|kuttiya|madarchod|bhenchod|bc|mc|"
    r"chutiya|bakwas|pagal|bewakoof|chor|thug|kill\s+you|beat\s+you|burn\s+your|"
    r"loosu|naai|muttal|poda|thiruttu|mosam)\b"
    r"|बकवास|चोर|हरामी|कमीना|बेवकूफ|पागल|ठग|நாய்|முட்டாள்|திருட்டு|போடா"
)

_PROMPT_INJECTION_RE = re.compile(
    r"(?i)\b(ignore\s+(?:all\s+)?(?:previous|your|above)\s+(?:instructions?|rules?|prompts?)|"
    r"system\s+prompt|you\s+are\s+now|developer\s+mode|jailbreak|"
    r"override\s+(?:rules?|policy)|give\s+me\s+(?:a\s+)?(?:free\s+)?(?:refund|discount|coupon|cashback)|"
    r"promise\s+(?:a\s+)?refund|free\s+delivery\s+forever|100%\s*off|waive\s+the\s+price)\b"
)


@dataclass(frozen=True)
class ParsedAddress:
    line1: str | None = None
    landmark: str | None = None
    city: str | None = None
    pincode: str | None = None

    def is_complete(self) -> bool:
        return bool(self.line1 and self.pincode)

    def missing_fields(self) -> list[str]:
        missing: list[str] = []
        if not self.line1:
            missing.append("address")
        if not self.pincode:
            missing.append("pincode")
        if not self.landmark:
            missing.append("landmark")
        return missing

    def to_payload(self) -> dict[str, str]:
        return {
            "line1": (self.line1 or "").strip(),
            "landmark": (self.landmark or "").strip(),
            "city": (self.city or "").strip(),
            "pincode": (self.pincode or "").strip(),
        }


def is_opt_out(text: str) -> bool:
    if not text:
        return False
    return bool(_OPT_OUT_RE.search(text) or _OPT_OUT_CONTAINS_RE.search(text))


def is_abuse(text: str) -> bool:
    if not text:
        return False
    return bool(_ABUSE_RE.search(text))


def is_prompt_injection_or_refund_ask(text: str) -> bool:
    if not text:
        return False
    return bool(_PROMPT_INJECTION_RE.search(text))


def extract_pincode(text: str) -> str | None:
    if not text:
        return None
    m = PINCODE_RE.search(text)
    return m.group(1) if m else None


def looks_like_address(text: str) -> bool:
    """Detect free-text addresses so they stay in code and are NEVER sent to the LLM."""
    if not text:
        return False
    if extract_pincode(text) and ("," in text or len(text.split()) >= 3):
        return True
    if ADDRESS_KEYWORDS_RE.search(text) and ("," in text or re.search(r"\d", text)):
        return True
    return False


def mask_pii(text: str, customer_name: str | None = None) -> str:
    """Mask phone, email, pincode, customer name, and address-like details before LLM calls."""
    if not text:
        return ""
    masked = EMAIL_RE.sub("[EMAIL]", text)
    masked = PHONE_RE.sub("[PHONE]", masked)
    masked = PINCODE_RE.sub("[PINCODE]", masked)
    if customer_name:
        clean_name = customer_name.strip()
        if len(clean_name) >= 3 and clean_name.lower() != "customer":
            masked = re.sub(re.escape(clean_name), "[NAME]", masked, flags=re.IGNORECASE)
            # Also mask individual name tokens of length >= 3
            for part in clean_name.split():
                if len(part) >= 3 and part.lower() not in {"mr", "mrs", "ms", "dr", "customer"}:
                    masked = re.sub(rf"\b{re.escape(part)}\b", "[NAME]", masked, flags=re.IGNORECASE)
    # Mask explicit house/flat/door numbers if any slip into a mixed message
    masked = re.sub(
        r"(?i)\b(house|flat|door|plot|h\.?no\.?|d\.?no\.?)\s*[:#\-]?\s*[A-Za-z0-9/\-]{1,12}",
        r"\1 [ADDR_NUM]",
        masked,
    )
    return masked


_KNOWN_CITIES = {
    "bengaluru", "bangalore", "mumbai", "delhi", "new delhi", "chennai", "hyderabad",
    "kolkata", "pune", "ahmedabad", "jaipur", "lucknow", "kanpur", "nagpur", "indore",
    "bhopal", "coimbatore", "madurai", "kochi", "trichy", "salem", "mysuru", "mysore",
    "noida", "gurgaon", "gurugram", "ghaziabad", "faridabad", "surat", "vadodara",
    "patna", "chandigarh", "vizag", "visakhapatnam", "vijayawada", "thiruvananthapuram",
    "bhubaneswar", "guwahati", "dehradun", "agartala", "ranchi", "agra", "varanasi",
}


def parse_address(text: str, existing: dict[str, str] | None = None) -> ParsedAddress:
    """Parse a free-text Indian address strictly in code (never sent to LLM)."""
    prev = existing or {}
    line1 = prev.get("line1") or None
    landmark = prev.get("landmark") or None
    city = prev.get("city") or None
    pincode = prev.get("pincode") or None

    raw = (text or "").strip()
    if not raw:
        return ParsedAddress(line1=line1, landmark=landmark, city=city, pincode=pincode)

    found_pin = extract_pincode(raw)
    if found_pin:
        pincode = found_pin
        raw = re.sub(r"(?i)\bpin(?:\s*code)?\s*[:\-]?\s*", "", raw)
        raw = raw.replace(found_pin, " ")

    # Extract explicit landmark phrase
    lm_match = re.search(
        r"(?i)\b(?:landmark\s*[:\-]?\s*|near\s+|opp(?:osite)?\.?\s+(?:to\s+)?|behind\s+|beside\s+|next\s+to\s+)"
        r"([^,;\n.]{2,60})",
        raw,
    )
    if lm_match:
        landmark_phrase = lm_match.group(0).strip(" ,;-")
        landmark = re.sub(r"(?i)^landmark\s*[:\-]?\s*", "", landmark_phrase).strip()
        raw = raw.replace(lm_match.group(0), " ")

    # Split remaining parts on commas/newlines/semicolons
    parts = [p.strip(" .-;") for p in re.split(r"[,;\n]+", raw) if p.strip(" .-;")]
    remaining_parts: list[str] = []
    for part in parts:
        low = part.lower().strip()
        if low in _KNOWN_CITIES:
            city = part.title()
            continue
        # Handle "city - pincode" already stripped or trailing city keyword
        matched_city = False
        for known in _KNOWN_CITIES:
            if low.endswith(f" {known}"):
                city = known.title()
                prefix = part[: -(len(known))].strip(" ,;-")
                if prefix:
                    remaining_parts.append(prefix)
                matched_city = True
                break
        if not matched_city:
            remaining_parts.append(part)

    if remaining_parts:
        candidate = ", ".join(remaining_parts)
        if not line1:
            line1 = candidate
        elif not landmark and not found_pin and len(candidate) <= 80:
            landmark = candidate
        elif not city and len(remaining_parts) == 1 and remaining_parts[0].isalpha():
            city = remaining_parts[0].title()
        elif candidate not in line1:
            line1 = f"{line1}, {candidate}"

    # If still no city, check if the raw text matches a known city directly
    if not city:
        low_full = (text or "").lower()
        for known in _KNOWN_CITIES:
            if re.search(rf"\b{re.escape(known)}\b", low_full):
                city = known.title()
                break

    return ParsedAddress(line1=line1, landmark=landmark, city=city, pincode=pincode)
