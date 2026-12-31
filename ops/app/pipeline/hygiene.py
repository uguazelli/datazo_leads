from __future__ import annotations

import re
from urllib.parse import urlparse

FREEMAIL_DOMAINS = frozenset({
    "gmail.com",
    "googlemail.com",
    "yahoo.com",
    "yahoo.com.br",
    "hotmail.com",
    "outlook.com",
    "live.com",
    "msn.com",
    "icloud.com",
    "me.com",
    "aol.com",
    "protonmail.com",
    "proton.me",
    "mail.com",
    "yandex.com",
    "zoho.com",
    "uol.com.br",
    "bol.com.br",
    "terra.com.br",
    "ig.com.br",
    "globo.com",
})

# Keep legal suffixes ordered from longest/most specific to shortest.
_LEGAL_SUFFIXES = [
    r"p\.?\s?l\.?\s?l\.?\s?c\.?",
    r"l\.?\s?l\.?\s?c\.?",
    r"l\.?\s?l\.?\s?p\.?",
    r"p\.?\s?b\.?\s?c\.?",
    r"pty\.?\s+ltd\.?",
    r"s\.?\s?r\.?\s?l\.?",
    r"s\.?\s?a\.?\s?s\.?",
    r"s\.?\s?a\.?\s?r\.?\s?l\.?",
    r"eireli",
    r"corporation",
    r"incorporated",
    r"limited",
    r"company",
    r"gmbh",
    r"ltda\.?",
    r"s\.?\s?a\.?",
    r"s/a",
    r"b\.?\s?v\.?",
    r"s\.?\s?l\.?",
    r"inc\.?",
    r"corp\.?",
    r"ltd\.?",
    r"plc\.?",
    r"co\.?",
    r"lp\.?",
    r"me",
    r"epp",
]

# Require delimiter (comma, dash, whitespace, dot) before legal suffix at end of string
_LEGAL_SUFFIX_RE = re.compile(
    r"(?:[\s,\-–—|/]+(?:" + "|".join(_LEGAL_SUFFIXES) + r"))+\s*\.?\s*$",
    flags=re.IGNORECASE,
)

# Remove emojis and pictographs while preserving accented Latin letters & standard punctuation
_EMOJI_RE = re.compile(
    "["
    "\U0001F300-\U0001FAFF"
    "\U00002700-\U000027BF"
    "\U00002600-\U000026FF"
    "\U0000FE00-\U0000FE0F"
    "\U0001F1E6-\U0001F1FF"
    "\u200D"
    "\u200B"
    "\u2022"
    "\u25AA-\u25FF"
    "\u2605\u2606"
    "\u2122\u00AE\u00A9"
    "]+",
    flags=re.UNICODE,
)

_PRONOUNS_RE = re.compile(
    r"\s*[\(\[\|]\s*(?:he|she|they|ele|ela|elx)\s*/\s*(?:him|her|them|his|hers|theirs|dele|dela)\s*[\)\]\|\s]*",
    flags=re.IGNORECASE,
)

_CREDENTIALS_LIST = (
    r"ph\.?\s?d\.?|m\.?\s?b\.?\s?a\.?|c\.?\s?p\.?\s?a\.?|p\.?\s?m\.?\s?p\.?|"
    r"esq\.?|c\.?\s?f\.?\s?a\.?|c\.?\s?s\.?\s?m\.?|l\.?\s?i\.?\s?o\.?\s?n\.?|"
    r"m\.?\s?d\.?|r\.?\s?n\.?|p\.?\s?e\.?|m\.?\s?sc\.?|b\.?\s?sc\.?|c\.?\s?i\.?\s?s\.?\s?s\.?\s?p\.?|"
    r"aws\s+certified|pmp-certified|scrum\s+master"
)

_TRAILING_CREDS_RE = re.compile(
    r"(?:[\s,|\-–—/]+(?:" + _CREDENTIALS_LIST + r"))+\s*$",
    flags=re.IGNORECASE,
)

_LEADING_HONORIFICS_RE = re.compile(
    r"^(?:dr\.?|dra\.?|mr\.?|mrs\.?|ms\.?|prof\.?)\s+",
    flags=re.IGNORECASE,
)

