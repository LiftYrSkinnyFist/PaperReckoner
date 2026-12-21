# PaperReckoner

A local-first, domain-isolated past-paper engine for structured problem ingestion, 6D cognitive vectorization, and targeted exam-set synthesis.

---

## 1. Core Architecture and Five Iron Laws

1. **Zero-Bloat**: Minimal dependencies (`PyMuPDF`, `requests`, `PyYAML`). No frameworks, ORMs, or speculative scaffolding. Every script is single-purpose and idempotent.
2. **Subjectivity Boundary**: Immutable question content and static metadata live in `bank/*.md`. Dynamic user mastery, attempt logs, and pain weights live strictly in `user_state.sqlite`.
3. **Strict Domain Gating**: Every exam paper series (`caie_9702_p1`, `esat_physics`, etc.) is isolated under `domains/{domain}/` with its own `schema.json`, `bank/`, `assets/`, `sets/`, and `user_state.sqlite`. Cross-domain mixing is prohibited.
4. **Deterministic Split**: Figures, diagrams, graphs, and graphical options are cropped losslessly at 300 DPI directly from original PDF coordinates via `PyMuPDF`. Never redraw diagrams with AI/SVG/LaTeX. Every split pass must clear the automated Invariant Gate (`--lint`).
5. **Pure Academic Typography**: Clean Markdown with inline/display LaTeX math, HTML/Markdown tables, and crisp PNG assets. No decorative emojis, conversational filler, or unrequested AI solutions inside `bank/`.

---

## 2. Directory Structure

```text
PaperReckoner/
├── README.md
├── start.bat                  # One-click launcher for local Web UI (http://127.0.0.1:8702)
├── engine/
│   ├── download_raw.py        # Multi-mirror raw PDF downloader + manifest
│   ├── split_pdf.py           # Denoising, DeepSeek OCR, 300 DPI cropping, ER embedding, Invariant Gate
│   ├── batch_tagger.py        # Prefix-cached multimodal 6D anchor tagging + orthogonality gate
│   ├── matrix_engine.py       # Dual-mode retrieval, pain-field SQLite state, RapidOCR/dHash locator
│   ├── web_app.py             # FastAPI local UI + Playwright exam-grade A4 PDF exporter
│   └── static/                # Pure HTML/CSS/JS frontend + vendored KaTeX
└── domains/
    └── {domain}/              # e.g. caie_9702_p1
        ├── schema.json        # Format vocab, 6D rubrics, 8 benchmark anchors
        ├── exam_style.css     # Authentic A4 exam stylesheet (@page + @media print)
        ├── raw/               # Source qp/, ms/, er/, syllabus/, download_report.json
        ├── bank/              # Immutable Layer 1 + Layer 2 single-question Markdowns
        ├── assets/            # 300 DPI cropped PNG diagrams and graphical options
        ├── sets/              # Compiled practice/exam PDFs and answer keys
        ├── user_state.sqlite  # Layer 3 dynamic user pain field & attempt history
        └── _cache/            # Disposable intermediate artifacts:
            ├── denoised/      # Header/footer-stripped PDFs for OCR
            ├── ocr_raw/       # Retained raw OCR JSONs (prevents re-paying OCR API fees)
            ├── layout_profile.json
            ├── syllabus_tree.json
            └── split_lint_report.json
```

---

## 3. Single-Question Markdown and YAML Contract

Each file `domains/{domain}/bank/{id}.md` is the canonical, read-only unit of question state:

```yaml
---
id: 9702_s23_qp_12_q04
domain: caie_9702_p1
answer: C
syllabus:
- 1.4.2
format:
- diagram
- opt_graph
anchors:
  A03: 1.0
offset:
  pd: 0
  rs: 0
  ct: 0
  ss: 0
  pr: 0
  eu: 0
vec:
  pd: 1.5
  rs: 4.0
  ct: 3.0
  ss: 1.0
  pr: 1.0
  eu: 1.0
vec_ver: 1
locked: false
---
```

