from __future__ import annotations

import io
import re
from typing import Any

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_LINE_SPACING
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

NAVY = RGBColor(0x0F, 0x2C, 0x4C)
TEAL = RGBColor(0x1F, 0x6F, 0x6A)
SLATE = RGBColor(0x33, 0x3A, 0x44)


def build_docx(
    spec: dict[str, Any],
    *,
    prompt_name: str,
    zip_name: str,
    model: str,
    inventory_lines: list[str],
    fallback_markdown: str | None = None,
) -> bytes:
    document = Document()
    _set_defaults(document)
    _add_header_footer(document, spec.get("title") or "Specification")

    spec = normalize_prd_spec(spec)
    title = str(spec.get("title") or "Product Specification")
    subtitle = str(spec.get("subtitle") or "")

    title_p = document.add_paragraph()
    title_run = title_p.add_run(title)
    title_run.bold = True
    title_run.font.size = Pt(26)
    title_run.font.color.rgb = NAVY

    if subtitle:
        sub = document.add_paragraph()
        sub_run = sub.add_run(subtitle)
        sub_run.italic = True
        sub_run.font.size = Pt(13)
        sub_run.font.color.rgb = SLATE

    sections = spec.get("sections") if isinstance(spec.get("sections"), list) else []
    toc_headings = _toc_headings(sections)
    if sections:
        document.add_heading("Contents", level=1)
        for heading_text in toc_headings:
            document.add_paragraph(heading_text, style="List Number")
        document.add_paragraph("Appendix A - Source Documents", style="List Number")
        for section in sections:
            if isinstance(section, dict):
                _write_section(document, section)
    elif fallback_markdown:
        document.add_heading("Specification", level=1)
        _write_markdownish(document, fallback_markdown)
    else:
        document.add_heading("Specification", level=1)
        document.add_paragraph("The model did not return structured sections.")

    document.add_heading("Appendix A - Source Documents", level=1)
    document.add_paragraph(
        "The following source documents were referenced in the creation of this PRD."
    )
    for line in inventory_lines:
        document.add_paragraph(_source_document_label(line), style="List Bullet")

    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def normalize_prd_spec(spec: dict[str, Any]) -> dict[str, Any]:
    """Keep the Word PRD focused on requirements content rather than generation notes."""
    cleaned = dict(spec)
    sections: list[dict[str, Any]] = []
    for section in cleaned.get("sections") or []:
        if not isinstance(section, dict):
            continue
        item = dict(section)
        heading = str(item.get("heading") or "").strip()
        if re.search(r"current[- ]state(\s+assessment)?", heading, flags=re.IGNORECASE):
            item["heading"] = "Current Workflow Steps"
            heading = "Current Workflow Steps"
        if heading.lower() == "current workflow steps":
            item["paragraphs"] = []
            item["bullets"] = []
            item["requirements"] = []
            tables = []
            for table in item.get("tables") or []:
                if isinstance(table, dict):
                    table = dict(table)
                    caption = str(table.get("caption") or "")
                    if re.search(r"current[- ]state", caption, flags=re.IGNORECASE):
                        table["caption"] = "Current Workflow Steps"
                    tables.append(table)
            item["tables"] = tables
        sections.append(item)
    cleaned["sections"] = sections
    return cleaned


def spec_from_markdown(markdown: str, title: str = "Product Specification") -> dict[str, Any]:
    sections: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for raw_line in markdown.splitlines():
        line = raw_line.rstrip()
        heading_match = re.match(r"^(#{1,3})\s+(.*)$", line)
        if heading_match:
            if current:
                sections.append(current)
            current = {
                "heading": heading_match.group(2).strip(),
                "level": len(heading_match.group(1)),
                "paragraphs": [],
                "bullets": [],
                "tables": [],
                "requirements": [],
            }
            continue
        if current is None:
            current = {
                "heading": title,
                "level": 1,
                "paragraphs": [],
                "bullets": [],
                "tables": [],
                "requirements": [],
            }
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith(("- ", "* ")):
            current["bullets"].append(stripped[2:].strip())
        else:
            current["paragraphs"].append(stripped)
    if current:
        sections.append(current)
    return {"title": title, "sections": sections}


