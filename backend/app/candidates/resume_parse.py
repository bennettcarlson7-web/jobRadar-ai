"""Resume import: text extraction (PDF, DOCX, TXT, JSON) and rule-based structuring into a *draft*.

The draft is applied to the profile when the candidate uploads the CV to fill it (see `autofill.py`) or
reviews it item by item. Work authorization, citizenship and qualifications are never inferred from a resume.
"""
from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from datetime import date
from io import BytesIO
from typing import Any

from app.matching.taxonomy import find_skills, normalize_skill

MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
_MON = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?"
_DATE = rf"(?:{_MON}\s+\d{{4}}|\d{{1,2}}/\d{{4}}|\d{{4}}-\d{{2}}|\d{{4}})"
_RANGE = re.compile(rf"(?P<start>{_DATE})\s*(?:-|–|—|to|until)\s*(?P<end>{_DATE}|present|current|now|today)", re.I)
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_PHONE = re.compile(r"\+?\(?\d[\d\s().-]{8,}\d")
_LINK = re.compile(r"(?:https?://)?(?:www\.)?(linkedin\.com/in/[\w-]+|github\.com/[\w-]+|gitlab\.com/[\w-]+)", re.I)
_HEADINGS = {
    "summary": r"summary|profile|about me|professional summary|objective",
    "experience": r"experience|work experience|professional experience|employment|work history|career history",
    "skills": r"skills|technical skills|technologies|tech stack|core competencies|tools",
    "education": r"education|academic background|qualifications",
    "projects": r"projects|selected projects|side projects|open source",
    "certifications": r"certifications?|licenses|certificates",
}
_HEAD_RE = {k: re.compile(rf"^\s*(?:{v})\s*:?\s*$", re.I) for k, v in _HEADINGS.items()}


class ResumeParseError(ValueError):
    pass


@dataclass
class DraftExperience:
    company: str
    title: str
    start_date: str | None
    end_date: str | None
    is_current: bool
    bullets: list[str] = field(default_factory=list)
    technologies: list[str] = field(default_factory=list)
    location: str | None = None


@dataclass
class DraftProfile:
    full_name: str | None = None
    contact: dict[str, Any] = field(default_factory=dict)
    headline: str | None = None
    summary: str | None = None
    skills: list[dict[str, str]] = field(default_factory=list)  # {skill, evidence}
    experiences: list[DraftExperience] = field(default_factory=list)
    education: list[str] = field(default_factory=list)
    certifications: list[str] = field(default_factory=list)
    years_experience: float | None = None
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def extract_text(kind: str, data: bytes) -> str:
    if kind == "pdf":
        from pypdf import PdfReader
        from pypdf.errors import PdfReadError

        try:
            reader = PdfReader(BytesIO(data))
            if reader.is_encrypted:
                raise ResumeParseError("Encrypted PDFs are not supported")
            text = "\n".join((page.extract_text() or "") for page in reader.pages[:20])
        except PdfReadError as exc:
            raise ResumeParseError("The PDF could not be read") from exc
        if len(text.strip()) < 50:
            raise ResumeParseError("No text found in the PDF (scanned images are not supported)")
        return text
    if kind == "docx":
        from docx import Document

        doc = Document(BytesIO(data))
        lines = [p.text for p in doc.paragraphs]
        for table in doc.tables:
            for row in table.rows:
                lines.append(" | ".join(cell.text for cell in row.cells))
        return "\n".join(lines)
    return data.decode("utf-8")


def _parse_date(s: str) -> tuple[str | None, bool]:
    s = s.strip().lower()
    if s in ("present", "current", "now", "today"):
        return None, True
    m = re.match(rf"({_MON})\s+(\d{{4}})", s)
    if m:
        return f"{m.group(2)}-{MONTHS[m.group(1)[:3]]:02d}", False
    m = re.match(r"(\d{1,2})/(\d{4})", s)
    if m:
        return f"{m.group(2)}-{int(m.group(1)):02d}", False
    m = re.match(r"(\d{4})-(\d{2})", s)
    if m:
        return f"{m.group(1)}-{m.group(2)}", False
    m = re.match(r"(\d{4})", s)
    return (f"{m.group(1)}-01", False) if m else (None, False)


def _split_title_company(header: str) -> tuple[str, str]:
    header = re.sub(r"\s{2,}", " | ", header.strip(" |,-–—"))
    for sep in (" at ", " @ ", " | ", " — ", " – ", " - ", ", "):
        if sep in header:
            a, b = header.split(sep, 1)
            a, b = a.strip(" |,"), b.strip(" |,")
            if re.search(r"engineer|developer|lead|manager|architect|scientist|analyst|intern|consultant|cto|head|director|sre|devops", a, re.I):
                return a, b.split(" | ")[0]
            return b.split(" | ")[0], a
    return header, ""


def _sections(text: str) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {"header": []}
    current = "header"
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        hit = next((k for k, rx in _HEAD_RE.items() if len(line) < 40 and rx.match(line)), None)
        if hit:
            current = hit
            out.setdefault(current, [])
            continue
        out.setdefault(current, []).append(line)
    return out


