# File intelligence and file management (0.3)

## Authorized folders
You add folders in **Files → Authorize a folder** (absolute path, read-only or read-write, "cloud AI may read").
Only the owner can do this (authenticated UI with CSRF); no model tool can add or widen access.

Refused as folders: drive/filesystem roots, your home folder itself, system folders (Windows, Program Files,
ProgramData, AppData — except the Temp subtree; `/etc`, `/usr`, … on Linux), JARVIS's own data folder.
Two managed folders exist automatically: `uploads` (dashboard uploads) and `jarvis-output`.

Tools address files as **virtual paths** `<label>/<relative path>` (e.g. `uni/Semester5/Datenbanken.pdf`).
The path guard (`app/permissions/paths.py`) rejects `..`, `:` (alternate data streams), Windows device names
(`CON`, `NUL`, `COM1`…), UNC/device prefixes, control characters and `~`, resolves symbolic links and junctions with
`realpath` and refuses anything that ends up outside the folder. Directory walks never follow links that leave the
folder. **Protected names** are refused even inside authorized folders: `.env`, `.ssh`, `.aws`, `*.pem`, `*.key`,
`id_rsa*`, `*.kdbx`, browser profile files (`Login Data`, `Cookies`, `logins.json`, `key4.db`), registry hives,
`secrets.json`, `*.tfstate`, … The most specific authorized folder decides the access level (a read-only sub-folder
inside a read-write folder stays read-only).

## Pipeline
```mermaid
flowchart LR
  F["file in authorized folder"] --> S{"size ≤ JARVIS_FILE_MAX_MB?"}
  S -- no --> M["metadata only"]
  S -- yes --> H["SHA-256"] --> C{"changed since last index?"}
  C -- no --> K["keep"]
  C -- yes --> X["extract (pages/slides/sheets/lines, tables, outline)"]
  X --> O{"scanned / image?"} -- yes --> OCR["Tesseract or Windows OCR"]
  X --> CH["chunks ~1200 chars + page refs"]
  OCR --> CH
  CH --> FTS["FTS5 terms (folded, Arabic stems)"]
  CH --> EMB["local hashing embedding (2048-d, sparse)"]
  X --> INJ["instruction-like text flagged"]
```
- Formats: PDF (pypdf), DOCX (python-docx), XLSX (openpyxl, read-only, values only, no macros), PPTX (python-pptx,
  incl. notes and tables), TXT/LOG/INI/TOML, Markdown (headings, tables), CSV/TSV (sniffed dialect), JSON, XML (stdlib,
  no entity expansion), YAML (`safe_load`), HTML (hidden elements dropped), source code (Python AST outline;
  regex outlines for Java/JS/TS/SQL), PNG/JPEG (OCR, EXIF date, GPS presence flag only).
- Limits: 1000 PDF pages, 30 OCR pages, 5000 rows × 60 columns per sheet, 2 M characters, 60 MP images.
- Change detection: size + mtime first, SHA-256 second (touch-only changes are cheap); deleted files leave the index
  after a complete walk; skipped tool folders: `.git`, `node_modules`, virtualenvs, `__pycache__`, `dist`, `build`, …
- Search: name/extension (SQL), content (FTS5 bm25), character similarity (cosine over local hashing vectors: word
  forms, not meaning), optional dense multilingual vectors (not verified - EMBEDDINGS.md), fused in `auto`.
- Answers: `ask_documents` returns only the top passages within `JARVIS_DOC_CONTEXT_MAX_CHARS` (default 6000) with
  references `file (page N)`; `summarize_document` is a local extractive summary with page numbers, key terms,
  deadlines and definitions; `study_material` adds exercises and learning objectives; `compare_documents` reports
  similarity, shared/unique terms, sections and a diff excerpt; `extract_tables` returns table rows (PDF/text tables
  are heuristic and marked so).
- Cloud boundary: if the active provider is a cloud model and the folder is not marked "cloud AI may read", content
  fields are replaced by `content_withheld`. All outbound tool results pass secret redaction.

## Project intelligence
`analyze_project` (tree, languages, line counts, manifests: pyproject/requirements/package.json/pom/gradle, entry
points, tests, docs, CI), `find_code_issues` (bare/silent except, mutable defaults, `== None`, `is` with literals,
`eval`/`exec`, `shell=True`, TLS verification off, wildcard/unused imports, long functions, TODOs, hard-coded
secrets — values never echoed), `documentation_gaps` (README/LICENSE, docstring coverage), `explain_code`.

## File management
| Operation | Tool | Default behaviour |
|---|---|---|
| create folder / text file | `create_folder`, `write_text_file` | FILE_WRITE (ask); new files only — overwrite always asks and keeps a backup |
| copy / move / rename | `copy_file`, `move_file`, `rename_file` | FILE_WRITE; verified by SHA-256; journaled with undo |
| delete | `trash_files` | always asks; OS recycle bin (send2trash), never permanent |
| duplicates | `find_duplicates` | read-only; size then SHA-256 |
| organize | `propose_organization` (read-only) → `organize_folder` | the approval shows every planned operation; executed only if the plan is unchanged |
| undo | `undo_file_batch` or **Files → File operations → Undo** | moves back, removes created copies (if unchanged), restores overwritten files from `data/backups` |
| archives | `create_zip`, `inspect_archive`, `extract_archive` | extraction never overwrites; refuses traversal, absolute paths, links, devices, > 10 000 entries, > 1 GiB, ratio > 200 |
| documents | `generate_document`, `create_report`, `create_project_report`, `create_research_report` | PDF (fpdf2 + HarfBuzz shaping for Arabic), DOCX (RTL paragraphs), CSV (UTF-8 BOM, formula-injection safe), Markdown; re-opened to verify |
| metadata | `file_info` | size, dates, type, SHA-256 |

Every write re-validates the path immediately before touching the disk, creates files exclusively (`open(..., "xb")`)
and replaces atomically, so a link planted after the check is not followed.

## 0.7.0: editing documents (`edit_document`)
- Exact find/replace edits (up to 50, optional count) in text, Markdown, CSV/TSV, JSON/YAML/XML/HTML and source
  code, and in Word `.docx` paragraphs and table cells.
- Always a confirmation with a preview: a unified diff (text) or before/after paragraphs (Word).
- Originals are kept: text files are overwritten only after a backup copy (restore with *Undo*), or written with
  `save_as` to a new file; Word files are always written to a new file (`<name> (edited).docx`).
- If the file changed between the preview and the approval, nothing is written (`document_changed_since_preview`).
- Only authorized folders with write access; executables and other formats are refused. PDF, XLSX and PPTX remain
  read-only (generate a new document instead).
- Unchanged since 0.3/0.4 and still covered by their tests: PDF/DOCX/XLSX/PPTX/TXT/CSV/Markdown/images/code
  extraction, local OCR (Tesseract), comparison, summaries, hybrid semantic search with page/section references,
  incremental indexing (size/mtime + SHA-256) and resource limits (file count, size, extraction in a memory-limited
  child process).
