"""Resume import, fact-preserving tailoring, verification and export."""
from __future__ import annotations

import json
from io import BytesIO

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.candidates.resume_parse import parse_resume, structure_text
from app.core.security import UploadRejected, detect_upload_kind
from app.matching.facts import build_facts
from app.matching.pipeline import process_pending
from app.models import JobPosting, ResumeVersion, User
from app.resumes.export import resume_docx, resume_pdf
from app.resumes.tailor import TailorError, tailor_resume, verify_material, verify_text
from tests.conftest import NOW, hours, ingest, job, make_candidate, make_source

RESUME = """Jordan Sample
Senior Backend Engineer
jordan@example.com | +1 555 010 2000 | github.com/jsample

Summary
Backend engineer focused on data-intensive Python services.

Experience
Senior Backend Engineer, Example Corp    Jan 2021 - Present
- Built Kafka pipelines in Python processing 3 million events per day
- Led migration from MySQL to PostgreSQL
Software Engineer at Sample Labs   06/2017 - 12/2020
- Developed REST APIs with Django and Redis

Skills
Python, Kafka, PostgreSQL, Django, Redis, Docker, Kubernetes, Domain-driven design

Education
B.S. Computer Science, Example State University
"""


def test_structure_text_extracts_draft_without_inferring_authorization() -> None:
    d = structure_text(RESUME)
    assert d.full_name == "Jordan Sample"
    assert d.contact["email"] == "jordan@example.com"
    assert len(d.experiences) == 2
    e0, e1 = d.experiences
    assert (e0.title, e0.company, e0.start_date, e0.is_current) == ("Senior Backend Engineer", "Example Corp", "2021-01", True)
    assert (e1.title, e1.company, e1.start_date, e1.end_date) == ("Software Engineer", "Sample Labs", "2017-06", "2020-12")
    assert "Kafka" in e0.technologies
    names = {s["skill"] for s in d.skills}
    assert {"Python", "Kafka", "PostgreSQL", "Django", "Kubernetes", "Domain-driven design"} <= names
    assert d.education and d.years_experience and d.years_experience > 8
    assert "authorization" not in json.dumps(d.to_dict()).lower().replace("work authorization is never", "")


def test_json_resume_import() -> None:
    data = {"basics": {"name": "A B", "email": "a@example.com"},
            "work": [{"name": "Co", "position": "Engineer", "startDate": "2019-03", "highlights": ["Used Go and gRPC"]}],
            "skills": [{"name": "Backend", "keywords": ["Go", "gRPC"]}]}
    _, d = parse_resume("json", json.dumps(data).encode())
    assert d.experiences[0].is_current and {"Go", "gRPC"} <= {s["skill"] for s in d.skills}


def test_docx_resume_import() -> None:
    from docx import Document

    doc = Document()
    for line in RESUME.splitlines():
        doc.add_paragraph(line)
    buf = BytesIO()
    doc.save(buf)
    kind = detect_upload_kind("cv.docx", buf.getvalue(), 5_000_000)
    _, d = parse_resume(kind, buf.getvalue())
    assert kind == "docx" and len(d.experiences) == 2


def test_upload_validation() -> None:
    with pytest.raises(UploadRejected):
        detect_upload_kind("cv.pdf", b"not a pdf", 1000)
    with pytest.raises(UploadRejected):
        detect_upload_kind("cv.exe", b"MZ...", 1000)
    with pytest.raises(UploadRejected):
        detect_upload_kind("cv.txt", b"x" * 2000, 1000)
    with pytest.raises(UploadRejected):
        detect_upload_kind("cv.docx", b"PK\x03\x04garbage", 1000)
    assert detect_upload_kind("cv.pdf", b"%PDF-1.7 ...", 1000) == "pdf"


def _setup(db: Session, user: User):  # type: ignore[no-untyped-def]
    src = make_source(db)
    ingest(db, src, [job("0", "Placeholder")], NOW - hours(2))
    c = make_candidate(db, user)
    ingest(db, src, [job("0", "Placeholder"),
                     job("1", desc="Requirements\n- 5+ years of Python\n- PostgreSQL\n- Terraform", published=NOW - hours(1))],
           NOW - hours(1))
    process_pending(db, allow_llm=False)
    exp_ids = [e.id for e in c.experiences]
    db.add(ResumeVersion(candidate_id=c.id, name="Backend", category="backend", summary="Builds reliable services.",
                         skills=["Python", "PostgreSQL", "AWS", "Rust"], experience_ids=exp_ids))
    db.flush()
    p = db.scalar(select(JobPosting).where(JobPosting.external_id == "1"))
    return c, p


