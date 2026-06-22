# Build Log (Claude-owned)

One entry per meaningful run. Newest entries at the bottom.

---

## 2026-06-22 — initial scaffold

**Request:** Set up a new top-level project `cpg-sales-intelligence/` as the AIA
Engineer CPG sales-intelligence skeleton. Structure, docs, logging, config, CI
only — no application logic and no data.

**Files created:**

- `README.md`, `CLAUDE.md`, `.gitignore`, `requirements.txt`, `pyproject.toml`,
  `Dockerfile`
- `.github/workflows/ci.yml`
- Package folders under `code/`: `data_gen/`, `ingestion/`, `transform/`,
  `forecasting/`, `insights/`, `api/`, `ui/` (each with `__init__.py`), plus
  `code/tests/` (no `__init__.py` — pytest rootdir discovery)
- No `code/__init__.py` and no `code/tests/__init__.py` — the name `code`
  collides with the Python stdlib module of the same name when made into a
  package, so packages under `code/` are reached via `pythonpath = ["code"]`
- `code/tests/test_scaffold.py` (placeholder; asserts each package imports)
- `data/{raw,bronze,silver,gold}/.gitkeep`
- `docs/design/design-doc.md`
- `docs/adr/0001-stack-and-data-layer.md`
- `docs/adr/0002-data-model.md`
- `docs/adr/0003-intelligence-api-ui.md`
- `logs/activity_log.md` (header only; human-owned from here on)
- `logs/build_log.md` (this file)

**Test result:** `pytest` — `1 passed in 0.38s` (single placeholder test
asserting each `code/` package is importable from the configured `pythonpath`).

**Git commits (this run):**

- `dea599f` chore: scaffold project skeleton (packages, medallion data dirs, configs)
- `31797f5` ci: add GitHub Actions pipeline (install · lint · pytest · docker build)
- `5f86139` docs: add README, project CLAUDE.md, design doc, and ADRs
- (this entry committed in a follow-up `chore(logs):` commit — see `git log`)

**Notes:** No application code in this commit by design. Next runs will fill in
`data_gen/` first (synthetic CPG generator → `data/raw/`), then `ingestion/`
(raw → bronze), then conformed dims + facts in `transform/`.
