"""Multilingual PII detection and fail-closed scrubbing before LLM invocation.

Combines three layers (never relying on regex alone):
1. Unicode normalization (NFKC, Devanagari/Tamil/fullwidth digit normalization,
   zero-width/bidi control stripping).
2. Deterministic structured recognizers (Indian phone numbers, emails, 6-digit
   pincodes, AWBs/order refs, UPI VPAs, PAN, Aadhaar-like runs, payment cards,
   URLs with query strings) plus metadata-driven entity matching against known
   customer/shipment fields (`known_customer_name`, `known_phone`, `known_awb`,
   `known_address_line1`, `known_landmark`).
3. Scoped contextual detectors for English, Hindi (Devanagari), Hinglish, and
   common Tamil framing (names introduced by phrases, house/street address spans).

Security guarantees:
- Placeholder <-> original mappings remain strictly in memory inside
  `PiiScrubbingContext`, whose `__repr__` redacts all values and mappings.
- Zero customer pincodes, raw phones, emails, AWBs, or street addresses are
  forwarded in `scrubbed_text`.
- Post-scrub residual check fails closed (`safe_for_llm=False`) if any raw
  structured identifier survives scrubbing.
- Never logs raw customer messages or extracted PII.
"""

from dataclasses import dataclass, field
import re
import unicodedata
from typing import Any

# Zero-width, BOM, and bidi override characters commonly used to evade filters
_INVISIBLE_CHARS_RE = re.compile(
    r"[\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff\u00ad]"
)

# Digit translation maps for Devanagari, Tamil, Arabic-Indic, and fullwidth digits
_DIGIT_TRANSLATION: dict[int, str] = {}
for _base in (0x0966, 0x0BE6, 0x0660, 0x06F0, 0xFF10):
    for _offset in range(10):
        _DIGIT_TRANSLATION[_base + _offset] = str(_offset)

# Non-PII common words that must never trigger metadata/name false positives
_NAME_STOPWORDS: frozenset[str] = frozenset(
    {
        "at",
        "am",
        "an",
        "as",
        "be",
        "by",
        "do",
        "go",
        "ha",
        "hi",
        "if",
        "in",
        "is",
        "it",
        "me",
        "my",
        "no",
        "of",
        "ok",
        "on",
        "or",
        "so",
        "to",
        "up",
        "we",
        "home",
        "office",
        "work",
        "here",
        "there",
        "available",
        "busy",
        "not",
        "ghar",
        "par",
        "pe",
        "hun",
        "hoon",
        "hu",
        "hai",
        "nahi",
        "nhi",
        "kal",
        "aaj",
        "subah",
        "shaam",
        "dopahar",
        "delivery",
        "order",
        "parcel",
        "customer",
        "sir",
        "madam",
        "please",
        "thanks",
        "thank",
        "yes",
        "calling",
        "speaking",
        "out",
        "away",
        "ready",
        "fine",
        "good",
        "back",
        "coming",
        "waiting",
        "asking",
        "sending",
        "telling",
        "trying",
        "outside",
        "inside",
        "downstairs",
        "upstairs",
        "near",
        "shop",
        "gate",
        "road",
        "main",
        "mein",
        "mai",
        "aur",
        "mera",
        "meri",
        "mere",
        "naam",
        "name",
        "bol",
        "raha",
        "rahi",
        "baat",
        "kar",
        "bhai",
        "ji",
    }
)

