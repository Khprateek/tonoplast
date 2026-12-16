# AGENTS.md

Guidance for AI coding assistants and human contributors working in `tonoplast`.

## Project Overview

Tonoplast Community (MIT License) is a local-first operational supply chain reconciliation engine backed by embedded DuckDB SQL, Python UOM/SKU/date harmonization UDFs, and a unified FastAPI REST API + React Cockpit SPA (`:8000`).

Guiding principle: **deterministic-edge reconciliation** — never fabricate inventory, prices, or dates; surface missing fields and exceptions transparently.

## Repository Layout

- `src/tonoplast/engine/`
  - `schema.sql`: DuckDB DDL for the 12 core tables (`tonoplast.*`).
  - `views.sql`: Analytical views (`vw_inventory_true_atp`, `vw_asn_harmonized_lineage`, `vw_bom_line_starvation_risk`, `vw_exposure_summary`, `vw_triage_dispatch_queue`).
  - `harmonizer.py`: `UOM_SYNONYM_MAP`, `normalize_uom_quantity()`, `resolve_supplier_sku()`, `parse_asn_date()`, `register_duckdb_udfs()`.
  - `client.py`: `TonoplastClient`, `get_shared_client()`, `export_reconciliation_workbook()`, SHA-256 audit chain.
  - `plugins.py`: Open Core extension protocols (`ConnectorPlugin`, `AuthProvider`, `NotificationSink`, `tonoplast.plugins` entry points).
  - `domain_config.py`: Environment-backed `WorkspaceConfig` (`TONOPLAST_*` env vars).
- `src/tonoplast/ingestion/loader.py`: `TABLE_SCHEMAS`, `load_tabular_file()`, `auto_map_columns()`, `validate_and_prepare_table()`, CSV/XLSX starter template generators.
- `src/tonoplast/api/server.py`: FastAPI REST app + SPA host (`create_app()`, `/health`, `/api/v1/*`, `/`).
- `frontend/` -> `src/tonoplast/web_dist/`: React + TypeScript Cockpit SPA served directly by FastAPI.
- `src/tonoplast/desktop/`: Persistent OS workspace storage (`workspaces.py`) and native `pywebview` launcher (`launcher.py`).
- `src/tonoplast/data_generator/`: Deterministic demo plant generator (`seed=202610`).
- `src/tonoplast/benchmarks/scale_benchmark.py`: DuckDB vs. row-by-row Python benchmark.
- `tests/`: Automated pytest suite (`test_harmonization.py`, `test_ingestion_and_api.py`, `test_cockpit_smoke.py`).
- `docs/` & `mkdocs.yml`: MkDocs Material documentation deployed to GitHub Pages.

## Essential Commands

```bash
# Run full test suite (required before every PR)
pytest -v

# Run targeted test files
pytest -v tests/test_harmonization.py
pytest -v tests/test_ingestion_and_api.py

# Verify documentation build (required by CI)
mkdocs build --strict

# Run unified API + UI locally
python scripts/entrypoint.py

# Run DuckDB scale benchmark
python -m tonoplast.benchmarks.scale_benchmark --million-rows
```

## Coding & Contribution Invariants

1. **Keep Community core company-agnostic and offline-capable:** Never hardcode proprietary SKU catalogs, demo customer names, or external network calls inside `harmonizer.py`, `loader.py`, or `views.sql`.
2. **Preserve `TONOPLAST_DEMO_MODE=false` empty startup guarantees:** Never overwrite partial user CSVs or populate synthetic data unless `demo_mode=True` and workspace is empty.
3. **Currency-neutral metrics:** Respect `WorkspaceConfig` (`TONOPLAST_CURRENCY_CODE`, `TONOPLAST_CURRENCY_SYMBOL`); avoid hardcoding currency symbols in engine or SQL outputs.
4. **DuckDB UDF sync:** Whenever modifying `normalize_uom_quantity()`, `resolve_supplier_sku()`, or `parse_asn_date()`, ensure DuckDB SQL UDF bindings (`register_duckdb_udfs()`) and `views.sql` remain compatible.
5. **Anonymized test fixtures only:** Never commit real customer/supplier CSVs, `.duckdb` files, or `.env` secrets.
6. **Follow Conventional Commits & PR template:** Use `feat:`, `fix:`, `docs:`, `test:`, or `refactor:` commit prefixes and fill `.github/PULL_REQUEST_TEMPLATE.md`.
