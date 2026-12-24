import io
import logging
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from docx import Document
from docx.shared import Inches, Pt, RGBColor
from pypdf import PdfReader
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

from services.api.services.extractor import ResumeExtractorService

logger = logging.getLogger("agentflow.ats_exporter")

try:
    import typst as _typst_mod
except Exception:  # pragma: no cover - fallback handled cleanly via ReportLab
    _typst_mod = None


@dataclass
class NormalizedResumeDoc:
    candidate_name: str
    contact_line: str
    target_role: str
    summary: str
    emphasized_skills: List[str]
    other_skills: List[str]
    experiences: List[Dict[str, Any]]
    education: List[Dict[str, Any]]
    raw_lines: List[str]


def _escape_typst(text: str) -> str:
    """Escape Typst special markup characters safely so raw resume text never breaks compilation."""
    if not text:
        return ""
    replacements = [
        ("\\", "\\\\"),
        ("#", "\\#"),
        ("$", "\\$"),
        ("*", "\\*"),
        ("_", "\\_"),
        ("`", "\\`"),
        ("@", "\\@"),
        ("<", "\\<"),
        (">", "\\>"),
        ("[", "\\["),
        ("]", "\\]"),
    ]
    out = str(text)
    for src, dst in replacements:
        out = out.replace(src, dst)
    return out