# Structured deterministic patterns
_URL_RE = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)
_EMAIL_RE = re.compile(
    r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b"
)
_UPI_VPA_RE = re.compile(
    r"\b[A-Za-z0-9._\-]{2,}@(?:upi|ybl|ibl|axl|okicici|okhdfcbank|okaxis|oksbi|paytm|apl|ikwik|pingpay|fbl|jupiteraxis|sliceaxis|sbi|icici|hdfc)\b",
    re.IGNORECASE,
)
_CARD_RE = re.compile(r"(?<!\d)(?:\d[ \-]?){13,19}(?!\d)")
_AADHAAR_RE = re.compile(r"(?<!\d)[2-9]\d{3}[\s\-]\d{4}[\s\-]\d{4}(?!\d)|(?<!\d)[2-9]\d{11}(?!\d)")
_PAN_RE = re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b", re.IGNORECASE)
_PHONE_RE = re.compile(
    r"(?<!\d)(?:\+?\s*91[\s\-.\u2010-\u2014]?|0091[\s\-]?|0)?([6-9](?:[\s\-.]*\d){9})(?!\d)"
)
_AWB_PREFIX_RE = re.compile(
    r"\b(?:DLV|PRQ)[A-Z0-9_\-]{3,}\b",
    re.IGNORECASE,
)
_LABELED_SHIPMENT_ID_RE = re.compile(
    r"\b((?:awb|tracking(?:\s*(?:id|no|number))?|shipment(?:\s*(?:id|no|number))?|order(?:\s*(?:id|no|number))?)\s*(?:#|:|is|no\.?|=)?\s*)([A-Z0-9][A-Z0-9_\-]{4,32})\b",
    re.IGNORECASE,
)
# Pincode: strictly 6 digits starting 1-9 (supports optional internal space like "560 038"),
# avoiding currency amounts immediately preceded by Rs / INR / ₹
_PINCODE_RE = re.compile(
    r"(?<!\d)(?<!₹)(?<!₹\s)([1-9]\d{2}\s?\d{3})(?!\d)"
)
_CURRENCY_BEFORE_RE = re.compile(r"(?:rs\.?|inr|₹|rupees?|rupaye|रुपये)\s*$", re.IGNORECASE)
_PRICE_UNIT_AFTER_RE = re.compile(r"^\s*(?:rs\.?|inr|₹|rupees?|/-)", re.IGNORECASE)

# Contextual name introduction recognizers (EN / Hinglish / HI)
_NAME_INTRO_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(my\s+name\s+is|this\s+is|i\s+am|call\s+me|recipient\s+is|receiver\s+is)\s+([A-Z][a-z]{1,24}(?:\s+[A-Z][a-z]{1,24}){0,2})\b"
    ),
    re.compile(
        r"\b(mera\s+naam|naam)\s+([A-Za-z]{2,24}(?:\s+[A-Za-z]{2,24})?)(?=\s+(?:hai\b|h\b|bol\b))",
        re.IGNORECASE,
    ),
    re.compile(
        r"(मेरा\s+नाम|नाम)\s+([\u0900-\u097F]{2,24}(?:\s+[\u0900-\u097F]{2,24})?)(?=\s*(?:है|हूँ|बोल|$|[,.!?]))"
    ),
    re.compile(
        r"\b(main|mein)\s+([A-Z][a-z]{2,24}(?:\s+[A-Z][a-z]{2,24})?)\s+(?=bol\s+rah[ai]|speaking)\b"
    ),
)