# A bullet starts with any symbol: "-", "•", "▪", or the odd glyphs PDF fonts produce (e.g. "", "").
_BULLET = re.compile(r"^[^\w\s(\[\"'$£€+]+\s*")


def _dated_line_is_complete(line: str) -> bool:
    """True when a dated line already names both the title and the company ("Engineer, Acme  2019 - 2021")."""
    m = _RANGE.search(line)
    rest = (line[:m.start()] + " " + line[m.end():]).strip(" |,()-–—") if m else ""
    title, company = _split_title_company(rest)
    return bool(title and company)


def _is_header_line(lines: list[str], i: int) -> bool:
    """Is this line (part of) a role heading? Headings come right before the role's dates: "Engineer | Acme" then
    "2019 - 2021", or "Engineer", "Acme", "2019 - 2021". A dated line that is already complete takes no heading,
    so an unmarked bullet just above the next role is not mistaken for its title."""
    if len(lines[i]) >= 80 or i + 1 >= len(lines) or _BULLET.match(lines[i + 1]):
        return False
    nxt = lines[i + 1]
    if _RANGE.search(nxt):
        return not _dated_line_is_complete(nxt)
    if len(lines[i]) < 60 and len(nxt) < 60 and i + 2 < len(lines):
        third = lines[i + 2]
        return bool(_RANGE.search(third)) and not _BULLET.match(third) and not _dated_line_is_complete(third)
    return False


_CONTEXT_LINE = re.compile(r"^(company overview|about (the )?company|team overview|company description)\s*:", re.I)


def _experiences(lines: list[str]) -> list[DraftExperience]:
    entries: list[DraftExperience] = []
    current: DraftExperience | None = None
    pending: list[str] = []
    marked = False  # the current role's bullets use markers ("•", "-")
    in_context = False  # inside an "about the employer" paragraph
    for i, line in enumerate(lines):
        m = _RANGE.search(line)
        is_bullet = bool(_BULLET.match(line))
        if m and not is_bullet:
            pending_header = " | ".join(pending) or None
            header = (line[:m.start()] + " " + line[m.end():]).strip(" |,()-–—")
            if not header and pending_header:
                header = pending_header
            elif pending_header and len(header) < 4:
                header = pending_header
            elif pending_header and header and not entries_have(pending_header, entries):
                header = f"{pending_header} | {header}"
            title, company = _split_title_company(header)
            start, _ = _parse_date(m.group("start"))
            end, is_current = _parse_date(m.group("end"))
            current = DraftExperience(company=company[:200], title=title[:200], start_date=start,
                                      end_date=end, is_current=is_current)
            entries.append(current)
            pending = []
            marked = in_context = False
        elif not is_bullet and len(line) < 120 and _is_header_line(lines, i):
            pending.append(line)
        elif current is not None:
            if _CONTEXT_LINE.match(line):
                in_context = True  # a description of the employer, not something the candidate did
                continue
            if in_context and not is_bullet:
                continue  # the rest of that paragraph
            in_context = False
            if is_bullet:
                marked = True
                current.bullets.append(_BULLET.sub("", line))
            elif current.bullets and (line[:1].islower() or (marked and not current.bullets[-1].rstrip().endswith(
                    (".", "!", "?", ":")))):
                # A bullet that wrapped onto the next line (PDF text keeps the line break): join it back up.
                current.bullets[-1] = f"{current.bullets[-1].rstrip()} {line.strip()}"
            else:
                # Bullets without a marker (common in Word files) are any other line under a role.
                current.bullets.append(line)
        else:
            pending = [line] if len(line) < 120 else []
    for e in entries:
        e.technologies = sorted({s for b in e.bullets + [e.title] for s, _ in find_skills(b)})
    return entries


def entries_have(text: str, entries: list[DraftExperience]) -> bool:
    return any(text in (e.title, e.company) for e in entries)


def _total_years(exps: list[DraftExperience], today: date | None = None) -> float | None:
    today = today or date.today()
    spans = []
    for e in exps:
        if not e.start_date:
            continue
        y, mo = map(int, e.start_date.split("-"))
        start = y * 12 + mo
        if e.is_current or not e.end_date:
            end = today.year * 12 + today.month
        else:
            ey, em = map(int, e.end_date.split("-"))
            end = ey * 12 + em
        if end > start:
            spans.append((start, end))
    if not spans:
        return None
    spans.sort()
    merged: list[list[int]] = [list(spans[0])]
    for lo, hi in spans[1:]:
        if lo <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], hi)
        else:
            merged.append([lo, hi])
    return round(sum(hi - lo for lo, hi in merged) / 12, 1)


