"""Text normalization shared by ingestion, deduplication and matching."""
from __future__ import annotations

import re
import unicodedata

_TITLE_NOISE = re.compile(r"\((?:remote|hybrid|on-?site|contract|full[- ]time|[A-Z]{2,3})\)|[-–|,]\s*(remote|hybrid)\b.*$", re.I)
_ABBREV = {
    r"\bsr\.?\b": "senior", r"\bjr\.?\b": "junior", r"\bswe\b": "software engineer",
    r"\beng\b": "engineer", r"\bmgr\b": "manager", r"\bml\b": "machine learning", r"\bai\b": "ai",
}


def normalize_title(title: str) -> str:
    t = unicodedata.normalize("NFKC", title or "").lower()
    t = _TITLE_NOISE.sub("", t)
    for pattern, repl in _ABBREV.items():
        t = re.sub(pattern, repl, t)
    t = re.sub(r"[^a-z0-9+#/ ]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def normalize_company(name: str) -> str:
    n = unicodedata.normalize("NFKC", name or "").lower()
    n = re.sub(r"\b(inc|llc|ltd|gmbh|corp|corporation|co|plc|s\.?a|b\.?v)\b\.?", "", n)
    return re.sub(r"[^a-z0-9]+", " ", n).strip()


def normalize_ws(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


_CURRENCY = {"$": "USD", "us$": "USD", "usd": "USD", "€": "EUR", "eur": "EUR", "£": "GBP", "gbp": "GBP",
             "cad": "CAD", "ca$": "CAD", "aud": "AUD", "a$": "AUD", "chf": "CHF", "inr": "INR", "₹": "INR",
             "sgd": "SGD", "jpy": "JPY", "¥": "JPY", "pln": "PLN", "sek": "SEK", "brl": "BRL", "r$": "BRL"}
_SALARY = re.compile(
    r"(?P<cur1>us\$|ca\$|a\$|r\$|\$|€|£|₹|¥|usd|eur|gbp|cad|aud|chf|inr|sgd|jpy|pln|sek|brl)?\s?"
    r"(?P<min>\d{1,3}(?:[,.\s]\d{3})+|\d+(?:\.\d+)?)\s?(?P<k1>k)?\s?"
    r"(?:-|–|—|to)\s?"
    r"(?P<cur2>us\$|ca\$|a\$|r\$|\$|€|£|₹|¥)?\s?(?P<max>\d{1,3}(?:[,.\s]\d{3})+|\d+(?:\.\d+)?)\s?(?P<k2>k)?"
    r"\s?(?P<cur3>usd|eur|gbp|cad|aud|chf|inr|sgd|jpy|pln|sek|brl)?"
    r"(?:\s*(?:per|/|a)\s*(?P<interval>year|yr|annum|hour|hr|month|mo))?",
    re.I,
)


def _num(s: str, k: bool) -> float:
    s = re.sub(r"[,\s]", "", s)
    if re.fullmatch(r"\d{1,3}(\.\d{3})+", s):  # European thousands separator
        s = s.replace(".", "")
    v = float(s)
    return v * 1000 if k else v


def parse_salary(text: str) -> dict[str, object] | None:
    """Find the first plausible salary range in text. Requires a currency to avoid matching years or counts."""
    for m in _SALARY.finditer(text or ""):
        cur = (m.group("cur1") or m.group("cur2") or m.group("cur3") or "").lower()
        if not cur:
            continue
        k1, k2 = bool(m.group("k1")), bool(m.group("k2"))
        lo, hi = _num(m.group("min"), k1 or (k2 and not k1 and len(m.group("min")) <= 3)), _num(m.group("max"), k2)
        if lo > hi or hi <= 0:
            continue
        interval = (m.group("interval") or "").lower()
        interval = {"yr": "year", "annum": "year", "hr": "hour", "mo": "month"}.get(interval, interval)
        if not interval:
            interval = "hour" if hi < 500 else "year"
        if interval == "year" and hi < 10_000:
            continue
        return {"min": lo, "max": hi, "currency": _CURRENCY.get(cur, cur.upper()), "interval": interval,
                "text": m.group(0).strip()}
    return None


def annualize(amount: float | None, interval: str | None) -> float | None:
    if amount is None:
        return None
    return {"hour": amount * 2080, "month": amount * 12, "week": amount * 52}.get(interval or "year", amount)