# Contextual address span indicators (EN / Hinglish / HI)
_ADDRESS_CUE_RE = re.compile(
    r"(?:"
    r"\b(?:flat|house|h\.?\s*no\.?|plot|door|apt|apartment|floor|flr|wing|tower|block|blk|sector|sec|phase|lane|road|rd|street|st|avenue|ave|cross|main|marg|nagar|colony|vihar|enclave|society|soc|residency|villa|chawl|bldg|building|near|opp\.?|opposite|behind|beside|landmark|address|addr|pata|makan|ghar|gali|mohalla|chowk|baju|samne)\b"
    r"|(?:मकान|फ्लैट|प्लॉट|पता|गली|रोड|मार्ग|नगर|कॉलोनी|विहार|एन्क्लेव|मंजिल|के\s*पास|के\s*सामने|के\s*पीछे|बगल\s*में)"
    r")",
    re.IGNORECASE,
)
_ADDRESS_LINE_SPAN_RE = re.compile(
    r"(?i)"
    r"(?:"
    r"\b(?:flat|house|h\.?\s*no\.?|plot|door|apt|apartment|room|shop|bldg|building|tower|block|sector|sec|phase|floor|villa|makan|gali)\b\.?\s*[:#\-]?\s*[A-Za-z0-9/\-]{1,24}"
    r"|(?:मकान|फ्लैट|प्लॉट|गली|पता)\s*(?:नंबर|नं\.?|संख्या|#|:|\-)?\s*[A-Za-z0-9\u0900-\u097F/\-]{1,24}"
    r"|\b\d{1,4}[A-Za-z]?[/\-]\d{0,4}[A-Za-z]?\b(?=\s*,?\s*[A-Za-z\u0900-\u097F])"
    r")"
    r"(?:\s*[,\-]?\s*(?!\s*(?:please|pls|plz|kal|aaj|tomorrow|today|morning|afternoon|evening|subah|shaam|dopahar|ko\b|mein\b|par\b|pe\b|delivery\b|deliver\b|reattempt\b|reschedule\b|bhej\b|karo\b|kardo\b|send\b|phone\b|mobile\b|call\b|stop\b|cancel\b|rto\b|prepaid\b|cod\b|pincode\b|pin\b|<PINCODE_|<PHONE_|<EMAIL_|<ADDRESS_))[A-Za-z0-9\u0900-\u097F./\-&']+){0,8}",
)
_ADDRESS_FIELD_LABEL_RE = re.compile(
    r"(?i)\b(?:new\s+address|address|addr|pata|mera\s+pata|naya\s+pata)\s*(?:is|hai|:|=|\-)\s*((?:(?!\s*,?\s*(?:pin(?:\s*code)?|postal(?:\s*code)?|<PINCODE_|\bphone\b|\bmobile\b|\bemail\b|<PHONE_|<EMAIL_))[^\n;!?]){6,180})"
)
_HINDI_ADDRESS_LABEL_RE = re.compile(
    r"(?:नया\s+पता|पता)\s*(?:है|:|=|\-)?\s*((?:(?!\s*,?\s*(?:पिन(?:\s*कोड)?|pin(?:\s*code)?|<PINCODE_|<PHONE_|<EMAIL_))[^\n;!?।]){6,180})"
)
_LANDMARK_RE = re.compile(
    r"(?i)\b((?:near|opp\.?|opposite|behind|beside|next\s+to|ke\s+paas|ke\s+samne|ke\s+peeche|baju\s+mein)\s+([A-Za-z0-9\u0900-\u097F][A-Za-z0-9\u0900-\u097F\s.\-]{1,60}))"
)
_PINCODE_LABEL_RE = re.compile(
    r"(?i)\b(?:pin(?:\s*code)?|postal(?:\s*code)?|पिन(?:\s*कोड)?)\s*(?:is|hai|:|=|\-)?\s*([1-9]\d{2}\s?\d{3})\b"
)

# Post-scrub residual safety checks (fail closed if anything leaks through!)
_RESIDUAL_PHONE_RE = re.compile(r"(?<!\d)(?:\+?91[\s\-]?)?[6-9](?:[\s\-.]*\d){9}(?!\d)")
_RESIDUAL_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
_RESIDUAL_PINCODE_RE = re.compile(r"(?<!\d)[1-9]\d{2}\s?\d{3}(?!\d)")
_RESIDUAL_LONG_DIGITS_RE = re.compile(r"(?<!\d)\d{10,19}(?!\d)")


def normalize_for_pii_detection(text: str) -> str:
    """Normalize Unicode digits and strip invisible evasion characters."""
    normalized = unicodedata.normalize("NFKC", text)
    normalized = _INVISIBLE_CHARS_RE.sub("", normalized)
    return normalized.translate(_DIGIT_TRANSLATION)


def _passes_luhn(digits: str) -> bool:
    if not digits.isdigit() or not (13 <= len(digits) <= 19):
        return False
    total = 0
    reverse = digits[::-1]
    for idx, ch in enumerate(reverse):
        n = int(ch)
        if idx % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def _looks_like_valid_indian_pincode(candidate: str) -> bool:
    digits = re.sub(r"\s+", "", candidate)
    return len(digits) == 6 and digits[0] in "123456789" and digits.isdigit()


