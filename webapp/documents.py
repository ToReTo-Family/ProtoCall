"""Restricted user templates: only simple named placeholders, no executable Jinja."""
import re
import zipfile
from pathlib import Path

from docx import Document
from docx.shared import Cm, Pt
from fastapi import HTTPException
from jinja2 import StrictUndefined
from jinja2.sandbox import SandboxedEnvironment

FIELDS = {"meeting_title", "meeting_date", "meeting_number", "location", "secretary_name", "protocol_text", "summary_text", "participants", "transcript_text"}


def validate_word_template(path):
    from docxtpl import DocxTemplate
    template = DocxTemplate(str(path))
    # docxtpl joins Word runs before rendering; validate that exact representation.
    template.init_docx()
    parts = [template.get_xml()]
    with zipfile.ZipFile(path) as archive:
        parts.extend(archive.read(n).decode("utf-8") for n in archive.namelist() if re.fullmatch(r"word/(header|footer)\d+\.xml", n))
    found = False
    for part in parts:
        xml = template.patch_xml(part)
        if "{%" in xml or "{#" in xml:
            raise HTTPException(422, "Word-шаблон поддерживает только простые поля {{ имя_поля }}")
        for expression in re.findall(r"{{(.*?)}}", xml, flags=re.S):
            if expression.strip() not in FIELDS:
                raise HTTPException(422, "Неизвестное поле Word-шаблона: " + expression[:100])
            found = True
    if not found:
        raise HTTPException(422, "В Word-шаблоне нет полей. Для образца без полей выберите тип «Содержание»")


def summary_to_text(summary):
    lines = ["## Краткое содержание", summary.summary_text, "", "## Участники", ", ".join(summary.participants), "", "## Повестка"]
    lines.extend(f"- {x}" for x in summary.agenda)
    lines += ["", "## Обсуждение"]
    for topic in summary.discussed_topics:
        lines.append(f"### {topic.title}")
        lines.extend(f"- {x}" for x in topic.theses)
    lines += ["", "## Решения"]
    for item, evidence in zip(summary.key_decisions, summary.decision_evidence):
        lines += [f"- {item}", f"  Основание: «{evidence}»"]
    lines += ["", "## Поручения"]
    for item in summary.action_items:
        lines += [f"- {item.task}", f"  Ответственный: {item.responsible or 'Не указан'}; срок: {item.deadline or 'Не указан'}.", f"  Основание: «{item.evidence}»"]
    return "\n".join(lines)


def add_markdown(doc, text):
    """Render common Markdown blocks, including tables, without HTML execution."""
    lines = text.splitlines()
    index = 0
    while index < len(lines):
        line = lines[index]
        if index + 1 < len(lines) and "|" in line and re.fullmatch(r"\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)+\|?\s*", lines[index + 1]):
            cells = lambda value: [cell.strip() for cell in value.strip().strip("|").split("|")]
            headings = cells(line)
            table = doc.add_table(rows=1, cols=len(headings))
            table.style = "Table Grid"
            for cell, heading in zip(table.rows[0].cells, headings):
                cell.text = heading
                for run in cell.paragraphs[0].runs:
                    run.bold = True
            index += 2
            while index < len(lines) and "|" in lines[index] and lines[index].strip():
                values = cells(lines[index])
                row = table.add_row()
                for cell, value in zip(row.cells, values):
                    cell.text = value
                index += 1
            continue
        if line.startswith("### "):
            doc.add_heading(line[4:], 3)
        elif line.startswith("## "):
            doc.add_heading(line[3:], 2)
        elif line.startswith("# "):
            doc.add_heading(line[2:], 1)
        elif line.startswith("- "):
            doc.add_paragraph(line[2:], style="List Bullet")
        else:
            doc.add_paragraph(line)
        index += 1


def export_document(meeting, revision, target: Path, template_path=None):
    if template_path:
        from docxtpl import DocxTemplate
        validate_word_template(template_path)
        doc = DocxTemplate(str(template_path))
        transcript = meeting.transcript or {"segments": []}
        context = {key: "" for key in FIELDS}
        context.update(meeting.metadata_json)
        context.update(meeting_title=meeting.title, protocol_text=revision.text, summary_text=revision.text,
                       participants=", ".join(dict.fromkeys(x["speaker_name"] for x in transcript["segments"])),
                       transcript_text="\n".join(f"{x['speaker_name']}: {x['text']}" for x in transcript["segments"]))
        doc.render(context, jinja_env=SandboxedEnvironment(undefined=StrictUndefined), autoescape=True)
    else:
        doc = Document()
        section = doc.sections[0]
        section.top_margin = section.bottom_margin = Cm(2)
        style = doc.styles["Normal"]
        style.font.name, style.font.size = "Arial", Pt(11)
        doc.add_heading(meeting.title, 0)
        meta = meeting.metadata_json
        doc.add_paragraph(f"Протокол № {meta.get('meeting_number', '')} • {meta.get('meeting_date', '')}")
        if meta.get("location"):
            doc.add_paragraph("Место: " + meta["location"])
        if meta.get("secretary_name"):
            doc.add_paragraph("Секретарь: " + meta["secretary_name"])
        add_markdown(doc, revision.text)
    target.parent.mkdir(parents=True, exist_ok=True)
    doc.save(target)
