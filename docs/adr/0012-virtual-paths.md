# ADR 0012 — Virtual paths for files

Status: accepted (2026-12-10)

## Decision
Models, the UI and tool results address files as `<folder label>/<relative path>` (e.g. `uni/Statistik/a.pdf`),
never as absolute host paths. Only the path guard maps virtual to real paths, after authorization checks; tool
results report virtual paths and citations (`label/file.pdf, p. 3`).

## Consequences
+ The model never sees or invents host paths; absolute paths, `..`, drive letters, UNC and `~` are rejected early.
+ The same citations work in German/Arabic replies and in generated reports.
− Labels must be unique; renaming a folder label changes citations in old conversations.
