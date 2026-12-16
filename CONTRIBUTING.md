# Contributing to Tonoplast (1st Contribution Guide)

Thank you for wanting to contribute to **Tonoplast**!

> **TL;DR — Don't wait for a pre-written `good first issue`.**
> If you explore Tonoplast, spot a genuine problem or improvement, and open a **valid issue**, **you have the highest priority and will be assigned without question** once the issue is confirmed valid.

---

## 1. Understand the Product & Goal First

Before picking or raising an issue, take 2 minutes to understand **what Tonoplast does** and **where we are taking it**:

- **What Tonoplast does:** Tonoplast is a local-first, MIT-licensed **operational and financial reconciliation engine** backed by embedded **DuckDB** SQL, Python harmonization UDFs, a FastAPI REST API, and a React Cockpit SPA (`:8000`). It takes messy `.csv`, `.xlsx`, and `.pdf` exports (supplier ASNs, purchase orders, warehouse counts, multi-level BOMs, production schedules, and supplier invoices) and turns them into:
  1. **Normalized SKU / UOM / Date feeds** (`BOX_100` → `100 EA`, `MT` → `KG`, fuzzy supplier SKU alias matching, mixed date parsing)
  2. **An Exception-First Triage Queue** (`UNMATCHED_PO`, `SHORT_AGAINST_PO`, `SKU_REVIEW_REQUIRED`, `INVALID_OR_MISSING_ETA`, `DUPLICATE_PAYLOAD_SUPPRESSED`) with human approvals logged to a local **SHA-256 audit chain**
  3. **True Available-to-Promise (`True ATP`) & Recursive BOM Risk** (`ATP = max(0, Q_wms - Q_allocated - Q_hold)` + `WITH RECURSIVE` shortage explosion into assembly-line downtime risk)
  4. **3-Way AP Invoice Audit (`PO ↔ ASN/GRN ↔ Supplier Invoice`)** blocking `RATE_ABOVE_PO`, `INVOICE_EXCEEDS_GRN`, and `DUPLICATE_INVOICE` before payment release
  5. **What-If Sensitivity Simulation** and a **6-sheet Excel Reconciliation Pack** (`GET /api/v1/export/reconciliation` / `tonoplast audit`)
- **The Long-Term Goal:** Make Tonoplast the most reliable **open, offline-capable, deterministic reconciliation engine** for real-world supply chain, procurement, and finance data — without requiring an ERP overhaul or cloud lock-in. See [README.md](README.md) and [ROADMAP.md](ROADMAP.md) for the full product vision.

### Non-Negotiable Engineering Rules

Every issue and PR in `tonoplast` must respect these invariants:
1. **Deterministic-edge reconciliation:** Never invent or guess missing inventory, prices, or dates. Surface missing or ambiguous fields explicitly as exceptions or warnings.
2. **Company-agnostic & offline-capable:** Never hardcode proprietary customer names, private SKU catalogs, or external network calls inside the engine, ingestion, or SQL views.
3. **Preserve clean empty startup (`TONOPLAST_DEMO_MODE=false`):** Never overwrite user files or populate synthetic data unless `demo_mode=True` and the workspace is empty.
4. **Currency-neutral outputs:** Respect `WorkspaceConfig` (`TONOPLAST_CURRENCY_CODE`, `TONOPLAST_CURRENCY_SYMBOL`, `TONOPLAST_NUMBER_FORMAT`); never hardcode `₹`, `$`, or `INR` in engine logic or SQL views.
5. **Anonymized data only:** Never attach or commit real company CSVs, `.duckdb` files, or `.env` secrets.

---

## 2. How to Get Assigned (Our "Raise It → Own It" Policy)

We actively encourage contributors to **discover and raise real issues** rather than only competing over a handful of `good first issue` tickets.

### Path A: Raise a Valid Issue & Get Assigned Without Question (Recommended)