def _write_section(document: Document, section: dict[str, Any]) -> None:
    heading = str(section.get("heading") or "Section").strip()
    level = int(section.get("level") or 1)
    level = 1 if level < 1 else 2 if level > 2 else level
    document.add_heading(heading, level=level)

    for paragraph in section.get("paragraphs") or []:
        text = str(paragraph).strip()
        if text:
            document.add_paragraph(text)

    for bullet in section.get("bullets") or []:
        text = str(bullet).strip()
        if text:
            document.add_paragraph(text, style="List Bullet")

    for table in section.get("tables") or []:
        if isinstance(table, dict):
            _write_table(document, table)

    requirements = section.get("requirements") or []
    if requirements:
        rows = []
        for item in requirements:
            if not isinstance(item, dict):
                continue
            rows.append(
                [
                    str(item.get("id") or ""),
                    str(item.get("priority") or ""),
                    str(item.get("statement") or item.get("text") or ""),
                ]
            )
        if rows:
            _write_table(
                document,
                {
                    "caption": "Requirements",
                    "headers": ["ID", "Priority", "Statement"],
                    "rows": rows,
                },
            )


def _write_table(document: Document, table_spec: dict[str, Any]) -> None:
    headers = [str(h) for h in (table_spec.get("headers") or [])]
    rows = table_spec.get("rows") or []
    caption = str(table_spec.get("caption") or "").strip()
    if caption:
        cap = document.add_paragraph()
        run = cap.add_run(caption)
        run.bold = True
        run.font.size = Pt(10)
        run.font.color.rgb = TEAL
    if not headers and rows:
        first = rows[0]
        headers = [f"Column {i}" for i in range(1, len(first) + 1)]
    if not headers:
        return
    table = document.add_table(rows=1 + len(rows), cols=len(headers))
    table.style = "Table Grid"
    for idx, header in enumerate(headers):
        cell = table.rows[0].cells[idx]
        cell.text = header
        for paragraph in cell.paragraphs:
            for run in paragraph.runs:
                run.bold = True
                run.font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)
        _shade_cell(cell, "0F2C4C")
    for row_idx, row in enumerate(rows, start=1):
        values = list(row) if isinstance(row, (list, tuple)) else [row]
        for col_idx in range(len(headers)):
            value = values[col_idx] if col_idx < len(values) else ""
            table.rows[row_idx].cells[col_idx].text = str(value)
    document.add_paragraph()


def _write_markdownish(document: Document, markdown: str) -> None:
    spec = spec_from_markdown(markdown)
    for section in spec.get("sections") or []:
        _write_section(document, section)


def _set_defaults(document: Document) -> None:
    section = document.sections[0]
    section.top_margin = Cm(2.0)
    section.bottom_margin = Cm(2.0)
    section.left_margin = Cm(2.2)
    section.right_margin = Cm(2.2)
    normal = document.styles["Normal"]
    normal.font.name = "Calibri"
    normal.font.size = Pt(11)
    normal.font.color.rgb = SLATE
    normal.paragraph_format.space_after = Pt(8)
    normal.paragraph_format.line_spacing_rule = WD_LINE_SPACING.SINGLE
    for style_name, size in (("Heading 1", 16), ("Heading 2", 13), ("Heading 3", 12)):
        style = document.styles[style_name]
        style.font.color.rgb = NAVY
        style.font.size = Pt(size)
        style.font.bold = True


def _add_header_footer(document: Document, title: str) -> None:
    section = document.sections[0]
    header = section.header.paragraphs[0]
    header.text = title
    header.runs[0].font.size = Pt(9)
    header.runs[0].font.color.rgb = TEAL

    footer = section.footer.paragraphs[0]
    footer.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    run = footer.add_run("Page ")
    run.font.size = Pt(9)
    _add_page_number(footer)


def _add_page_number(paragraph) -> None:
    run = paragraph.add_run()
    fld_begin = OxmlElement("w:fldChar")
    fld_begin.set(qn("w:fldCharType"), "begin")
    instr = OxmlElement("w:instrText")
    instr.set(qn("xml:space"), "preserve")
    instr.text = " PAGE "
    fld_end = OxmlElement("w:fldChar")
    fld_end.set(qn("w:fldCharType"), "end")
    run._r.append(fld_begin)
    run._r.append(instr)
    run._r.append(fld_end)


def _toc_headings(sections: list[Any]) -> list[str]:
    headings: list[str] = []
    for section in sections:
        if not isinstance(section, dict):
            continue
        heading_text = str(section.get("heading") or "").strip()
        if heading_text:
            headings.append(heading_text)
    return headings


def _source_document_label(line: str) -> str:
    text = str(line).strip()
    if " (" in text:
        text = text.split(" (", 1)[0].strip()
    return text or str(line).strip()


def _shade_cell(cell, hex_color: str) -> None:
    tc = cell._tc
    tc_pr = tc.get_or_add_tcPr()
    shade = OxmlElement("w:shd")
    shade.set(qn("w:fill"), hex_color)
    shade.set(qn("w:val"), "clear")
    tc_pr.append(shade)