def structure_text(text: str) -> DraftProfile:
    d = DraftProfile()
    secs = _sections(text)
    header = secs.get("header", [])
    email = _EMAIL.search(text)
    phone = _PHONE.search("\n".join(header[:8]))
    links = sorted({m.group(1) for m in _LINK.finditer(text)})
    d.contact = {k: v for k, v in {"email": email.group(0) if email else None,
                                   "phone": phone.group(0).strip() if phone else None, "links": links}.items() if v}
    for line in header[:3]:
        if 2 <= len(line.split()) <= 5 and not re.search(r"[\d@/|]", line):
            d.full_name = line
            break
    if len(header) > 1:
        cand = next((ln for ln in header[1:5] if re.search(r"engineer|developer|architect|scientist|lead", ln, re.I)
                     and len(ln) < 120), None)
        d.headline = cand
    d.summary = " ".join(secs.get("summary", []))[:2000] or None

    skills: dict[str, str] = {}
    for line in secs.get("skills", []):
        for s, _ in find_skills(line):
            skills.setdefault(s, f"Skills section: {line[:160]}")
        for part in re.split(r"[,;|•·]", line):  # keep unknown skills the taxonomy doesn't know
            part = re.sub(r"^[\w\s&/+.-]{2,40}:\s*", "", part.strip()) if ":" in part else part.strip()
            if 1 < len(part) <= 30 and not re.search(r"\d{4}", part) and part.lower() not in {k.lower() for k in skills}:
                n = normalize_skill(part)
                skills.setdefault(n, f"Skills section: {line[:160]}")
    d.experiences = _experiences(secs.get("experience", []))
    for e in d.experiences:
        for t in e.technologies:
            skills.setdefault(t, f"Used as {e.title} at {e.company}".strip())
    for line in secs.get("projects", []):
        for s, _ in find_skills(line):
            skills.setdefault(s, f"Project: {line[:160]}")
    d.skills = [{"skill": k, "evidence": v} for k, v in skills.items()]
    d.education = secs.get("education", [])[:8]
    d.certifications = secs.get("certifications", [])[:10]
    d.years_experience = _total_years(d.experiences)
    if not d.experiences:
        d.warnings.append("No dated work experience found; add your roles manually.")
    if not skills:
        d.warnings.append("No skills section recognized; add your skills manually.")
    d.warnings.append("Review every item before approving. Work authorization is never read from resumes; "
                      "set it yourself in the profile.")
    return d


def structure_json(data: bytes) -> DraftProfile:
    """Accept JSON Resume (jsonresume.org) or JobRadar's own export format."""
    try:
        obj = json.loads(data.decode("utf-8"))
    except ValueError as exc:
        raise ResumeParseError("Invalid JSON") from exc
    if not isinstance(obj, dict):
        raise ResumeParseError("JSON resume must be an object")
    d = DraftProfile()
    basics = obj.get("basics") or {}
    d.full_name = basics.get("name") or obj.get("full_name")
    d.headline = basics.get("label") or obj.get("headline")
    d.summary = basics.get("summary") or obj.get("summary")
    d.contact = {k: v for k, v in {"email": basics.get("email"), "phone": basics.get("phone"),
                                   "links": [p.get("url") for p in basics.get("profiles", []) if p.get("url")]}.items() if v}
    skills: dict[str, str] = {}
    for s in obj.get("skills", []):
        if isinstance(s, str):
            skills.setdefault(normalize_skill(s), "JSON resume skills")
        elif isinstance(s, dict):
            for kw in [s.get("name"), *(s.get("keywords") or [])]:
                if kw:
                    skills.setdefault(normalize_skill(str(kw)), f"JSON resume skills: {s.get('name', '')}")
    for w in obj.get("work") or obj.get("experiences") or []:
        start, _ = _parse_date(str(w.get("startDate") or w.get("start_date") or ""))
        end_raw = w.get("endDate") or w.get("end_date")
        end, cur = _parse_date(str(end_raw)) if end_raw else (None, True)
        bullets = list(w.get("highlights") or w.get("bullets") or [])
        if w.get("summary"):
            bullets.insert(0, w["summary"])
        e = DraftExperience(company=w.get("name") or w.get("company") or "", title=w.get("position") or w.get("title") or "",
                            start_date=start, end_date=end, is_current=cur, bullets=[str(b) for b in bullets])
        e.technologies = sorted({s for b in e.bullets + [e.title] for s, _ in find_skills(b)} |
                                {normalize_skill(t) for t in w.get("technologies", [])})
        for t in e.technologies:
            skills.setdefault(t, f"Used as {e.title} at {e.company}")
        d.experiences.append(e)
    d.skills = [{"skill": k, "evidence": v} for k, v in skills.items()]
    d.education = [" ".join(filter(None, [ed.get("studyType"), ed.get("area"), ed.get("institution")]))
                   if isinstance(ed, dict) else str(ed) for ed in obj.get("education", [])]
    d.years_experience = _total_years(d.experiences)
    d.warnings.append("Review every item before approving.")
    return d


def parse_resume(kind: str, data: bytes) -> tuple[str, DraftProfile]:
    if kind == "json":
        return data.decode("utf-8"), structure_json(data)
    text = extract_text(kind, data)
    return text, structure_text(text)