- **Layer 1 (Hard Anchors)**: `id`, `domain`, `answer`, `syllabus` (or `taxonomy`), and `format`.
- **Layer 2 (Static 6D Vector)**: `anchors` (1–3 weights summing to `1.0`), `offset` (integers in `[-2, 2]`), synthesized `vec` (clamped to `[1.0, 5.0]`), `vec_ver`, and optional `locked: true` to freeze manual edits.
- **Examiner's Report Section**: When available, verbatim examiner commentary is appended at the bottom of the `.md` file under `## Examiner's Report`. This section is **strictly stripped** during practice/exam PDF export and revealed only during marking and post-attempt review.
- **Layer 3 (Dynamic User Pain Field)**: Attempt outcomes, time-on-question, confidence flags, and topic/vector pain weights are stored exclusively in `user_state.sqlite`.

---

## 4. Generalized Dual-Track Taxonomy and Dual-Mode Retrieval

### Dual-Track Taxonomy (`taxonomy_source`)
- `"official_syllabus"`: For standardized examinations with published learning outcomes (e.g., CAIE 9702 Topics 1–11). Codes map directly to `syllabus_tree.json`.
- `"induced_archetypes"`: For olympiads or admissions tests lacking fine-grained syllabi (e.g., ESAT, BPhO). Uses a closed-set canonical problem taxonomy (e.g., `mechanics.coupled_wedge`).

### Multi-Topic Weighting
- `syllabus` / `taxonomy` is an ordered list: index `0` is the **primary** classification; indices `1+` are **secondary** couplings.
- **Retrieval**: Matches any member of the list.
- **Pain Aggregation**: Weights primary `1.0` and each secondary `0.5` when updating topic mastery in `user_state.sqlite`.

### Dual-Mode Vector Space
Every domain defines 6 orthogonal axes (`1.0–5.0`):
- **2 Universal Resistance Axes**: `depth` (procedural/derivation chain length) and `trap` (conceptual misconception/pitfall intensity) — in `caie_9702_p1` (`vec_ver: 1`), `pd` and `ct`.
- **4 Domain-Transferable Solving-Action Primitives**: Representation, scaling, uncertainty, and synthesis primitives tailored to the subject (in `caie_9702_p1`: `rs`, `ss`, `pr`, `eu`).

This supports two complementary retrieval modes:
- **Mode 1 (Topic / Archetype Drilldown)**: Filter by `syllabus`/`taxonomy` node and order by `vec` difficulty or user pain.
- **Mode 2 (Cross-Topic Cognitive Muscle)**: Retrieve nearest neighbors in 6D `vec` space across all topics to train specific cognitive skills (e.g., high `rs` + `ct` or symbolic `pr` scaling).

---

## 5. CLI Quick Reference

```bash
# 1. Download raw QP, MS, ER, and Syllabus PDFs
python engine/download_raw.py
python engine/download_raw.py --backfill

# 2. Split PDFs, crop 300 DPI figures, embed ER, and run Invariant Gate
python engine/split_pdf.py --papers 9702_s23_qp_12 9702_w23_qp_12
python engine/split_pdf.py --all --re-crop   # Re-crop using cached OCR (0 API calls)
python engine/split_pdf.py --lint            # Run Invariant Gate only

# 3. Tag questions into 6D vector space + validate orthogonality
python engine/batch_tagger.py --papers 9702_s23_qp_12 9702_w23_qp_12 --validate-orthogonality
python engine/batch_tagger.py --all --skip-tagged --validate-orthogonality

# 4. Local retrieval, pain field, and screenshot locator
python engine/matrix_engine.py --rebuild-index
python engine/matrix_engine.py --mode1 9702_s23_qp_12_q06 --syllabus 2.1
python engine/matrix_engine.py --mode2 9702_w23_qp_12_q24 --primitives-only
python engine/matrix_engine.py --locate path/to/screenshot.png
python engine/matrix_engine.py --pain-select