def test_tailoring_preserves_verified_facts(db: Session, user: User) -> None:
    c, p = _setup(db, user)
    materials = tailor_resume(db, c, p, use_ai=False, cover_letter=True)
    resume, cover, answers = materials
    content = resume.content
    exp = c.experiences[0]
    assert content["experience"][0]["company"] == exp.company and content["experience"][0]["title"] == exp.title
    assert set(content["experience"][0]["bullets"]) == set(exp.bullets)  # reordered, never invented
    assert "Rust" not in content["skills"]  # unapproved skill dropped even though the master lists it
    assert content["skills"][0] in ("Python", "PostgreSQL")  # job-relevant skills first
    assert resume.verification["passed"], resume.verification
    assert any("Terraform" in g for g in resume.flagged_gaps)  # missing qualification flagged
    assert resume.status == "draft"  # requires explicit approval
    assert cover.verification["passed"], cover.verification
    auth = next(a for a in answers.content["answers"] if "authorized" in a["question"])
    assert auth["answer"] == "Yes" and auth["source"]


def test_verification_catches_invented_content(db: Session, user: User) -> None:
    c, p = _setup(db, user)
    resume = tailor_resume(db, c, p, use_ai=False)[0]
    approved = set(build_facts(c).skills)
    tampered = json.loads(json.dumps(resume.content))
    tampered["experience"][0]["bullets"].append("Led a team of 40 engineers at Google")
    tampered["experience"][0]["title"] = "Principal Engineer"
    tampered["skills"].append("Haskell")
    tampered["summary"] += " Grew revenue by 300%."
    result = verify_material(tampered, c, approved)
    assert not result["passed"]
    text = " ".join(result["issues"])
    assert "Bullet not in approved experience" in text and "title changed" in text
    assert "Haskell" in text and "300%" in text


def test_verify_text_allows_numbers_from_facts() -> None:
    corpus = "Cut AWS costs by 25% across 12 services"
    assert verify_text("Cut costs by 25% using AWS", corpus, {"AWS"}) == []
    assert verify_text("Cut costs by 40%", corpus, {"AWS"})


def test_tailoring_requires_approved_experience(db: Session, user: User) -> None:
    c, p = _setup(db, user)
    for e in c.experiences:
        e.approved = False
    db.flush()
    with pytest.raises(TailorError):
        tailor_resume(db, c, p, use_ai=False)


def test_exports_render(db: Session, user: User) -> None:
    c, p = _setup(db, user)
    content = tailor_resume(db, c, p, use_ai=False)[0].content
    pdf = resume_pdf(content, draft=True)
    docx = resume_docx(content, draft=False)
    assert pdf.startswith(b"%PDF") and docx.startswith(b"PK")
    from pypdf import PdfReader

    text = PdfReader(BytesIO(pdf)).pages[0].extract_text()
    assert "DRAFT" in text and c.experiences[0].company in text


def test_structure_text_handles_common_layouts() -> None:
    # Title / company / dates on separate lines, bullets without markers (Word), odd PDF bullet glyphs.
    d = structure_text(
        "Maria Gonzalez\nSenior Data Engineer\n(415) 555-0134 | maria@example.com\n\n"
        "Work Experience\n"
        "Senior Data Engineer\nBrightline Health\nMarch 2021 - Present\n"
        "Built Airflow and dbt pipelines into Snowflake\n"
        "Cut warehouse cost by partitioning tables\n"
        "Data Engineer, Quantia Analytics   Jun 2017 - Feb 2021\n"
        "\x7f Developed Spark jobs in Python\n"
        " Maintained Kafka streams\n")
    assert d.contact["phone"] == "(415) 555-0134"
    roles = [(e.title, e.company, len(e.bullets)) for e in d.experiences]
    assert roles == [("Senior Data Engineer", "Brightline Health", 2), ("Data Engineer", "Quantia Analytics", 2)]
    assert d.experiences[1].bullets == ["Developed Spark jobs in Python", "Maintained Kafka streams"]