_TITLE_ACRONYMS: dict[str, str] = {
    "ceo": "CEO",
    "cto": "CTO",
    "cfo": "CFO",
    "coo": "COO",
    "cmo": "CMO",
    "cro": "CRO",
    "cpo": "CPO",
    "ciso": "CISO",
    "cio": "CIO",
    "vp": "VP",
    "svp": "SVP",
    "evp": "EVP",
    "avp": "AVP",
    "sdr": "SDR",
    "bdr": "BDR",
    "ae": "AE",
    "it": "IT",
    "ti": "TI",
    "ai": "AI",
    "ia": "IA",
    "ml": "ML",
    "hr": "HR",
    "rh": "RH",
    "pr": "PR",
    "qa": "QA",
    "ux": "UX",
    "ui": "UI",
    "seo": "SEO",
    "sem": "SEM",
    "ppc": "PPC",
    "gtm": "GTM",
    "crm": "CRM",
    "erp": "ERP",
    "revops": "RevOps",
    "devops": "DevOps",
    "mlops": "MLOps",
    "saas": "SaaS",
    "paas": "PaaS",
    "iaas": "IaaS",
    "b2b": "B2B",
    "b2c": "B2C",
    "m&a": "M&A",
    "r&d": "R&D",
    "p&l": "P&L",
    "hvac": "HVAC",
    "us": "US",
    "usa": "USA",
    "uk": "UK",
    "eu": "EU",
    "latam": "LATAM",
    "emea": "EMEA",
    "apac": "APAC",
    "br": "BR",
    "api": "API",
    "bi": "BI",
    "fp&a": "FP&A",
    "aws": "AWS",
    "gcp": "GCP",
    "sap": "SAP",
    "sql": "SQL",
    "roi": "ROI",
    "arr": "ARR",
    "ii": "II",
    "iii": "III",
}

_LOWER_PARTICLES = frozenset({
    "de", "da", "do", "dos", "das", "van", "von", "di", "del", "la", "le", "of", "and", "in", "for", "at", "to", "on", "e", "em",
})


def strip_emojis(text: str) -> str:
    if not text:
        return ""
    cleaned = _EMOJI_RE.sub(" ", text)
    return re.sub(r"\s+", " ", cleaned).strip()


def _is_mostly_wrong_case(text: str) -> bool:
    letters = [c for c in text if c.isalpha()]
    if len(letters) < 2:
        return False
    upper_ratio = sum(1 for c in letters if c.isupper()) / len(letters)
    lower_ratio = sum(1 for c in letters if c.islower()) / len(letters)
    return upper_ratio >= 0.85 or lower_ratio == 1.0


def _capitalize_name_word(word: str, is_first: bool) -> str:
    if not word:
        return ""
    low = word.lower()
    if not is_first and low in _LOWER_PARTICLES:
        return low
    # Handle hyphenated parts
    if "-" in word:
        return "-".join(_capitalize_name_word(p, idx == 0) for idx, p in enumerate(word.split("-")))
    # Handle Irish/Scottish apostrophe names (O'Brien, D'Angelo)
    if "'" in word and len(word) > 2:
        parts = word.split("'", 1)
        if len(parts[0]) == 1:
            return f"{parts[0].upper()}'{parts[1].capitalize()}"
        return f"{parts[0].capitalize()}'{parts[1].capitalize()}"
    # Handle McDonald / McArthur
    if low.startswith("mc") and len(low) > 3:
        return "Mc" + low[2:].capitalize()
    return low.capitalize()


def _smart_title_case_business(text: str, preserve_mixed: bool = True) -> str:
    if not text:
        return ""
    if preserve_mixed and not _is_mostly_wrong_case(text):
        # Still normalize known standalone acronyms when all lowercase or clearly uppercase words
        return re.sub(r"\s+", " ", text).strip()

    words = text.split()
    out: list[str] = []
    for idx, token in enumerate(words):
        # Keep surrounding punctuation (parens, slashes)
        m = re.match(r"^([^A-Za-zÀ-ÿ0-9]*)(.*?)([^A-Za-zÀ-ÿ0-9]*)$", token)
        if not m:
            out.append(token)
            continue
        prefix, core, suffix = m.groups()
        low = core.lower()
        if low in _TITLE_ACRONYMS:
            new_core = _TITLE_ACRONYMS[low]
        elif idx > 0 and low in _LOWER_PARTICLES:
            new_core = low
        elif "/" in core:
            new_core = "/".join(
                _TITLE_ACRONYMS.get(p.lower(), p.capitalize()) for p in core.split("/")
            )
        elif "-" in core:
            new_core = "-".join(
                _TITLE_ACRONYMS.get(p.lower(), p.capitalize()) for p in core.split("-")
            )
        else:
            new_core = core.capitalize()
        out.append(f"{prefix}{new_core}{suffix}")
    return " ".join(out)


