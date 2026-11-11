"""Study guides from the student's own course files — no LLM key needed.

v1 approach (extractive, honest about what it is):
  - Pull the most recently uploaded files per course (Canvas Files API).
  - Extract text from PDFs (pypdf) and PowerPoints (python-pptx).
  - Pull out the bones of each deck: slide titles, headings, definition
    lines, and sentences with exam-signal words ("important", "note that",
    "the key", "formula", "definition", "bias", "effect").
  - Present it as a study sheet with the source file named, so the student
    can open the deck and check anything.

  This is NOT an AI summary. It is the deck's own key points, lifted out.
  When an LLM key is added (v2), the same file text feeds a real summary
  and this extractor becomes the fallback / citation layer.

Shared-cache hook (v2): the extracted text is keyed by
(course_id, file id, file updated_at) — once one student in a course has
it, every classmate reuses it for $0. The study sheet assembled around it
is still per-user (their courses, their due dates).
"""
import io
import re

from pypdf import PdfReader
from pptx import Presentation

from engine import get_paginated, CANVAS_BASE

KEY_SENTENCE_RES = [
    re.compile(r"\bimportant\b", re.I),
    re.compile(r"\bnote that\b", re.I),
    re.compile(r"\bthe key\b", re.I),
    re.compile(r"\bdefinition\b", re.I),
    re.compile(r"\bformula\b", re.I),
    re.compile(r"\bbias\b", re.I),
    re.compile(r"\beffect\b", re.I),
    re.compile(r"\bin other words\b", re.I),
    re.compile(r"\bremember\b", re.I),
    re.compile(r"\btherefore\b|\bthus\b", re.I),
]


def _pdf_text(content):
    reader = PdfReader(io.BytesIO(content))
    pages = []
    for i, page in enumerate(reader.pages):
        pages.append((f"p.{i + 1}", page.extract_text() or ""))
    return pages


def _pptx_text(content):
    prs = Presentation(io.BytesIO(content))
    slides = []
    for i, slide in enumerate(prs.slides):
        lines = []
        for shape in slide.shapes:
            if shape.has_text_frame:
                for para in shape.text_frame.paragraphs:
                    t = "".join(run.text for run in para.runs).strip()
                    if t:
                        lines.append(t)
            if shape.has_table:
                for row in shape.table.rows:
                    for cell in row.cells:
                        if cell.text.strip():
                            lines.append(cell.text.strip())
        slides.append((f"slide {i + 1}", "\n".join(lines)))
    return slides


def extract_file_text(session, file_info):
    """Download one Canvas file and return [(loc, text)] chunks, or []."""
    name = (file_info.get("display_name") or "").lower()
    url = file_info.get("url")
    if not url:
        return []
    try:
        r = session.get(url, timeout=30)
        r.raise_for_status()
    except Exception:
        return []
    try:
        if name.endswith(".pdf"):
            return _pdf_text(r.content)
        if name.endswith(".pptx"):
            return _pptx_text(r.content)
    except Exception:
        return []
    return []


def _key_points_from_text(text, max_points=6):
    """Slide titles + heading-ish lines + exam-signal sentences."""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    points = []
    for ln in lines:
        if len(ln) <= 90 and (ln.isupper() or ln.endswith(":")
                              or re.match(r"^(Chapter|Lecture|Week|Part)\b", ln)):
            points.append(ln)
        elif any(rx.search(ln) for rx in KEY_SENTENCE_RES) and len(ln) <= 220:
            points.append(ln)
        if len(points) >= max_points:
            break
    return points


def recent_study_guides(session, course_id, course_name, max_files=2):
    """Study sheets for the newest files in one course.

    Returns [{file, loc, points, url}]. Only files with extractable text
    and at least one key point are returned.
    """
    try:
        files = get_paginated(
            session, f"{CANVAS_BASE}/courses/{course_id}/files",
            {"sort": "created_at", "order": "desc", "per_page": max_files * 3},
        )
    except Exception:
        return []
    guides, seen = [], 0
    for f in files:
        if seen >= max_files:
            break
        name = (f.get("display_name") or "").lower()
        if not (name.endswith(".pdf") or name.endswith(".pptx")):
            continue
        chunks = extract_file_text(session, f)
        points = []
        full_text = "\n".join(text for _, text in chunks)
        for loc, text in chunks:
            for p in _key_points_from_text(text):
                points.append(f"{p} ({loc})")
            if len(points) >= 6:
                break
        if points:
            guides.append({
                "course": course_name,
                "file": f.get("display_name"),
                "file_id": str(f.get("id")),
                "updated_at": f.get("updated_at"),
                "full_text": full_text,
                "points": points[:6],
                "url": f.get("html_url") or f.get("url"),
            })
            seen += 1
    return guides