# 5. Launch local Web UI & PDF exporter (http://127.0.0.1:8702)
start.bat
python engine/web_app.py [--port 8702]
```

---

## 6. Co-Created Question Banks (Domain Protocol)

PaperReckoner supports zero-config sharing and importing of custom or co-created question banks via `engine/domain_inspector.py`.

### Importing a Pack (Zero-Config)

1. Drop any domain folder into `domains/<domain_id>/` (slug matching `^[a-z0-9][a-z0-9_-]{1,63}$`).
2. Click **Rescan** next to the domain selector in the Web UI (calls `POST /api/domains/rescan`).

PaperReckoner automatically builds `_cache/` (`index.json`, `locate.sqlite`, `domain_profile.json`), infers `grading_mode` (`mcq` / `structured` / `mixed`), discovers filter facets, and isolates user progress and notes under `user_data/<domain_id>/user_state.sqlite` so replacing a shared pack never overwrites personal data. Existing built-in domains with a legacy `domains/<domain_id>/user_state.sqlite` continue using that file unchanged.

### Pack Layout

- `bank/*.md` (**required**): one question per file, YAML frontmatter + optional Markdown/LaTeX body (Zero-Bloat: metadata and crop/stem references only).
- `DOMAIN.md` (optional): YAML frontmatter protocol declaration + Markdown pack README.
- `schema.json` (optional): official syllabus tree (auto-synthesized from dot-separated prefixes of `primary_syllabus` / `syllabus` / `tags` if omitted).
- `assets/` (optional): question, mark-scheme, and examiner-report image crops.
- `raw/` (optional): source PDFs for native vector PDF export.

Do **not** distribute `user_state.sqlite` or `_cache/` inside shared packs.

### Automatic Render and Export Priority

If `export.render_mode` is not set in `DOMAIN.md`, `domain_inspector.py` resolves `effective_render_mode` deterministically:

1. `vector_pdf` — `raw/` contains source PDFs and items carry bbox/page anchors (pure PyMuPDF vector export).
2. `image_crop` — items reference cropped images under `assets/` (or shared source crops).
3. `markdown` — pure Markdown + offline KaTeX rendering in `/practice` and A4 PDF export via offline headless Chromium (`marked` + `DOMPurify` + `KaTeX`).

### Minimal `DOMAIN.md` Protocol Reference

```yaml
---
domain_id: my_custom_pack
display_name: "My Custom Question Bank"
category: admissions_mcq          # e.g. mcq, structured, admissions_mcq
grading_mode: mcq                 # mcq | structured | mixed (auto-inferred if omitted)
export:
  render_mode: markdown           # optional override: vector_pdf | image_crop | markdown
source_sort:
  strategy: year_token
  year_direction: desc
  token_order: ["on", "mj", "fm"]
  group_by: year
facets:
  - key: difficulty
    label: Difficulty
    placement: primary            # primary (main controls) | more (default, inside More Filters)
    sort:
      strategy: explicit
      order: ["easy", "medium", "hard"]
  - key: marks
    label: Marks
    sort: numeric_asc
controls:
  show_question_number: false     # optional override (auto-inferred for structured domains)
  default_time_limit_min: 30      # optional default timer preset
overlays:                         # optional cross-domain virtual overlays
  - id: extra_p1
    label: "Include Companion P1"
    domain: companion_domain
    filter:
      series: paper_1
presets:
  - id: quick_mock
    label: "20Q · 30m"
    count: 20
    time_limit_min: 30
    random: true
---

# My Custom Question Bank

Optional Markdown description of the pack, syllabus scope, and authoring notes.
```

Pure-data sort strategies supported by `sort_values()` (no `eval`, no domain-name hardcoding):

| Strategy | Behavior |
| --- | --- |
| `explicit` | Orders by `order` list; unlisted values fall back to natural sort at the end. |
| `year_token` | Extracts 4-digit year (`year_direction`: `desc`/`asc`), tie-breaking by `token_order` substring rank; optional `group_by: year`. |
| `numeric_asc` / `numeric_desc` | Sorts numeric values ascending or descending (non-numeric values trailing). |
| `natural_asc` / `natural_desc` | Human natural sort splitting digit runs (e.g. `q1, q2, q10`). |
| `auto` | If >= 50% of values contain a 4-digit year, sorts by year descending; else if all numeric, `numeric_asc`; else `natural_asc`. |

### Pre-Share Validation

Run the standalone validator CLI before sharing any domain folder:

```bash
python engine/validate_pack.py domains/<domain_id>
```

Validates the `domain_id` slug, `DOMAIN.md` YAML frontmatter, every `bank/*.md` file, asset/crop references, and path-jail safety (`../` traversal checks). Exits `0` on pass (non-fatal warnings emitted for leftover `user_state.sqlite`, `_cache/`, or `primary_syllabus` codes missing from `schema.json`) and `1` on errors.

---

## 7. Fresh Clone Setup

```bash
git clone <repo-url>
cd PaperReckoner

# 1. Create and activate a virtual environment
python -m venv .venv
# Windows (PowerShell): .\.venv\Scripts\Activate.ps1
# Linux / macOS:        source .venv/bin/activate

# 2. Install Python dependencies
pip install -r requirements.txt

# 3. Install headless Chromium (required for Markdown/Notes A4 PDF export)
playwright install chromium

# 4. (Optional) Configure OCR / LLM tagging credentials
# Create api_key.env in the repo root (git-ignored) only if running
# engine/split_pdf.py or engine/batch_tagger.py against external APIs.

# 5. Launch the local Web UI (http://127.0.0.1:8702)
start.bat          # Windows
python engine/web_app.py [--port 8702]
```

Fresh clones include `domains/demo_sample/` (a 3-question original pure-Markdown pack) so the UI boots immediately. User progress and notes are isolated under `user_data/<domain_id>/user_state.sqlite` and are excluded from version control.