def _looks_like_name_phrase(phrase: str) -> bool:
    words = [w.strip(".,!?:;\"'") for w in phrase.split() if w.strip(".,!?:;\"'")]
    if not words:
        return False
    # Reject if every word is a stopword
    non_stop = [w for w in words if w.lower() not in _NAME_STOPWORDS]
    if not non_stop:
        return False
    # Reject single common lowercase/short word
    if len(words) == 1 and len(words[0]) < 3:
        return False
    return True


@dataclass
class AddressCandidate:
    """Locally extracted address fields kept strictly outside LLM prompts & logs."""

    line1: str | None = None
    landmark: str | None = None
    pincode: str | None = None
    city: str | None = None

    def __repr__(self) -> str:
        return (
            "AddressCandidate("
            f"has_line1={bool(self.line1)}, "
            f"has_landmark={bool(self.landmark)}, "
            f"has_pincode={bool(self.pincode)}, "
            f"has_city={bool(self.city)})"
        )


@dataclass
class PiiScrubbingContext:
    """Protected in-memory scrubbing output; `__repr__` never exposes raw PII."""

    scrubbed_text: str
    placeholder_map: dict[str, str] = field(default_factory=dict, repr=False)
    extracted_pincodes: list[str] = field(default_factory=list, repr=False)
    extracted_address: AddressCandidate = field(
        default_factory=AddressCandidate, repr=False
    )
    redaction_counts: dict[str, int] = field(default_factory=dict)
    safe_for_llm: bool = True
    residual_reasons: list[str] = field(default_factory=list)

    def __repr__(self) -> str:
        return (
            "PiiScrubbingContext("
            f"safe_for_llm={self.safe_for_llm}, "
            f"redaction_counts={self.redaction_counts}, "
            f"residual_reasons={self.residual_reasons}, "
            f"scrubbed_len={len(self.scrubbed_text)}, "
            f"placeholder_count={len(self.placeholder_map)})"
        )


class _PlaceholderAllocator:
    def __init__(self) -> None:
        self._counts: dict[str, int] = {}
        self._value_to_token: dict[tuple[str, str], str] = {}
        self.placeholder_map: dict[str, str] = {}

    @property
    def counts(self) -> dict[str, int]:
        return dict(self._counts)

    def allocate(self, category: str, original: str) -> str:
        key = (category, original.strip().lower())
        existing = self._value_to_token.get(key)
        if existing is not None:
            return existing
        idx = self._counts.get(category, 0) + 1
        self._counts[category] = idx
        token = f"<{category}_{idx}>"
        self._value_to_token[key] = token
        self.placeholder_map[token] = original
        return token


def _extract_local_address_hints(
    normalized: str,
    known_city: str | None = None,
) -> AddressCandidate:
    """Capture address components locally so Bedrock never receives raw addresses/pincodes."""
    cand = AddressCandidate()

    pin_label_match = _PINCODE_LABEL_RE.search(normalized)
    if pin_label_match:
        digits = re.sub(r"\s+", "", pin_label_match.group(1))
        if _looks_like_valid_indian_pincode(digits):
            cand.pincode = digits
    else:
        for m in _PINCODE_RE.finditer(normalized):
            prefix = normalized[max(0, m.start() - 12) : m.start()]
            suffix = normalized[m.end() : m.end() + 10]
            if _CURRENCY_BEFORE_RE.search(prefix) or _PRICE_UNIT_AFTER_RE.search(suffix):
                continue
            digits = re.sub(r"\s+", "", m.group(1))
            if _looks_like_valid_indian_pincode(digits):
                cand.pincode = digits
                break

    lm_match = _LANDMARK_RE.search(normalized)
    if lm_match:
        lm_raw = lm_match.group(1).strip(" ,.;:!?")
        lm_raw = _PINCODE_RE.sub("", lm_raw).strip(" ,.;:!?")
        if len(lm_raw) >= 3:
            cand.landmark = lm_raw[:120]

    labeled_match = _ADDRESS_FIELD_LABEL_RE.search(normalized) or _HINDI_ADDRESS_LABEL_RE.search(
        normalized
    )
    if labeled_match:
        raw_line = labeled_match.group(1).strip(" ,.;:!?।")
        raw_line = _PINCODE_LABEL_RE.sub("", raw_line)
        raw_line = _PINCODE_RE.sub("", raw_line)
        if lm_match:
            raw_line = raw_line.replace(lm_match.group(1), "")
        raw_line = raw_line.strip(" ,.;:!?।")
        if len(raw_line) >= 5:
            cand.line1 = raw_line[:180]
    else:
        span_match = _ADDRESS_LINE_SPAN_RE.search(normalized)
        if span_match:
            raw_line = span_match.group(0).strip(" ,.;:!?।")
            raw_line = _PINCODE_RE.sub("", raw_line).strip(" ,.;:!?।")
            if len(raw_line) >= 5 and _ADDRESS_CUE_RE.search(raw_line):
                cand.line1 = raw_line[:180]

    if known_city and known_city.strip().lower() in normalized.lower():
        cand.city = known_city.strip()

    return cand


