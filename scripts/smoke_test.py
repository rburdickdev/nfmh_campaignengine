#!/usr/bin/env python3
"""Smoke-test extraction, NatLog digest handling, Word rendering, and optional Ollama model listing."""

from __future__ import annotations

import io
import logging
import sys
import zipfile
from pathlib import Path

import fitz
from docx import Document
from openpyxl import Workbook
from PIL import Image
from pptx import Presentation
from pptx.util import Inches

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.config import REFERENCE_DIGEST_CHARS
from app.docx_writer import build_docx
from app.extract import extract_corpus, extract_prompt_pdf, unpack_zip
from app.logutil import configure_logging
from app.ollama_client import list_models, ping
from app.pipeline import _output_filename


def _pdf_bytes(text: str, pages: int = 1) -> bytes:
    document = fitz.open()
    for index in range(pages):
        page = document.new_page()
        page.insert_text((72, 72), f"{text} (page {index + 1})")
    payload = document.tobytes()
    document.close()
    return payload


def _docx_bytes(text: str) -> bytes:
    document = Document()
    document.add_paragraph(text)
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def _xlsx_bytes() -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Bookings"
    sheet["A1"] = "Campaign"
    sheet["B1"] = "Aired"
    sheet["A2"] = "Demo"
    sheet["B2"] = "Yes"
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _pptx_bytes() -> bytes:
    presentation = Presentation()
    slide = presentation.slides.add_slide(presentation.slide_layouts[5])
    box = slide.shapes.add_textbox(Inches(1), Inches(1), Inches(8), Inches(1))
    box.text_frame.text = "Campaign handover workflow"
    buffer = io.BytesIO()
    presentation.save(buffer)
    return buffer.getvalue()


def _png_bytes() -> bytes:
    image = Image.new("RGB", (120, 40), color=(255, 255, 255))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _fixture_zip() -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("BOOKING PHASE/NAT LOG/NL Full Manual 2025.pdf", _pdf_bytes("NatLog airtime tracking", pages=3))
        archive.writestr("PROCESS OVERVIEW/workflow.docx", _docx_bytes("Sales submits a campaign brief."))
        archive.writestr("PROCESS OVERVIEW/bookings.xlsx", _xlsx_bytes())
        archive.writestr("PROCESS OVERVIEW/handover.pptx", _pptx_bytes())
        archive.writestr("REPORTING PHASE/example.pdf", _pdf_bytes("Campaign report"))
        archive.writestr("PROPOSAL PHASE/stats.png", _png_bytes())
    return buffer.getvalue()


def main() -> int:
    configure_logging()
    logger = logging.getLogger("campaignengine.smoke")
    logger.info("Smoke test start")

    prompt_bytes = _pdf_bytes("Campaign Engine specification. Produce a Microsoft Word document.")
    prompt_text = extract_prompt_pdf(prompt_bytes, "prompt.pdf")
    assert "Campaign Engine" in prompt_text
    assert "Word" in prompt_text
    print(f"Prompt PDF extracted ({len(prompt_text)} chars)")

    tmp = ROOT / "output" / "_smoke_unpack"
    if tmp.exists():
        for path in sorted(tmp.rglob("*"), reverse=True):
            if path.is_file():
                path.unlink()
            elif path.is_dir():
                path.rmdir()
    files = unpack_zip(_fixture_zip(), tmp)
    print(f"Unpacked {len(files)} files")
    extracted = extract_corpus(files, tmp)
    empty = [item.path for item in extracted if not item.text.strip()]
    print(f"Extracted text from {len(extracted) - len(empty)}/{len(extracted)} files")
    for item in extracted:
        print(
            f"  - {item.path}: {item.kind}, {item.char_count} chars, "
            f"truncated={item.truncated}, role={item.role}, analysis={item.analysis}"
        )
    if empty:
        print("Files with no text:", empty)

    kinds = {item.kind for item in extracted}
    for required in {"pdf", "docx", "xlsx", "pptx", "image"}:
        if required not in kinds:
            print(f"Expected a {required} file in the fixture ZIP")
            return 1

    manuals = [item for item in extracted if "NL Full Manual" in item.path]
    if not manuals:
        print("Expected the NatLog full manual in the fixture ZIP")
        return 1
    manual = manuals[0]
    if manual.analysis != "digest" or manual.role != "natlog_tracking":
        print(
            f"NatLog manual should be digest/natlog_tracking, got analysis={manual.analysis} role={manual.role}"
        )
        return 1
    if len(manual.text) > REFERENCE_DIGEST_CHARS + 50:
        print(f"NatLog digest is too large: {len(manual.text)} chars")
        return 1
    print(
        f"NatLog manual digested: pages={manual.page_count} stored_chars={len(manual.text)} "
        f"raw_chars={manual.char_count}"
    )

    filename = _output_filename({"title": "Smoke Test Specification"})
    if not filename.endswith(".docx") or "_" not in filename:
        print(f"Expected a timestamped output filename, got {filename}")
        return 1
    print(f"Timestamped filename example: {filename}")

    spec = {
        "title": "Smoke Test Specification",
        "subtitle": "Renderer check",
        "organisation": "Namibia Future Media",
        "document_type": "Product Requirements Document",
        "version": "0.1",
        "sections": [
            {
                "heading": "Executive summary",
                "level": 1,
                "paragraphs": ["The renderer can write headings, bullets, tables, and requirements."],
                "bullets": ["Prompt PDF ingested", "Process ZIP ingested"],
                "tables": [
                    {
                        "caption": "Inputs",
                        "headers": ["Input", "Format"],
                        "rows": [["Prompt", "PDF"], ["Process pack", "ZIP"]],
                    }
                ],
                "requirements": [
                    {
                        "id": "FR-001",
                        "priority": "Must",
                        "statement": "The system shall produce a downloadable Word document.",
                    }
                ],
            }
        ],
    }
    docx_bytes = build_docx(
        spec,
        prompt_name="prompt.pdf",
        zip_name="process_docs.zip",
        model="smoke-test",
        inventory_lines=[item.path for item in extracted],
    )
    out = ROOT / "output" / "smoke_test_specification.docx"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(docx_bytes)
    print(f"Wrote {out} ({len(docx_bytes)} bytes)")

    from docx import Document

    rendered = Document(str(out))
    texts = [paragraph.text.strip() for paragraph in rendered.paragraphs if paragraph.text.strip()]
    joined = "\n".join(texts)
    if "Generated from prompt" in joined or "Ollama model" in joined:
        print("PRD still contains generation metadata")
        return 1
    if "Contents" not in texts:
        print("PRD is missing the table of contents")
        return 1
    if "Appendix A - Source Documents" not in texts:
        print("PRD is missing the renamed source-documents appendix")
        return 1
    if "The following source documents were referenced in the creation of this PRD." not in texts:
        print("PRD appendix intro was not updated")
        return 1

    reachable, message = ping()
    print(message)
    models, note, live = list_models()
    print(note)
    print("Models:", ", ".join(models) if models else "(none)")
    if reachable and not live:
        print("Ollama was reachable but live model listing failed.")
    logger.info("Smoke test passed")
    print("Smoke test passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
