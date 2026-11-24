"""Tests for study.py — the extractive study-guide pipeline (v13).

The Study Guides section of the briefing is built from the student's own
course files, with no LLM involved. Until v13 it had zero coverage: a
regression here fails soft (the section just disappears), so nothing
would have caught it. These tests pin the extraction and key-point
rules with real PDF/PPTX bytes built in-memory — no Canvas calls, no
network, no new dependencies (reportlab is not installed, so the PDF
is assembled by hand with a correct xref table).
"""
import io

import pytest
from pptx import Presentation
from pptx.util import Inches

import study


# ---------------------------------------------------------------- helpers

def _make_pptx_bytes():
    """Two-slide deck: headings, a signal sentence, and a table cell."""
    prs = Presentation()
    blank = prs.slide_layouts[6]
    s1 = prs.slides.add_slide(blank)
    t = s1.shapes.add_textbox(Inches(0.5), Inches(0.5),
                              Inches(9), Inches(1)).text_frame
    t.text = "LECTURE 5: REGRESSION"
    b = s1.shapes.add_textbox(Inches(0.5), Inches(1.5),
                              Inches(9), Inches(2)).text_frame
    b.text = ("The key idea is omitted variable bias.\n"
              "Ordinary least squares fits a line through the data.")
    s2 = prs.slides.add_slide(blank)
    table_shape = s2.shapes.add_table(1, 2, Inches(0.5), Inches(0.5),
                                      Inches(9), Inches(1))
    table_shape.table.cell(0, 0).text = "Assumption"
    table_shape.table.cell(0, 1).text = "MLR.4: zero conditional mean"
    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()


def _pdf_escape(text):
    return (text.replace("\\", "\\\\")
                .replace("(", "\\(").replace(")", "\\)"))


def _make_pdf_bytes(page_texts):
    """Minimal valid PDF, one page per text line, correct xref offsets."""
    objs = [None]  # 1-based: obj 1 catalog, 2 pages, 3 font, then pairs
    n_pages = len(page_texts)
    kids = " ".join(f"{4 + 2 * i} 0 R" for i in range(n_pages))
    objs.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objs.append(
        f"<< /Type /Pages /Kids [{kids}] /Count {n_pages} >>".encode())
    objs.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    for i, text in enumerate(page_texts):
        page_no, stream_no = 4 + 2 * i, 5 + 2 * i
        stream = (f"BT /F1 18 Tf 72 720 Td ({_pdf_escape(text)}) Tj ET"
                  .encode())
        objs.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 3 0 R >> >> "
            f"/Contents {stream_no} 0 R >>".encode())
        objs.append(b"<< /Length %d >>\nstream\n" % len(stream)
                    + stream + b"\nendstream")
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for i in range(1, len(objs)):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + objs[i] + b"\nendobj\n"
    xref_at = len(out)
    out += f"xref\n0 {len(objs)}\n".encode()
    out += b"0000000000 65535 f \n"
    for off in offsets[1:]:
        out += f"{off:010d} 00000 n \n".encode()
    out += (f"trailer\n<< /Size {len(objs)} /Root 1 0 R >>\n"
            f"startxref\n{xref_at}\n%%EOF\n").encode()
    return bytes(out)


class _FakeResp:
    def __init__(self, content):
        self.content = content

    def raise_for_status(self):
        pass


class _FakeSession:
    """Maps URL -> bytes; records every GET."""

    def __init__(self, by_url):
        self.by_url = by_url
        self.calls = []

    def get(self, url, timeout=30):
        self.calls.append(url)
        return _FakeResp(self.by_url[url])


class _FailingSession:
    def get(self, url, timeout=30):
        raise ConnectionError("boom")


def _file(display_name, url, file_id=7, updated_at="2026-11-10T00:00:00Z"):
    return {"display_name": display_name, "url": url, "id": file_id,
            "updated_at": updated_at,
            "html_url": url.replace("/download/", "/files/")}


# ------------------------------------------------------- key-point rules

def test_key_points_headings():
    text = "\n".join([
        "SUPPLY AND DEMAND",
        "Key terms:",
        "Lecture 7: Panel Data",
        "Chapter 3",
        "Ordinary least squares fits a line through the data.",
    ])
    points = study._key_points_from_text(text)
    assert points == ["SUPPLY AND DEMAND", "Key terms:",
                      "Lecture 7: Panel Data", "Chapter 3"]


def test_key_points_signal_sentences():
    text = "\n".join([
        "The definition of elasticity is responsiveness.",
        "This formula gives the slope of the line.",
        "Selection bias arises when the sample is not random.",
        "In other words, the effect is causal.",
        "Remember to check the standard errors.",
        "Therefore the estimate is biased.",
        "The lecture was held on a Tuesday.",
    ])
    points = study._key_points_from_text(text)
    assert len(points) == 6
    assert points[0].startswith("The definition")
    assert "The lecture was held on a Tuesday." not in points


def test_key_points_length_caps():
    long_heading = "A" * 91
    long_sentence = "The definition of " + "x" * 230 + "."
    text = "\n".join([long_heading, long_sentence, "SHORT HEADING"])
    assert study._key_points_from_text(text) == ["SHORT HEADING"]