def _check_residuals(
    scrubbed: str,
    *,
    known_awb: str | None,
    known_phone: str | None,
    known_address_line1: str | None,
    known_customer_name: str | None,
) -> list[str]:
    """Fail-closed residual PII detector ensuring zero raw identifiers reach Bedrock."""
    reasons: list[str] = []
    # Mask our own typed placeholder tokens before inspecting digits/text
    without_tokens = re.sub(
        r"<(?:PHONE|EMAIL|PINCODE|AWB|ADDRESS|NAME|UPI|ID|URL|CARD)_\d+>",
        " ",
        scrubbed,
    )
    if _RESIDUAL_PHONE_RE.search(without_tokens):
        reasons.append("RESIDUAL_PHONE")
    if _RESIDUAL_EMAIL_RE.search(without_tokens) or "@" in without_tokens:
        # Conservative: any surviving '@' could be obfuscated email/UPI
        reasons.append("RESIDUAL_EMAIL_OR_UPI")
    if _RESIDUAL_PINCODE_RE.search(without_tokens):
        # Ignore amounts prefixed by currency marker
        for m in _RESIDUAL_PINCODE_RE.finditer(without_tokens):
            prefix = without_tokens[max(0, m.start() - 12) : m.start()]
            suffix = without_tokens[m.end() : m.end() + 10]
            if not _CURRENCY_BEFORE_RE.search(prefix) and not _PRICE_UNIT_AFTER_RE.search(suffix):
                reasons.append("RESIDUAL_PINCODE")
                break
    if _RESIDUAL_LONG_DIGITS_RE.search(without_tokens):
        reasons.append("RESIDUAL_LONG_NUMERIC_ID")
    if known_awb and len(known_awb.strip()) >= 4:
        if known_awb.strip().lower() in without_tokens.lower():
            reasons.append("RESIDUAL_KNOWN_AWB")
    if known_phone:
        phone_digits = re.sub(r"\D", "", known_phone)
        if len(phone_digits) >= 10:
            compact_digits = re.sub(r"\D", "", without_tokens)
            if phone_digits[-10:] in compact_digits:
                reasons.append("RESIDUAL_KNOWN_PHONE")
    if known_address_line1 and len(known_address_line1.strip()) >= 6:
        if known_address_line1.strip().lower() in without_tokens.lower():
            reasons.append("RESIDUAL_KNOWN_ADDRESS")
    if known_customer_name and len(known_customer_name.strip()) >= 4:
        if known_customer_name.strip().lower() in without_tokens.lower():
            reasons.append("RESIDUAL_KNOWN_NAME")
    return reasons


