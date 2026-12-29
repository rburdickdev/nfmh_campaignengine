#!/usr/bin/env python3
"""Smoke-test extraction, NatLog digest handling, Word rendering, and optional Ollama model listing."""

from __future__ import annotations

import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.config import REFERENCE_DIGEST_CHARS, SAMPLE_PROMPT, SAMPLE_ZIP
from app.docx_writer import build_docx
from app.extract import extract_corpus, extract_prompt_pdf, unpack_zip
from app.logutil import configure_logging
from app.ollama_client import list_models, ping
from app.pipeline import _output_filename


def main() -> int:
    configure_logging()
    logger = logging.getLogger("campaignengine.smoke")
    logger.info("Smoke test start")

    if not SAMPLE_PROMPT.exists() or not SAMPLE_ZIP.exists():
        print("Sample prompt or ZIP is missing.")
        return 1

    prompt_text = extract_prompt_pdf(SAMPLE_PROMPT.read_bytes(), SAMPLE_PROMPT.name)
    assert "Campaign Engine" in prompt_text
    assert "Word" in prompt_text or "Microsoft Word" in prompt_text
    print(f"Prompt PDF extracted ({len(prompt_text)} chars)")

    tmp = ROOT / "output" / "_smoke_unpack"
    if tmp.exists():
        for path in sorted(tmp.rglob("*"), reverse=True):
            if path.is_file():
                path.unlink()
            elif path.is_dir():
                path.rmdir()
    files = unpack_zip(SAMPLE_ZIP.read_bytes(), tmp)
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
            print(f"Expected a {required} file in the sample ZIP")
            return 1

    manuals = [item for item in extracted if "NL Full Manual" in item.path]
    if not manuals:
        print("Expected the NatLog full manual in the sample ZIP")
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
        prompt_name=SAMPLE_PROMPT.name,
        zip_name=SAMPLE_ZIP.name,
        model="smoke-test",
        inventory_lines=[item.path for item in extracted],
    )
    out = ROOT / "output" / "smoke_test_specification.docx"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(docx_bytes)
    print(f"Wrote {out} ({len(docx_bytes)} bytes)")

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
