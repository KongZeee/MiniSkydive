"""Create a new local document from structured data. Never opens user files or runs macros."""

from __future__ import annotations

import datetime
import os
import re
import tempfile
import uuid
import zipfile
from pathlib import Path

from skydive_agent.agent.quick_flow import valid_export


def _word(path, title, rows, _chart):
    from docx import Document
    from docx.shared import Pt, RGBColor

    doc = Document()
    doc.styles["Normal"].font.size = Pt(11)
    doc.styles["Normal"].paragraph_format.space_after = Pt(8)
    doc.styles["Title"].font.color.rgb = RGBColor.from_string("133E69")
    doc.add_heading(title, level=0)
    for heading, *lines in rows:
        doc.add_heading(heading, level=1)
        for line in lines:
            doc.add_paragraph(line)
    doc.save(path)
    expect = [title] + [line for row in rows for line in row]
    if [p.text for p in Document(path).paragraphs] != expect:
        raise ValueError("Word paragraph readback failed")


def _sheet(path, title, rows, chart):
    from openpyxl import Workbook, load_workbook
    from openpyxl.chart import BarChart, LineChart, Reference
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils.cell import get_column_letter

    book = Workbook()
    sheet = book.active
    sheet.title = "Data"
    book.properties.title = title
    sheet.freeze_panes = "A2"
    for row in rows:
        sheet.append(row)
    for cells in sheet.iter_cols():
        header = cells[0]
        header.font = Font(bold=True, color="FFFFFF")
        header.fill = PatternFill("solid", fgColor="195187")
        sheet.column_dimensions[header.column_letter].width = min(
            56, max(14, 4 + max(len(str(c.value)) * 2 for c in cells))
        )
        for cell in cells:
            if isinstance(cell.value, str):
                cell.data_type = "s"
            cell.alignment = Alignment(vertical="center", wrap_text=True)
            if cell.row % 2 == 0:
                cell.fill = PatternFill("solid", fgColor="EDF5FC")
    sheet.row_dimensions[1].height = 25
    sheet.auto_filter.ref = sheet.dimensions
    if chart:
        graph = LineChart() if chart == "line" else BarChart()
        graph.title = title
        graph.add_data(
            Reference(sheet, min_col=2, max_col=len(rows[0]), min_row=1, max_row=len(rows)), titles_from_data=True
        )
        graph.set_categories(Reference(sheet, min_col=1, min_row=2, max_row=len(rows)))
        sheet.add_chart(graph, get_column_letter(len(rows[0]) + 2) + "2")
    book.save(path)
    book.close()
    restored = load_workbook(path, data_only=False)
    try:
        if [list(r) for r in restored.active.values] != rows:
            raise ValueError("Spreadsheet cell readback failed")
        if chart and len(restored.active._charts) != 1:
            raise ValueError("Spreadsheet chart readback failed")
    finally:
        restored.close()


def _slides(path, title, rows, _chart):
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.util import Inches, Pt

    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
    prs.core_properties.title = title
    expected = []

    def label(slide, value, y, size, color, height, *, bold=False):
        shape = slide.shapes.add_textbox(Inches(0.87), Inches(y), Inches(11.58), Inches(height))
        box = shape.text_frame
        box.word_wrap = True
        p = box.paragraphs[0]
        p.text = value
        p.font.size, p.font.bold = Pt(size), bold
        p.font.color.rgb = RGBColor.from_string(color)

    def units(s):
        return sum(2 if ord(c) > 255 else 1 for c in s)

    for heading, *lines in rows:
        # Fit by splitting long sections across slides instead of shrinking the font to illegibility.
        chunks = []
        for line in lines:
            chunk = ""
            for c in line:
                if units(chunk + c) > 72:
                    chunks.append(chunk)
                    chunk = ""
                chunk += c
            chunks.append(chunk)
        for offset in range(0, len(chunks), 6):
            group = chunks[offset : offset + 6]
            if len(prs.slides) >= 48 or units(heading) > 86:
                raise ValueError("Slide content too long")
            slide = prs.slides.add_slide(prs.slide_layouts[6])
            strip = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, Inches(0.19), Inches(7.5))
            strip.fill.solid()
            strip.fill.fore_color.rgb = RGBColor.from_string("1B8278")
            strip.line.fill.background()
            tag = f"{len(prs.slides):02d}    {title}"
            label(slide, tag, 0.38, 13, "1B8278", 0.65, bold=True)
            label(slide, heading, 1.06, 31, "123D63", 1.25, bold=True)
            for j, line in enumerate(group):
                label(slide, line, 2.5 + j * 0.74, 19, "203C52", 0.73)
            expected.append([tag, heading, *group])
    prs.save(path)
    actual = [[s.text for s in slide.shapes if s.has_text_frame and s.text] for slide in Presentation(path).slides]
    if actual != expected:
        raise ValueError("Presentation readback failed")


def create(parts, directory: Path, cancel):
    if not valid_export(parts) or parts[0] != "export":
        raise ValueError("Invalid document")
    _, kind, title, rows, chart = parts
    if cancel.is_set():
        return None
    directory.mkdir(parents=True, exist_ok=True)
    title_part = re.sub(r"[^\w \-]+", "_", title)[:48].strip(" ._") or "Document"
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    target = directory / f"{title_part}-{stamp}-{uuid.uuid4().hex[:8]}.{kind}"
    with tempfile.TemporaryDirectory(prefix=".quick-", dir=directory) as temp:
        stage = Path(temp) / ("preview." + kind)
        if cancel.is_set():
            return None
        {"xlsx": _sheet, "pptx": _slides, "docx": _word}[kind](stage, title, rows, chart)
        with zipfile.ZipFile(stage) as archive:
            if archive.testzip() is not None:
                raise ValueError("Damaged document")
        if cancel.is_set():
            return None
        # Publish once, atomically. Neither branch replaces an existing file.
        if os.name == "nt":
            stage.rename(target)
        else:
            os.link(stage, target)
    return target