def _escape_rl(text: str) -> str:
    """Escape XML entities for ReportLab Paragraph markup."""
    return (
        str(text or "")
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def _extract_contact_from_markdown(markdown_text: str) -> str:
    lines = [ln.strip() for ln in (markdown_text or "").splitlines() if ln.strip()]
    for ln in lines[:6]:
        if ln.startswith("#"):
            continue
        if "@" in ln or "|" in ln or re.search(r"\d{3}[\s.-]?\d{4}", ln):
            return ln
    return ""


def _parse_markdown_fallback_sections(markdown_text: str) -> Tuple[str, List[str]]:
    """Extract clean plain lines when tailored_resume only provides Markdown text."""
    lines = []
    for raw in (markdown_text or "").splitlines():
        clean = raw.strip()
        if not clean:
            continue
        lines.append(clean)
    return "", lines


def normalize_resume_payload(
    tailored_resume: Dict[str, Any],
    *,
    job_title: str = "",
    company: str = "",
    candidate_profile: Optional[Dict[str, Any]] = None,
) -> NormalizedResumeDoc:
    """Normalize structured or markdown TailoredResume dicts into an ATS-safe layout model."""
    resume = tailored_resume or {}
    profile = candidate_profile or {}
    md_text = str(resume.get("full_markdown_text") or "")

    candidate_name = str(
        resume.get("candidate_name")
        or profile.get("full_name")
        or "Candidate Resume"
    ).strip()
    if candidate_name == "Candidate Resume" and md_text:
        for ln in md_text.splitlines():
            if ln.strip().startswith("# "):
                candidate_name = ln.strip().lstrip("#").strip() or candidate_name
                break

    contact_parts: List[str] = []
    for field in ("email", "phone", "primary_location"):
        val = resume.get(field) or profile.get(field)
        if val and str(val).strip():
            contact_parts.append(str(val).strip())
    contact_line = " | ".join(contact_parts) if contact_parts else _extract_contact_from_markdown(md_text)

    target_role = str(resume.get("job_title") or job_title or "").strip()
    target_org = str(resume.get("organization") or company or "").strip()
    if target_role and target_org and target_org not in target_role:
        role_banner = f"{target_role} — {target_org}"
    else:
        role_banner = target_role or target_org

    summary = str(resume.get("professional_summary") or resume.get("summary") or "").strip()
    emphasized = [str(s).strip() for s in (resume.get("emphasized_skills") or []) if str(s).strip()]
    other = [str(s).strip() for s in (resume.get("other_skills") or []) if str(s).strip()]
    experiences = [e for e in (resume.get("experience_entries") or []) if isinstance(e, dict)]
    education = [e for e in (resume.get("education_entries") or []) if isinstance(e, dict)]

    raw_lines: List[str] = []
    if not summary and not experiences and not emphasized and md_text:
        _, raw_lines = _parse_markdown_fallback_sections(md_text)

    return NormalizedResumeDoc(
        candidate_name=candidate_name,
        contact_line=contact_line,
        target_role=role_banner,
        summary=summary,
        emphasized_skills=emphasized,
        other_skills=other,
        experiences=experiences,
        education=education,
        raw_lines=raw_lines,
    )


class ATSResumeExporter:
    """
    Open-source single-column ATS-safe PDF & DOCX exporter.

    Layout rules enforced across Typst, ReportLab, and python-docx:
      - Strict single-column reading order (zero multi-column tables/sidebars).
      - Body-placed contact info (never hidden inside PDF/Word header/footer traps).
      - Standard section headings recognized by Workday, Greenhouse, Lever, and iCIMS.
      - Built-in round-trip ATS parser check using pypdf + OOXML extraction.
    """

    @staticmethod
    def build_typst_resume_source(doc: NormalizedResumeDoc) -> str:
        """Build clean single-column Typst markup for a tailored resume."""
        lines: List[str] = [
            '#set page(paper: "us-letter", margin: (x: 0.65in, y: 0.55in))',
            '#set text(font: ("Liberation Sans", "Helvetica", "Arial"), size: 10pt, fill: rgb("#111827"))',
            "#set par(leading: 0.55em, spacing: 0.55em)",
            "#set list(indent: 1em, body-indent: 0.5em)",
            "",
            f'#text(size: 17pt, weight: "bold")[{_escape_typst(doc.candidate_name)}]',
            "",
        ]
        if doc.contact_line:
            lines.append(
                f'#text(size: 9.5pt, fill: rgb("#374151"))[{_escape_typst(doc.contact_line)}]'
            )
            lines.append("")
        if doc.target_role:
            lines.append(
                f'#text(size: 10pt, style: "italic", fill: rgb("#1F2937"))[Target Role: {_escape_typst(doc.target_role)}]'
            )
            lines.append("")

        lines.append('#line(length: 100%, stroke: 0.6pt + rgb("#9CA3AF"))')
        lines.append("")

        def add_heading(title: str) -> None:
            lines.append("#v(4pt)")
            lines.append(f'#text(size: 11pt, weight: "bold")[{_escape_typst(title.upper())}]')
            lines.append('#line(length: 100%, stroke: 0.4pt + rgb("#D1D5DB"))')

        if doc.summary:
            add_heading("Professional Summary")
            lines.append(_escape_typst(doc.summary))
            lines.append("")

        if doc.emphasized_skills or doc.other_skills:
            add_heading("Core Competencies & Skills")
            if doc.emphasized_skills:
                lines.append(
                    f'*Targeted Skills:* {_escape_typst(", ".join(doc.emphasized_skills))}'
                )
                lines.append("")
            if doc.other_skills:
                lines.append(
                    f'*Additional Skills:* {_escape_typst(", ".join(doc.other_skills))}'
                )
                lines.append("")

        if doc.experiences:
            add_heading("Professional Experience")
            for exp in doc.experiences:
                title = str(exp.get("title") or "").strip()
                company = str(exp.get("company") or "").strip()
                location = str(exp.get("location") or "").strip()
                start_d = str(exp.get("start_date") or "").strip()
                end_d = str(exp.get("end_date") or ("Present" if exp.get("is_current") else "")).strip()
                date_str = f"{start_d} - {end_d}".strip(" -")
                header = f"{title} | {company}" if title and company else (title or company)
                if location:
                    header = f"{header} ({location})"
                lines.append(f"*{_escape_typst(header)}*")
                if date_str:
                    lines.append(f" \\ _({_escape_typst(date_str)})_")
                lines.append("")
                for h in exp.get("highlights") or []:
                    clean_h = str(h).strip()
                    if clean_h:
                        lines.append(f"- {_escape_typst(clean_h)}")
                lines.append("")

        if doc.education:
            add_heading("Education")
            for edu in doc.education:
                degree = str(edu.get("degree") or "").strip()
                field = str(edu.get("field_of_study") or "").strip()
                inst = str(edu.get("institution") or "").strip()
                grad = str(edu.get("graduation_year") or "").strip()
                parts = [degree]
                if field:
                    parts.append(f"in {field}")
                if inst:
                    parts.append(f"— {inst}")
                if grad:
                    parts.append(f"({grad})")
                line_text = " ".join(p for p in parts if p).strip()
                if line_text:
                    lines.append(f"- {_escape_typst(line_text)}")
            lines.append("")

        if doc.raw_lines:
            add_heading("Tailored Resume Content")
            for ln in doc.raw_lines:
                if ln.startswith("### "):
                    lines.append(f"*{_escape_typst(ln[4:].strip())}*")
                elif ln.startswith("## "):
                    lines.append(f"*{_escape_typst(ln[3:].strip())}*")
                elif ln.startswith("# "):
                    lines.append(f"*{_escape_typst(ln[2:].strip())}*")
                elif ln.startswith("- ") or ln.startswith("* "):
                    lines.append(f"- {_escape_typst(ln[2:].strip())}")
                else:
                    lines.append(_escape_typst(ln))
                lines.append("")

        return "\n".join(lines)

    @staticmethod
    def build_typst_cover_letter_source(
        *,
        candidate_name: str,
        contact_line: str,
        job_title: str,
        company: str,
        salutation: str,
        paragraphs: List[str],
    ) -> str:
        lines: List[str] = [
            '#set page(paper: "us-letter", margin: (x: 0.75in, y: 0.75in))',
            '#set text(font: ("Liberation Sans", "Helvetica", "Arial"), size: 10.5pt, fill: rgb("#111827"))',
            "#set par(leading: 0.65em, spacing: 0.85em)",
            "",
            f'#text(size: 15pt, weight: "bold")[{_escape_typst(candidate_name)}]',
            "",
        ]
        if contact_line:
            lines.append(
                f'#text(size: 9.5pt, fill: rgb("#374151"))[{_escape_typst(contact_line)}]'
            )
            lines.append("")
        if job_title or company:
            lines.append(
                f'#text(size: 10pt, fill: rgb("#4B5563"))[Re: {_escape_typst(job_title)} at {_escape_typst(company)}]'
            )
            lines.append("")
        lines.append('#line(length: 100%, stroke: 0.5pt + rgb("#D1D5DB"))')
        lines.append("")
        lines.append(_escape_typst(salutation or f"Dear {company or 'Hiring'} Team,"))
        lines.append("")
        for p in paragraphs:
            if p.strip():
                lines.append(_escape_typst(p.strip()))
                lines.append("")
        lines.append("Sincerely,")
        lines.append("")
        lines.append(f"*{_escape_typst(candidate_name)}*")
        return "\n".join(lines)

    @classmethod
    def _compile_typst(cls, source: str) -> Optional[bytes]:
        if _typst_mod is None:
            return None
        try:
            compiled = _typst_mod.compile(source.encode("utf-8"))
            if isinstance(compiled, (bytes, bytearray)) and bytes(compiled).startswith(b"%PDF-"):
                return bytes(compiled)
        except Exception as exc:
            logger.warning("Typst compilation fallback to ReportLab (%s).", type(exc).__name__)
        return None

    @staticmethod
    def _render_resume_reportlab(doc: NormalizedResumeDoc) -> bytes:
        """Pure-Python single-column ReportLab fallback for environments without Typst."""
        buf = io.BytesIO()
        pdf = SimpleDocTemplate(
            buf,
            pagesize=letter,
            leftMargin=0.65 * inch,
            rightMargin=0.65 * inch,
            topMargin=0.55 * inch,
            bottomMargin=0.55 * inch,
            title=f"{doc.candidate_name} Resume",
        )
        base = getSampleStyleSheet()
        title_style = ParagraphStyle(
            "ATSName", parent=base["Heading1"], fontName="Helvetica-Bold", fontSize=16, spaceAfter=4
        )
        contact_style = ParagraphStyle(
            "ATSContact", parent=base["Normal"], fontName="Helvetica", fontSize=9.5, spaceAfter=4
        )
        section_style = ParagraphStyle(
            "ATSSection",
            parent=base["Heading2"],
            fontName="Helvetica-Bold",
            fontSize=11,
            spaceBefore=10,
            spaceAfter=4,
        )
        body_style = ParagraphStyle(
            "ATSBody", parent=base["Normal"], fontName="Helvetica", fontSize=10, leading=13, spaceAfter=4
        )
        bullet_style = ParagraphStyle(
            "ATSBullet",
            parent=body_style,
            leftIndent=14,
            bulletIndent=6,
            spaceAfter=2,
        )

        story: List[Any] = [Paragraph(_escape_rl(doc.candidate_name), title_style)]
        if doc.contact_line:
            story.append(Paragraph(_escape_rl(doc.contact_line), contact_style))
        if doc.target_role:
            story.append(Paragraph(f"<i>Target Role: {_escape_rl(doc.target_role)}</i>", contact_style))
        story.append(Spacer(1, 6))

        if doc.summary:
            story.append(Paragraph("PROFESSIONAL SUMMARY", section_style))
            story.append(Paragraph(_escape_rl(doc.summary), body_style))

        if doc.emphasized_skills or doc.other_skills:
            story.append(Paragraph("CORE COMPETENCIES & SKILLS", section_style))
            if doc.emphasized_skills:
                story.append(
                    Paragraph(
                        f"<b>Targeted Skills:</b> {_escape_rl(', '.join(doc.emphasized_skills))}",
                        body_style,
                    )
                )
            if doc.other_skills:
                story.append(
                    Paragraph(
                        f"<b>Additional Skills:</b> {_escape_rl(', '.join(doc.other_skills))}",
                        body_style,
                    )
                )

        if doc.experiences:
            story.append(Paragraph("PROFESSIONAL EXPERIENCE", section_style))
            for exp in doc.experiences:
                title = str(exp.get("title") or "").strip()
                company = str(exp.get("company") or "").strip()
                start_d = str(exp.get("start_date") or "").strip()
                end_d = str(exp.get("end_date") or ("Present" if exp.get("is_current") else "")).strip()
                date_str = f"{start_d} - {end_d}".strip(" -")
                header = f"{title} | {company}" if title and company else (title or company)
                if date_str:
                    header = f"{header} ({date_str})"
                story.append(Paragraph(f"<b>{_escape_rl(header)}</b>", body_style))
                for h in exp.get("highlights") or []:
                    clean_h = str(h).strip()
                    if clean_h:
                        story.append(Paragraph(f"&bull; {_escape_rl(clean_h)}", bullet_style))

        if doc.education:
            story.append(Paragraph("EDUCATION", section_style))
            for edu in doc.education:
                line_text = " — ".join(
                    p for p in [
                        str(edu.get("degree") or "").strip(),
                        str(edu.get("field_of_study") or "").strip(),
                        str(edu.get("institution") or "").strip(),
                        str(edu.get("graduation_year") or "").strip(),
                    ] if p
                )
                if line_text:
                    story.append(Paragraph(f"&bull; {_escape_rl(line_text)}", bullet_style))

        if doc.raw_lines:
            story.append(Paragraph("TAILORED RESUME CONTENT", section_style))
            for ln in doc.raw_lines:
                clean = ln.lstrip("#").lstrip("-").lstrip("*").strip()
                if clean:
                    story.append(Paragraph(_escape_rl(clean), body_style))

        pdf.build(story)
        return buf.getvalue()

    @staticmethod
    def _render_cover_letter_reportlab(
        *,
        candidate_name: str,
        contact_line: str,
        job_title: str,
        company: str,
        salutation: str,
        paragraphs: List[str],
    ) -> bytes:
        buf = io.BytesIO()
        pdf = SimpleDocTemplate(
            buf,
            pagesize=letter,
            leftMargin=0.75 * inch,
            rightMargin=0.75 * inch,
            topMargin=0.75 * inch,
            bottomMargin=0.75 * inch,
            title=f"{candidate_name} Cover Letter",
        )
        base = getSampleStyleSheet()
        title_style = ParagraphStyle(
            "CLName", parent=base["Heading1"], fontName="Helvetica-Bold", fontSize=15, spaceAfter=4
        )
        body_style = ParagraphStyle(
            "CLBody", parent=base["Normal"], fontName="Helvetica", fontSize=10.5, leading=14, spaceAfter=8
        )
        story: List[Any] = [Paragraph(_escape_rl(candidate_name), title_style)]
        if contact_line:
            story.append(Paragraph(_escape_rl(contact_line), body_style))
        if job_title or company:
            story.append(
                Paragraph(f"Re: {_escape_rl(job_title)} at {_escape_rl(company)}", body_style)
            )
        story.append(Paragraph(_escape_rl(salutation or f"Dear {company or 'Hiring'} Team,"), body_style))
        for p in paragraphs:
            if p.strip():
                story.append(Paragraph(_escape_rl(p.strip()), body_style))
        story.append(Paragraph("Sincerely,", body_style))
        story.append(Paragraph(f"<b>{_escape_rl(candidate_name)}</b>", body_style))
        pdf.build(story)
        return buf.getvalue()

    @classmethod
    def export_resume_pdf(
        cls,
        tailored_resume: Dict[str, Any],
        *,
        job_title: str = "",
        company: str = "",
        candidate_profile: Optional[Dict[str, Any]] = None,
        prefer_typst: bool = True,
    ) -> Tuple[bytes, str]:
        """Export single-column ATS-safe resume PDF via Typst (or ReportLab fallback)."""
        doc = normalize_resume_payload(
            tailored_resume,
            job_title=job_title,
            company=company,
            candidate_profile=candidate_profile,
        )
        if prefer_typst:
            typst_src = cls.build_typst_resume_source(doc)
            compiled = cls._compile_typst(typst_src)
            if compiled:
                return compiled, "typst"
        return cls._render_resume_reportlab(doc), "reportlab"

    @classmethod
    def export_resume_docx(
        cls,
        tailored_resume: Dict[str, Any],
        *,
        job_title: str = "",
        company: str = "",
        candidate_profile: Optional[Dict[str, Any]] = None,
    ) -> bytes:
        """Export clean single-column OOXML .docx resume using python-docx."""
        doc_model = normalize_resume_payload(
            tailored_resume,
            job_title=job_title,
            company=company,
            candidate_profile=candidate_profile,
        )
        document = Document()
        for section in document.sections:
            section.top_margin = Inches(0.6)
            section.bottom_margin = Inches(0.6)
            section.left_margin = Inches(0.65)
            section.right_margin = Inches(0.65)

        normal_style = document.styles["Normal"]
        normal_style.font.name = "Calibri"
        normal_style.font.size = Pt(10.5)

        name_p = document.add_paragraph()
        name_p.paragraph_format.space_after = Pt(2)
        name_run = name_p.add_run(doc_model.candidate_name)
        name_run.bold = True
        name_run.font.size = Pt(16)
        name_run.font.color.rgb = RGBColor(0x11, 0x18, 0x27)

        if doc_model.contact_line:
            c_p = document.add_paragraph(doc_model.contact_line)
            c_p.paragraph_format.space_after = Pt(2)
        if doc_model.target_role:
            t_p = document.add_paragraph()
            t_p.paragraph_format.space_after = Pt(6)
            t_run = t_p.add_run(f"Target Role: {doc_model.target_role}")
            t_run.italic = True

        def add_section_heading(label: str) -> None:
            h = document.add_heading(label.upper(), level=2)
            h.paragraph_format.space_before = Pt(8)
            h.paragraph_format.space_after = Pt(3)

        if doc_model.summary:
            add_section_heading("Professional Summary")
            document.add_paragraph(doc_model.summary)

        if doc_model.emphasized_skills or doc_model.other_skills:
            add_section_heading("Core Competencies & Skills")
            if doc_model.emphasized_skills:
                p = document.add_paragraph()
                r_lbl = p.add_run("Targeted Skills: ")
                r_lbl.bold = True
                p.add_run(", ".join(doc_model.emphasized_skills))
            if doc_model.other_skills:
                p = document.add_paragraph()
                r_lbl = p.add_run("Additional Skills: ")
                r_lbl.bold = True
                p.add_run(", ".join(doc_model.other_skills))

        if doc_model.experiences:
            add_section_heading("Professional Experience")
            for exp in doc_model.experiences:
                title = str(exp.get("title") or "").strip()
                comp = str(exp.get("company") or "").strip()
                start_d = str(exp.get("start_date") or "").strip()
                end_d = str(exp.get("end_date") or ("Present" if exp.get("is_current") else "")).strip()
                date_str = f"{start_d} - {end_d}".strip(" -")
                header = f"{title} | {comp}" if title and comp else (title or comp)
                if date_str:
                    header = f"{header} ({date_str})"
                exp_p = document.add_paragraph()
                exp_p.paragraph_format.space_after = Pt(2)
                exp_run = exp_p.add_run(header)
                exp_run.bold = True
                for h in exp.get("highlights") or []:
                    clean_h = str(h).strip()
                    if clean_h:
                        document.add_paragraph(clean_h, style="List Bullet")

        if doc_model.education:
            add_section_heading("Education")
            for edu in doc_model.education:
                parts = [
                    str(edu.get("degree") or "").strip(),
                    f"in {edu['field_of_study']}" if edu.get("field_of_study") else "",
                    f"— {edu['institution']}" if edu.get("institution") else "",
                    f"({edu['graduation_year']})" if edu.get("graduation_year") else "",
                ]
                line_text = " ".join(p for p in parts if p).strip()
                if line_text:
                    document.add_paragraph(line_text, style="List Bullet")

        if doc_model.raw_lines:
            add_section_heading("Tailored Resume Content")
            for ln in doc_model.raw_lines:
                clean = ln.lstrip("#").strip()
                if clean.startswith("- ") or clean.startswith("* "):
                    document.add_paragraph(clean[2:].strip(), style="List Bullet")
                elif clean:
                    document.add_paragraph(clean)

        out = io.BytesIO()
        document.save(out)
        return out.getvalue()

    @classmethod
    def export_cover_letter_pdf(
        cls,
        cover_letter: Optional[Dict[str, Any]],
        *,
        candidate_name: str = "Candidate",
        contact_line: str = "",
        job_title: str = "",
        company: str = "",
        prefer_typst: bool = True,
    ) -> Tuple[bytes, str]:
        cl = cover_letter or {}
        name = str(cl.get("candidate_name") or candidate_name or "Candidate").strip()
        role = str(cl.get("job_title") or job_title or "").strip()
        org = str(cl.get("organization") or company or "").strip()
        salutation = str(cl.get("salutation") or f"Dear {org or 'Hiring'} Team,").strip()
        paragraphs = [
            str(p.get("text", "")).strip()
            for p in (cl.get("paragraphs") or [])
            if isinstance(p, dict) and str(p.get("text", "")).strip()
        ]
        if not paragraphs and cl.get("full_text"):
            paragraphs = [p.strip() for p in str(cl["full_text"]).split("\n\n") if p.strip()]
        if not paragraphs:
            paragraphs = [f"I am excited to apply for the {role or 'open'} role at {org or 'your team'}."]

        if prefer_typst:
            typst_src = cls.build_typst_cover_letter_source(
                candidate_name=name,
                contact_line=contact_line,
                job_title=role,
                company=org,
                salutation=salutation,
                paragraphs=paragraphs,
            )
            compiled = cls._compile_typst(typst_src)
            if compiled:
                return compiled, "typst"

        return (
            cls._render_cover_letter_reportlab(
                candidate_name=name,
                contact_line=contact_line,
                job_title=role,
                company=org,
                salutation=salutation,
                paragraphs=paragraphs,
            ),
            "reportlab",
        )

    @classmethod
    def export_cover_letter_docx(
        cls,
        cover_letter: Optional[Dict[str, Any]],
        *,
        candidate_name: str = "Candidate",
        contact_line: str = "",
        job_title: str = "",
        company: str = "",
    ) -> bytes:
        cl = cover_letter or {}
        name = str(cl.get("candidate_name") or candidate_name or "Candidate").strip()
        role = str(cl.get("job_title") or job_title or "").strip()
        org = str(cl.get("organization") or company or "").strip()
        salutation = str(cl.get("salutation") or f"Dear {org or 'Hiring'} Team,").strip()
        paragraphs = [
            str(p.get("text", "")).strip()
            for p in (cl.get("paragraphs") or [])
            if isinstance(p, dict) and str(p.get("text", "")).strip()
        ]
        if not paragraphs and cl.get("full_text"):
            paragraphs = [p.strip() for p in str(cl["full_text"]).split("\n\n") if p.strip()]
        if not paragraphs:
            paragraphs = [f"I am excited to apply for the {role or 'open'} role at {org or 'your team'}."]

        document = Document()
        normal_style = document.styles["Normal"]
        normal_style.font.name = "Calibri"
        normal_style.font.size = Pt(11)

        title_p = document.add_paragraph()
        r = title_p.add_run(name)
        r.bold = True
        r.font.size = Pt(15)
        if contact_line:
            document.add_paragraph(contact_line)
        if role or org:
            document.add_paragraph(f"Re: {role} at {org}")
        document.add_paragraph(salutation)
        for p in paragraphs:
            document.add_paragraph(p)
        document.add_paragraph("Sincerely,")
        sig = document.add_paragraph()
        sig.add_run(name).bold = True

        out = io.BytesIO()
        document.save(out)
        return out.getvalue()

    @staticmethod
    def verify_ats_parseability(
        *,
        pdf_bytes: bytes,
        docx_bytes: bytes,
        candidate_name: str = "",
    ) -> Dict[str, Any]:
        """
        Round-trip verify generated PDF & DOCX using real text extractors (`pypdf` + OOXML),
        ensuring clean selectable single-column text for ATS systems.
        """
        pdf_text = ""
        try:
            reader = PdfReader(io.BytesIO(pdf_bytes))
            pdf_text = "\n".join((page.extract_text() or "") for page in reader.pages).strip()
        except Exception as exc:
            logger.warning("ATS PDF round-trip extraction warning (%s).", type(exc).__name__)

        docx_text = ResumeExtractorService.extract_text_from_docx(docx_bytes)

        warnings: List[str] = []
        if len(pdf_text) < 20:
            warnings.append("PDF extracted text is unexpectedly short.")
        if len(docx_text) < 20:
            warnings.append("DOCX extracted text is unexpectedly short.")
        if candidate_name:
            name_token = candidate_name.split()[0].lower()
            if name_token and name_token not in pdf_text.lower():
                warnings.append("Candidate name was not detected in extracted PDF text.")
            if name_token and name_token not in docx_text.lower():
                warnings.append("Candidate name was not detected in extracted DOCX text.")

        detected_sections = [
            sec
            for sec in ("Summary", "Skills", "Experience", "Education", "Target Role")
            if sec.lower() in pdf_text.lower() or sec.lower() in docx_text.lower()
        ]

        return {
            "ats_safe_single_column": len(warnings) == 0,
            "pdf_parseable": len(pdf_text) >= 20,
            "docx_parseable": len(docx_text) >= 20,
            "pdf_size_bytes": len(pdf_bytes),
            "docx_size_bytes": len(docx_bytes),
            "pdf_word_count": len(pdf_text.split()),
            "docx_word_count": len(docx_text.split()),
            "detected_sections": detected_sections,
            "warnings": warnings,
            "pdf_extracted_preview": pdf_text[:1500],
            "docx_extracted_preview": docx_text[:1500],
        }