def test_key_points_max_six():
    text = "\n".join(f"HEADING {i}" for i in range(8))
    assert len(study._key_points_from_text(text)) == 6


# ------------------------------------------------------------ file parsing

def test_pptx_text_real_file():
    slides = study._pptx_text(_make_pptx_bytes())
    assert [loc for loc, _ in slides] == ["slide 1", "slide 2"]
    assert "LECTURE 5: REGRESSION" in slides[0][1]
    assert "omitted variable bias" in slides[0][1]
    assert "MLR.4: zero conditional mean" in slides[1][1]


def test_pdf_text_real_file():
    pages = study._pdf_text(_make_pdf_bytes(
        ["CHAPTER 3: SUPPLY", "The definition of elasticity."]))
    assert [loc for loc, _ in pages] == ["p.1", "p.2"]
    assert "CHAPTER 3: SUPPLY" in pages[0][1]
    assert "definition of elasticity" in pages[1][1]


def test_extract_file_text_pdf_and_pptx():
    pdf = _make_pdf_bytes(["CHAPTER 3: SUPPLY"])
    pptx = _make_pptx_bytes()
    session = _FakeSession({"https://x/a.pdf": pdf,
                            "https://x/b.pptx": pptx})
    assert study.extract_file_text(
        session, _file("L3.pdf", "https://x/a.pdf"))[0][1].strip()
    chunks = study.extract_file_text(
        session, _file("L5.PPTX", "https://x/b.pptx"))
    assert any("LECTURE 5" in t for _, t in chunks)


def test_extract_file_text_skips_unknown_type_and_failures():
    session = _FakeSession({"https://x/a.docx": b"junk",
                            "https://x/b.pdf": b"not a pdf at all"})
    assert study.extract_file_text(
        session, _file("notes.docx", "https://x/a.docx")) == []
    assert study.extract_file_text(
        session, _file("bad.pdf", "https://x/b.pdf")) == []
    assert study.extract_file_text(_FailingSession(),
                                   _file("L3.pdf", "https://x/c.pdf")) == []
    assert study.extract_file_text(session, {"display_name": "L3.pdf"}) == []


# ------------------------------------------------------- recent study guides

def test_recent_study_guides(monkeypatch):
    pdf = _make_pdf_bytes(["CHAPTER 3: SUPPLY",
                           "The definition of elasticity."])
    pptx = _make_pptx_bytes()
    files = [
        _file("L3.pdf", "https://x/L3.pdf", file_id=1),
        _file("notes.txt", "https://x/notes.txt", file_id=2),
        _file("L5.pptx", "https://x/L5.pptx", file_id=3),
    ]
    monkeypatch.setattr(study, "get_paginated",
                        lambda session, url, params: files)
    session = _FakeSession({"https://x/L3.pdf": pdf,
                            "https://x/L5.pptx": pptx})
    guides = study.recent_study_guides(session, 123, "ECON360")
    assert [g["file"] for g in guides] == ["L3.pdf", "L5.pptx"]
    assert guides[0]["course"] == "ECON360"
    assert guides[0]["file_id"] == "1"
    assert guides[0]["updated_at"] == "2026-11-10T00:00:00Z"
    assert guides[0]["points"][0].endswith("(p.1)")
    assert "CHAPTER 3: SUPPLY" in guides[0]["points"][0]
    assert guides[0]["url"] == "https://x/L3.pdf"
    assert "CHAPTER 3: SUPPLY" in guides[0]["full_text"]
    assert any("LECTURE 5" in p for p in guides[1]["points"])


def test_recent_study_guides_respects_max_files(monkeypatch):
    pdf = _make_pdf_bytes(["CHAPTER 3: SUPPLY"])
    files = [_file(f"L{i}.pdf", f"https://x/L{i}.pdf", file_id=i)
             for i in range(1, 5)]
    monkeypatch.setattr(study, "get_paginated",
                        lambda session, url, params: files)
    session = _FakeSession({f"https://x/L{i}.pdf": pdf for i in range(1, 5)})
    guides = study.recent_study_guides(session, 123, "ECON360",
                                       max_files=2)
    assert len(guides) == 2


def test_recent_study_guides_skips_files_without_key_points(monkeypatch):
    pdf = _make_pdf_bytes(["The lecture was held on a Tuesday.",
                           "Ordinary least squares fits a line."])
    files = [_file("L3.pdf", "https://x/L3.pdf", file_id=1)]
    monkeypatch.setattr(study, "get_paginated",
                        lambda session, url, params: files)
    session = _FakeSession({"https://x/L3.pdf": pdf})
    assert study.recent_study_guides(session, 123, "ECON360") == []


def test_recent_study_guides_api_error(monkeypatch):
    def _boom(session, url, params):
        raise ConnectionError("Canvas down")

    monkeypatch.setattr(study, "get_paginated", _boom)
    assert study.recent_study_guides(_FailingSession(), 123,
                                     "ECON360") == []