def scrub_customer_text(
    raw_text: str,
    *,
    known_customer_name: str | None = None,
    known_phone: str | None = None,
    known_awb: str | None = None,
    known_shipment_refs: tuple[str, ...] = (),
    known_address_line1: str | None = None,
    known_landmark: str | None = None,
    known_city: str | None = None,
) -> PiiScrubbingContext:
    """Scrub PII from untrusted EN/HI/Hinglish/TA customer text before LLM invocation.

    Never mutates or logs raw text; fails closed (`safe_for_llm=False`) when
    residual identifier risk remains after deterministic + contextual passes.
    """
    if not isinstance(raw_text, str):
        return PiiScrubbingContext(
            scrubbed_text="",
            safe_for_llm=False,
            residual_reasons=["INVALID_INPUT_TYPE"],
        )

    normalized = normalize_for_pii_detection(raw_text)
    allocator = _PlaceholderAllocator()
    extracted_pincodes: list[str] = []
    address_candidate = _extract_local_address_hints(normalized, known_city=known_city)
    working = normalized

    # 1. URLs (could carry signed payment links or tracking tokens)
    working = _URL_RE.sub(lambda m: allocator.allocate("URL", m.group(0)), working)

    # 2. Email addresses and UPI VPAs
    working = _EMAIL_RE.sub(lambda m: allocator.allocate("EMAIL", m.group(0)), working)
    working = _UPI_VPA_RE.sub(lambda m: allocator.allocate("UPI", m.group(0)), working)

    # 3. Payment cards (Luhn-checked) & government IDs (Aadhaar-like, PAN)
    def _replace_card(match: re.Match[str]) -> str:
        raw = match.group(0)
        digits = re.sub(r"\D", "", raw)
        if _passes_luhn(digits):
            return allocator.allocate("CARD", raw)
        return raw

    working = _CARD_RE.sub(_replace_card, working)
    working = _AADHAAR_RE.sub(lambda m: allocator.allocate("ID", m.group(0)), working)
    working = _PAN_RE.sub(lambda m: allocator.allocate("ID", m.group(0)), working)

    # 4. Known exact shipment / customer metadata values (never regex-guessed!)
    known_refs: list[str] = []
    if known_awb and known_awb.strip():
        known_refs.append(known_awb.strip())
    known_refs.extend(r.strip() for r in known_shipment_refs if r and r.strip())
    for ref in sorted(set(known_refs), key=len, reverse=True):
        if len(ref) >= 4:
            pat = re.compile(re.escape(ref), re.IGNORECASE)
            working = pat.sub(lambda m: allocator.allocate("AWB", m.group(0)), working)

    if known_phone:
        digits = re.sub(r"\D", "", known_phone)
        if len(digits) >= 10:
            tail10 = digits[-10:]
            spaced = r"(?:\+?91[\s\-]?)?" + r"[\s\-.]*".join(tail10)
            working = re.sub(
                spaced,
                lambda m: allocator.allocate("PHONE", m.group(0)),
                working,
            )

    if known_address_line1 and len(known_address_line1.strip()) >= 5:
        working = re.sub(
            re.escape(known_address_line1.strip()),
            lambda m: allocator.allocate("ADDRESS", m.group(0)),
            working,
            flags=re.IGNORECASE,
        )
    if known_landmark and len(known_landmark.strip()) >= 4:
        working = re.sub(
            re.escape(known_landmark.strip()),
            lambda m: allocator.allocate("ADDRESS", m.group(0)),
            working,
            flags=re.IGNORECASE,
        )

    # 5. Structured AWBs & labeled order/tracking IDs
    working = _AWB_PREFIX_RE.sub(lambda m: allocator.allocate("AWB", m.group(0)), working)
    working = _LABELED_SHIPMENT_ID_RE.sub(
        lambda m: f"{m.group(1)}{allocator.allocate('AWB', m.group(2))}",
        working,
    )

    # 6. Indian phone numbers (structured with country code / separators)
    working = _PHONE_RE.sub(lambda m: allocator.allocate("PHONE", m.group(0)), working)

    # 7. Labeled and unlabeled Indian 6-digit pincodes (zero pincodes forwarded to Bedrock!)
    def _replace_labeled_pin(match: re.Match[str]) -> str:
        digits = re.sub(r"\s+", "", match.group(1))
        if _looks_like_valid_indian_pincode(digits):
            if digits not in extracted_pincodes:
                extracted_pincodes.append(digits)
            tok = allocator.allocate("PINCODE", match.group(1))
            return match.group(0).replace(match.group(1), tok)
        return match.group(0)

    working = _PINCODE_LABEL_RE.sub(_replace_labeled_pin, working)

    def _replace_pin(match: re.Match[str]) -> str:
        start, end = match.start(), match.end()
        prefix = working[max(0, start - 12) : start]
        suffix = working[end : end + 10]
        if _CURRENCY_BEFORE_RE.search(prefix) or _PRICE_UNIT_AFTER_RE.search(suffix):
            return match.group(0)
        digits = re.sub(r"\s+", "", match.group(1))
        if _looks_like_valid_indian_pincode(digits):
            if digits not in extracted_pincodes:
                extracted_pincodes.append(digits)
            return allocator.allocate("PINCODE", match.group(1))
        return match.group(0)

    working = _PINCODE_RE.sub(_replace_pin, working)

    # 8. Contextual address spans (labeled EN/HI/Hinglish + structured flat/house/landmark)
    def _replace_labeled_address(match: re.Match[str]) -> str:
        full = match.group(0)
        addr_val = match.group(1).strip()
        if not addr_val:
            return full
        tok = allocator.allocate("ADDRESS", addr_val)
        return full.replace(addr_val, tok, 1)

    working = _ADDRESS_FIELD_LABEL_RE.sub(_replace_labeled_address, working)
    working = _HINDI_ADDRESS_LABEL_RE.sub(_replace_labeled_address, working)
    working = _ADDRESS_LINE_SPAN_RE.sub(
        lambda m: (
            allocator.allocate("ADDRESS", m.group(0).strip(" ,"))
            if _ADDRESS_CUE_RE.search(m.group(0)) and len(m.group(0).strip()) >= 5
            else m.group(0)
        ),
        working,
    )
    working = _LANDMARK_RE.sub(
        lambda m: allocator.allocate("ADDRESS", m.group(1)),
        working,
    )

    # 9. Known customer name (full + distinct tokens >= 3 chars not in stopwords)
    if known_customer_name and known_customer_name.strip():
        clean_full = known_customer_name.strip()
        # Strip masked asterisk forms like "R*** S***" so asterisks aren't treated as names
        if "*" not in clean_full and len(clean_full) >= 3:
            working = re.sub(
                r"\b" + re.escape(clean_full) + r"\b",
                lambda m: allocator.allocate("NAME", m.group(0)),
                working,
                flags=re.IGNORECASE,
            )
            for part in clean_full.split():
                p = part.strip(".,")
                if len(p) >= 3 and p.lower() not in _NAME_STOPWORDS:
                    working = re.sub(
                        r"\b" + re.escape(p) + r"\b",
                        lambda m: allocator.allocate("NAME", m.group(0)),
                        working,
                        flags=re.IGNORECASE,
                    )

    # 10. Scoped contextual name introducers (EN / Hinglish / HI)
    for pat in _NAME_INTRO_PATTERNS:
        def _replace_intro(match: re.Match[str]) -> str:
            prefix = match.group(1)
            candidate_name = match.group(2)
            if not _looks_like_name_phrase(candidate_name):
                return match.group(0)
            tok = allocator.allocate("NAME", candidate_name)
            return f"{prefix} {tok}"

        working = pat.sub(_replace_intro, working)

    # 11. Fail-closed residual check
    residuals = _check_residuals(
        working,
        known_awb=known_awb,
        known_phone=known_phone,
        known_address_line1=known_address_line1,
        known_customer_name=known_customer_name if (known_customer_name and "*" not in known_customer_name) else None,
    )

    if not address_candidate.pincode and extracted_pincodes:
        address_candidate.pincode = extracted_pincodes[0]

    return PiiScrubbingContext(
        scrubbed_text=working,
        placeholder_map=allocator.placeholder_map,
        extracted_pincodes=extracted_pincodes,
        extracted_address=address_candidate,
        redaction_counts=allocator.counts,
        safe_for_llm=len(residuals) == 0,
        residual_reasons=residuals,
    )