def clean_company_name(name: str) -> str:
    text = strip_emojis(name or "")
    text = re.sub(r"\s+", " ", text).strip(" ,.-|/")
    if not text:
        return ""
    # Strip trailing legal suffixes (may appear stacked like ", Inc., LLC")
    for _ in range(2):
        new_text = _LEGAL_SUFFIX_RE.sub("", text).strip(" ,.-|/")
        if not new_text or new_text == text:
            break
        text = new_text
    # Remove quotes wrapping the entire name
    text = text.strip("\"'")
    return _smart_title_case_business(text, preserve_mixed=True)


def clean_person_name(first: str, last: str, full_fallback: str = "") -> tuple[str, str, str]:
    raw_first = strip_emojis(first or "")
    raw_last = strip_emojis(last or "")
    if not raw_first and not raw_last and full_fallback:
        raw_full = strip_emojis(full_fallback)
        parts = raw_full.split()
        raw_first = parts[0] if parts else ""
        raw_last = " ".join(parts[1:]) if len(parts) > 1 else ""

    def _scrub_part(val: str, is_first_part: bool) -> str:
        val = _PRONOUNS_RE.sub(" ", val)
        if is_first_part:
            val = _LEADING_HONORIFICS_RE.sub("", val)
        # Drop anything after '|' if it looks like a tagline/title
        if "|" in val:
            val = val.split("|", 1)[0]
        # Strip trailing credentials (MBA, PhD, CPA, etc.)
        for _ in range(3):
            nv = _TRAILING_CREDS_RE.sub("", val).strip(" ,.-|/")
            if nv == val:
                break
            val = nv
        val = re.sub(r"\s+", " ", val).strip(" ,.-|/")
        return val

    cf = _scrub_part(raw_first, is_first_part=True)
    cl = _scrub_part(raw_last, is_first_part=False)

    # Sometimes Apollo puts "John Doe, MBA" in last or first name
    combined = f"{cf} {cl}".strip()
    if _is_mostly_wrong_case(cf) or len(cf) <= 1 or cf.islower() or cf.isupper():
        cf = " ".join(_capitalize_name_word(w, i == 0) for i, w in enumerate(cf.split()))
    if cl and (_is_mostly_wrong_case(cl) or cl.islower() or cl.isupper()):
        cl = " ".join(
            _capitalize_name_word(w, is_first=(not cf and i == 0))
            for i, w in enumerate(cl.split())
        )

    full = re.sub(r"\s+", " ", f"{cf} {cl}".strip())
    if not full and combined:
        full = combined
    return cf, cl, full


def clean_title(title: str) -> str:
    text = strip_emojis(title or "")
    text = re.sub(r"\s+", " ", text).strip(" ,.-|/")
    if not text:
        return ""
    return _smart_title_case_business(text, preserve_mixed=True)


def normalize_domain(website: str = "", email: str = "") -> str:
    def _extract_host(raw: str) -> str:
        val = (raw or "").strip().lower()
        if not val:
            return ""
        if not re.match(r"^[a-z][a-z0-9+\-.]*://", val):
            val = "https://" + val
        try:
            parsed = urlparse(val)
            host = (parsed.hostname or "").strip().lower()
        except ValueError:
            return ""
        host = host.strip(".")
        if host.startswith("www."):
            host = host[4:]
        # Basic sanity check: must contain dot and no spaces
        if "." not in host or " " in host or len(host) < 4:
            return ""
        return host

    domain = _extract_host(website)
    if domain:
        return domain

    email_clean = (email or "").strip().lower()
    if "@" in email_clean:
        email_domain = email_clean.rsplit("@", 1)[1].strip(".")
        if email_domain and "." in email_domain and email_domain not in FREEMAIL_DOMAINS:
            if email_domain.startswith("www."):
                email_domain = email_domain[4:]
            return email_domain
    return ""


def normalize_email(email: str) -> str:
    val = (email or "").strip().lower()
    if not val or "@" not in val or " " in val:
        return ""
    local, domain = val.rsplit("@", 1)
    if not local or "." not in domain:
        return ""
    return f"{local}@{domain.strip('.')}"


def normalize_linkedin(url: str) -> str:
    raw = (url or "").strip()
    if not raw:
        return ""
    low = raw.lower()
    if "linkedin.com/" not in low:
        return ""
    m = re.search(r"linkedin\.com/(in/[a-z0-9\-_%]+)", low)
    if m:
        slug = m.group(1).rstrip("/")
        return f"https://linkedin.com/{slug}"
    if not low.startswith("http"):
        return f"https://{raw.lstrip('/')}"
    return raw.rstrip("/")
