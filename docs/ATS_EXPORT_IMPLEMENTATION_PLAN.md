# Implementation Plan — ATS-Clean PDF & DOCX Export

## 1. Goal & Why It Matters
Real employer ATS portals (Workday, Greenhouse, Lever, iCIMS) require `.pdf` or `.docx` uploads rather than Markdown. Multi-column layouts, embedded tables, text boxes, or header/footer contact blocks frequently scramble text during automated parsing. This module produces **strict single-column, machine-selectable `.pdf` and `.docx` documents** from AgentFlow's grounded tailored resume & cover letter payloads, and verifies parseability via real PDF/DOCX text extractors before upload.

## 2. Open-Source Tech Stack
| Component | Library | Role |
|---|---|---|
| **Primary PDF Engine** | **Typst** (`typst` Python bindings) | Sub-second vector PDF layout with strict single-column typographic rules and UTF-8 selectable text |
| **Fallback PDF Engine** | **ReportLab** (`reportlab`) | Pure-Python single-column vector PDF generator when Typst native binary is unavailable or restricted |
| **DOCX Engine** | **`python-docx`** | Standard OOXML `.docx` generation with semantic headings (`Heading 1`/`2`), normal paragraphs, and clean bullets |
| **ATS Parse Verifier** | **`pypdf`** + `ResumeExtractorService.extract_text_from_docx` | Extracts raw text back out of generated PDF and DOCX bytes to verify parser fidelity and candidate/section legibility |

## 3. ATS-Safety Formatting Guarantees
1. **Strict Single-Column Flow**: Zero tables, zero sidebars, zero floating frames.
2. **Body-Placed Contact Header**: Name, email, phone, and location are written inside the main body stream rather than Word/PDF header containers (which many ATS parsers skip).
3. **Standard Section Headings**: `Professional Summary`, `Core Competencies & Skills`, `Professional Experience`, `Education`.
4. **Zero-Fabrication Preservation**: Renders strictly from approved/generated `TailoredResume` and `CoverLetter` fields (`unsupported_claim_warnings` are kept in the manifest/UI rather than silently injected into the resume).

## 4. Architecture & Endpoints
- **`services/api/services/ats_exporter.py`**:
  - `ATSResumeExporter.export_resume_pdf(...)` -> `(bytes, engine_used)`
  - `ATSResumeExporter.export_resume_docx(...)` -> `bytes`
  - `ATSResumeExporter.export_cover_letter_pdf(...)` / `export_cover_letter_docx(...)`
  - `ATSResumeExporter.verify_ats_parseability(...)` -> `ATSParseReport` (`pdf_parseable`, `docx_parseable`, `pdf_extracted_preview`, `docx_extracted_preview`, `detected_sections`, `warnings`)
- **`services/api/routers/packages.py`**:
  - Updated `_build_package_zip_bytes`: includes `tailored_resume.pdf`, `tailored_resume.docx`, `tailored_resume.md`, `cover_letter.pdf`, `cover_letter.docx`, `cover_letter.txt`, `application_answers.json`, `outreach_emails.txt`, and `package_manifest.json` (with SHA-256 hashes + ATS verification summary).
  - `POST /api/v1/packages/export-document`: direct `.pdf` or `.docx` download for tailored resume or cover letter.
  - `GET /api/v1/packages/{package_id}/download`: user-scoped download of a persisted package's resume or cover letter as `.pdf`, `.docx`, or `.md`/`.txt`.
  - `POST /api/v1/packages/ats-preview`: generates PDF & DOCX in memory and returns live round-trip extracted text + ATS parseability checks.

## 5. Frontend Integration (`apps/web`)
- **`apps/web/src/lib/api.ts`**: Typed helpers `packagesApi.exportDocument(...)` and `packagesApi.atsPreview(...)`.
- **`apps/web/src/components/ApplicationPackagesView.tsx`**:
  - Direct **`Resume PDF`** and **`Resume DOCX`** buttons on every package card alongside **`Export Package (.zip)`**.
  - Inside **Open Interactive Workspace -> Resume Diffs**: live **ATS Export & Parse Check** card with PDF/DOCX download buttons (resume & cover letter) plus **"Inspect ATS Parser Output"** showing extracted PDF/DOCX text before portal upload.