1. **Run Tonoplast locally** (`tonoplast serve --demo`, `tonoplast desktop --demo`, or `pytest -v`), upload synthetic CSVs/XLSXs, or inspect the codebase (`rules/`, `ingestion/`, `engine/`, `api/`, `frontend/`, `tests/`, `docs/`).
2. **Open an issue** using one of our [issue templates](https://github.com/tonoplast-labs/tonoplast/issues/new/choose).
3. **Check the "I would like to work on this issue" box** (or mention it in the issue description) and share a short note on how you plan to fix/implement it.
4. **Guaranteed priority assignment:** Once a maintainer validates that the issue is real, scoped, and aligned with Community MIT scope, **you will be assigned immediately without question.**

> Wait for maintainer confirmation (`accepted` / assigned) before spending hours on a large feature PR so you don't build something out of scope. For small obvious fixes (broken docs link, clear test bug, new YAML alias), you can open the issue and draft PR together.

### Path B: Pick an Existing Open Issue

If you prefer picking from [existing open issues](https://github.com/tonoplast-labs/tonoplast/issues):

- Filter by `good first issue`, `help wanted`, `up-for-grabs`, or skill labels (`duckdb`, `fastapi`, `frontend`, `rules`, `docs`).
- **How to request assignment:** Don't comment just `"assign me"` or `"I want to work on this"`. Write **2–3 sentences** describing:
  - How you reproduced the issue or verified the affected files, and
  - Your brief implementation + test plan.
- **Fairness rule:** Assigned issues with no visible progress or update after **7 days** may be unassigned so other contributors aren't blocked.

---

## 3. Five Independent Contribution Tracks (Pick Your Lane)

You don't need to understand the entire repository to make a high-impact contribution. Pick the track that matches your background:

| Track | Best For | What You Can Contribute | Only Files You Need | Verify Locally |
| :--- | :--- | :--- | :--- | :--- |
| **A. ERP & Marketplace Compatibility** *(Highest Priority · Minimal/No Python)* | Anyone familiar with SAP, Odoo, ERPNext, TallyPrime, Zoho, NetSuite, Shopify, or Amazon FBA exports | Real-world column aliases, regional header translations, UOM synonyms (`BOX_100`, `CASE`, `PALLET`), and anonymized sample CSVs | [`src/tonoplast/rules/README.md`](src/tonoplast/rules/README.md), [`src/tonoplast/rules/*.yml`](src/tonoplast/rules/), [ERP Adapter Issue Template](.github/ISSUE_TEMPLATE/csv_erp_adapter.yml) | `pytest -v tests/test_rule_packs.py tests/test_ingestion_and_api.py` |
| **B. Python & DuckDB Internals** | Data engineers, SQL/DuckDB developers, Python backend devs | Query optimizations in DuckDB views, Python UDFs (dates, UOM, fuzzy SKU matching), PDF/CSV parsing edge cases, scale benchmarks | [`src/tonoplast/engine/harmonizer.py`](src/tonoplast/engine/harmonizer.py), [`views.sql`](src/tonoplast/engine/views.sql), [`client.py`](src/tonoplast/engine/client.py), [`loader.py`](src/tonoplast/ingestion/loader.py), [`scale_benchmark.py`](src/tonoplast/benchmarks/scale_benchmark.py) | `pytest -v tests/test_harmonization.py tests/test_pdf_ingestion.py` |
| **C. React Cockpit & Desktop UI** | React, TypeScript, Tailwind CSS, and accessibility devs | Table virtualization, keyboard navigation (`j/k`, `/`, `Ctrl+K`), ARIA labels, responsive layouts, empty states, desktop window UX | [`frontend/src/`](frontend/src/), [`src/tonoplast/desktop/launcher.py`](src/tonoplast/desktop/launcher.py) | `cd frontend && npm run build && cd .. && pytest -v tests/test_cockpit_smoke.py` |
| **D. Supply-Chain Practitioners** *(No Code Required)* | Planners, procurement managers, warehouse & AP finance teams | Real-world BOM starvation traps, phantom stock/QA hold edge cases, partial-GRN 3-way AP discrepancies, anonymized datasets | [Supply-Chain Scenario Issue Template](.github/ISSUE_TEMPLATE/supply_chain_scenario.yml) | Open an issue with 1–3 anonymized rows + expected verdict |
| **E. Documentation & Regression Tests** | First-time OSS contributors & technical writers | Quickstart fixes, example datasets, FastAPI/UDF error-path tests, MkDocs guides, CLI `--help` clarity | [`docs/`](docs/), [`tests/`](tests/), [`src/tonoplast/cli.py`](src/tonoplast/cli.py) | `pytest -v && mkdocs build --strict` |

> **ERP & Supply-Chain Specialists:** You can contribute directly in YAML ([`src/tonoplast/rules/README.md`](src/tonoplast/rules/README.md)) or via [anonymized scenario issues](.github/ISSUE_TEMPLATE/supply_chain_scenario.yml) without ever touching Python or React internals.

### What Makes an Issue "Valid" (Fast-Track Checklist)

To get validated and assigned quickly, make sure your issue:
- Covers **one clear, specific problem or improvement** (not a vague "improve performance/UI" wish list).
- Includes **reproduction steps, synthetic/anonymized sample headers, or exact file + behavior details** (expected vs actual).
- Fits **Tonoplast Community (MIT)** scope (check [ROADMAP.md](ROADMAP.md) — live proprietary ERP API connectors, SSO/RBAC, and multi-tenant cloud infra belong to separate commercial tiers, whereas local ingestion, YAML rules, DuckDB SQL, CLI, API, and Cockpit UX belong right here).
- Reflects **real verification** (you actually ran the code/UI or read the relevant implementation — please avoid bulk auto-generated AI nitpicks).

---

## 4. Development Setup (60-Second Local Onboarding)

### 1) Python Engine, FastAPI Backend & Desktop Shell

```bash
git clone https://github.com/tonoplast-labs/tonoplast.git
cd tonoplast

python -m venv .venv
source .venv/Scripts/activate   # Windows Git Bash (PowerShell: .\.venv\Scripts\Activate.ps1 | Linux/macOS: source .venv/bin/activate)

# Core + tests:
pip install -e ".[dev]"

# Optional extras if working on PDF ingestion, desktop window, or MkDocs:
# pip install -e ".[dev,pdf,desktop,docs]"

pytest -v
```

If your changes touch documentation under `docs/`, verify the strict MkDocs build (`pip install -e ".[dev,docs]"`):

```bash
mkdocs build --strict
```

### 2) Frontend React Cockpit SPA (`frontend/`)

The unified FastAPI server serves the compiled React + TypeScript + Tailwind CSS bundle from `src/tonoplast/web_dist/`. If you edit files under `frontend/`, rebuild the static bundle before testing `tonoplast serve`, `tonoplast desktop`, or opening a PR:

```bash
cd frontend
npm ci
npm run build   # Type-checks with tsc -b and outputs to ../src/tonoplast/web_dist/
```

> **Windows PowerShell note:** If script execution policy blocks `npm.ps1`, run `npm.cmd ci` and `npm.cmd run build` instead.

For fast UI hot-reload during development, start FastAPI on `:8000` (`tonoplast serve --demo`) in one terminal and run Vite on `:5173` in another (proxies `/api` and `/health` to `http://127.0.0.1:8000`):

```bash
cd frontend
npm run dev
```

---

## 5. Running Locally

- **Unified FastAPI + React Cockpit (Recommended)**: `tonoplast serve --demo` or `python scripts/entrypoint.py` (serves the React SPA at `http://localhost:8000` and Swagger OpenAPI docs at `http://localhost:8000/docs`)
- **Clean Empty Startup (Default)**: `TONOPLAST_DEMO_MODE=false` boots empty schema tables (`tonoplast serve`); load sample plant data anytime from **Workspace → Load Demo Plant Dataset** (or the empty-state button in **Dispatch Exception Queue**) or pass `--demo`
- **Native Desktop Window**: `tonoplast desktop --demo` (requires `pip install -e ".[desktop]"`)
- **Headless CLI**: `tonoplast validate <file_or_dir>` and `tonoplast audit --demo --out pack.xlsx`
- **Direct API Reload**: `python -m uvicorn tonoplast.api.server:app --reload`
- **Sample Demo Dataset (`seed=202610`)**: `python -m tonoplast.data_generator.generate_all --extra-asns 480`

---

## 6. Architecture Overview

- `src/tonoplast/rules/`: Git-versioned YAML rule packs for core & ERP column aliases, UOM synonyms, and reason-code taxonomies.
- `src/tonoplast/ingestion/`: CSV, Excel, and optional PDF (`tonoplast[pdf]`) parser, rule-pack loader, column alias mapper, and schema validator (`loader.py`, `rule_packs.py`).
- `src/tonoplast/engine/`: DuckDB DDL (`schema.sql`), analytical views (`views.sql`), SKU/UOM/date harmonizer (`harmonizer.py`), `TonoplastClient` (`client.py`), workspace config (`domain_config.py`), and Open Core plugin hooks (`plugins.py`).
- `src/tonoplast/api/`: FastAPI REST endpoints, OpenAPI specification, and compiled SPA host (`server.py`).
- `frontend/` -> `src/tonoplast/web_dist/`: React + TypeScript Cockpit SPA (`App.tsx`, `components/`, `tabs/`).
- `src/tonoplast/desktop/`: Persistent OS workspace storage (`workspaces.py`) and native `pywebview` launcher (`launcher.py`).

---

## 7. Pull Request Guidelines

1. Keep PRs focused on a single issue, include regression tests under `tests/`, and link the issue (`Closes #123`).
2. Use **anonymized/synthetic fixtures only** — never commit real customer CSVs, `.duckdb` files, or `.env` secrets.
3. Ensure `pytest -v` passes locally (and run `npm run build` inside `frontend/` for UI changes, plus `mkdocs build --strict` for docs changes).
4. Whenever modifying `normalize_uom_quantity()`, `resolve_supplier_sku()`, or `parse_asn_date()`, verify DuckDB SQL UDF bindings (`register_duckdb_udfs()`) and `views.sql` remain compatible.
5. Follow Conventional Commits (`feat:`, `fix:`, `docs:`, `test:`, `refactor:`) and complete `.github/PULL_REQUEST_TEMPLATE.md`.
6. By submitting a pull request, you agree that your contributions are licensed under the repository's [MIT License](LICENSE).
