<h1 align="center">Tonoplast</h1>

<div align="center">
  <br>
  <img src="assets/logo.png" alt="Tonoplast Logo" width="110" />
  <br><br>
  <p><b>Open-Core Operational Reconciliation, SKU/UOM Harmonization, True ATP &amp; 3-Way AP Audit Engine</b></p>
  <p><i>Turn messy supplier, warehouse, BOM, and invoice spreadsheets into verified stock truth, prevented line stoppages, and blocked overbilling — 100% locally on your machine.</i></p>
  <p>
    <a href="https://pypi.org/project/tonoplast/"><img src="https://img.shields.io/pypi/v/tonoplast?color=2F6B4F&label=PyPI" alt="PyPI" /></a>
    <a href="https://github.com/tonoplast-labs/tonoplast/actions/workflows/ci.yml"><img src="https://github.com/tonoplast-labs/tonoplast/actions/workflows/ci.yml/badge.svg" alt="CI" /></a>
    <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-2F6B4F.svg" alt="MIT License" /></a>
    <a href="https://github.com/tonoplast-labs/tonoplast/issues?q=is%3Aissue+is%3Aopen+label%3A%22good+first+issue%22"><img src="https://img.shields.io/github/issues/tonoplast-labs/tonoplast/good%20first%20issue?label=good%20first%20issues&color=2F6B4F" alt="Good First Issues" /></a>
    <a href="https://github.com/tonoplast-labs/tonoplast/stargazers"><img src="https://img.shields.io/github/stars/tonoplast-labs/tonoplast?style=social" alt="GitHub Stars" /></a>
  </p>
  <p>
    <a href="https://tonoplast-labs.github.io/tonoplast/"><b>Documentation</b></a> &nbsp;|&nbsp;
    <a href="docs/run-guide.md"><b>Quickstart &amp; Run Guide</b></a> &nbsp;|&nbsp;
    <a href="docs/case-studies/3-way-ap-and-shortage-recovery.md"><b>Case Study</b></a> &nbsp;|&nbsp;
    <a href="ROADMAP.md"><b>Roadmap</b></a> &nbsp;|&nbsp;
    <a href="CONTRIBUTING.md"><b>1st Contribution Guide</b></a> &nbsp;|&nbsp;
    <a href="https://pypi.org/project/tonoplast/"><b>PyPI</b></a> &nbsp;|&nbsp;
    <a href="LICENSE"><b>MIT License</b></a>
  </p>
  <p>
    <b>Try in 30 Seconds (Zero Cloud Upload):</b> <code>pip install "tonoplast[desktop]" &amp;&amp; tonoplast desktop --demo</code><br>
    <b>Standalone Desktop App (No Python Needed):</b>
    <a href="https://github.com/tonoplast-labs/tonoplast/releases/latest/download/tonoplast-desktop-windows-x64-setup.exe"><b>Download Windows Installer (.exe)</b></a> &nbsp;|&nbsp;
    <a href="https://github.com/tonoplast-labs/tonoplast/releases/latest/download/tonoplast-desktop-macos.dmg"><b>Download macOS (.dmg)</b></a>
  </p>
</div>

<div align="center">
  <img src="assets/screenshots/tonoplast-demo.gif" alt="Tonoplast 30-second walkthrough: import messy CSV, auto-map columns, approve exception to SHA-256 ledger, inspect True ATP & 3-Way AP audit, export 6-sheet Excel pack" width="880" />
</div>

---

## What Is Tonoplast & Why Does It Exist?

Supply chain, procurement, warehouse, and finance teams run on spreadsheets exported from ERPs (SAP, TallyPrime, Zoho, Odoo, NetSuite, Dynamics 365), marketplaces (Shopify, Amazon FBA, quick-commerce), and vendor emails. In the real world, those exports almost never line up cleanly:

- **Unit & Packaging Mismatches**: Your PO orders `1,000 EA`, while the supplier's dispatch notice (ASN) says `10 BOX_100` or `0.5 MT`.
- **Supplier SKU Drift**: Vendors send `VND-BRG-4410-A` when your internal part number is `BRG-4410` — or transpose two digits (`4410` vs `4140`).
- **Date Chaos**: One supplier sends `04/07/2026` (`DD/MM/YYYY`), another sends `07/04/2026` (`MM/DD/YYYY`), and another exports 5-digit Excel serial dates.
- **Phantom Inventory**: Your ERP says `500` units are on hand, but `180` are already allocated to another work order and `120` are stuck in QA hold — leaving only `200` actually usable (**True ATP**).
- **Hidden BOM Blast Radius**: A missing `₹50` / `$1` fastener can halt an entire assembly line, yet flat spreadsheets don't trace shortages across multi-level Bills of Materials (BOMs).
- **AP Overbilling**: Accounts Payable accidentally pays duplicate bills, quantities higher than what the warehouse received (`GRN`), or unit rates above the contracted PO.

Rigid ERP gate rules either **quarantine valid shipments** (triggering false production-halt alarms) or **silently let bad data slip through** until the line stops or cash leaks out.

### Our Goal

**Tonoplast** aims to be the **open, local-first, deterministic reconciliation engine** that sits between messy operational exports and your decisions — **without an ERP overhaul, without mandatory cloud uploads, and without black-box AI guessing numbers**.

Our guiding engineering rule is **deterministic-edge reconciliation**:
1. **Never fabricate inventory, prices, or dates.** Every missing field, ambiguous SKU, or unlinked PO is surfaced as an explicit, inspectable exception.
2. **Keep every calculation reproducible and auditable.** All harmonization, True ATP, recursive BOM explosions, and 3-Way AP checks run in embedded **DuckDB** SQL + Python UDFs, backed by a sequential **SHA-256 override ledger**.
3. **Make real-world rules community-extensible.** Column aliases, UOM synonyms, and reason codes live in Git-versioned YAML packs ([`src/tonoplast/rules/`](src/tonoplast/rules/)) so anyone can add support for a new ERP, marketplace, or edge case.

> Want to help shape Tonoplast? **Don't wait for a pre-written `good first issue`.** If you spot a real bug, missing ERP/marketplace export format, UOM/date edge case, UI improvement, or missing test and open a valid issue, **you get assigned without question**. See [Contributing](#contribute--raise-an-issue-get-assigned-immediately) below.

---

## How Tonoplast Works End-to-End

Tonoplast ships as a single local application (**FastAPI REST API + React Cockpit SPA + CLI + optional native desktop window**) backed by embedded DuckDB:

| Stage | What Happens | Where in UI / API / Code |
| :--- | :--- | :--- |
| **1. Ingest & Auto-Map** | Upload `.csv`, `.xlsx`, or PDF tables (`tonoplast[pdf]`). Column headers are auto-mapped via YAML rule packs (`SAP`, `Tally`, `Zoho`, `Odoo`, `NetSuite`, `Dynamics 365`, `Shopify`, `Amazon FBA`). Missing optional fields raise transparent warnings instead of crashing. | **Import & Column Mapper**, `POST /api/v1/ingest/{table_name}`, `tonoplast validate`, [`src/tonoplast/ingestion/`](src/tonoplast/ingestion/) |
| **2. Harmonize SKU, UOM & Dates** | Normalizes pack/weight/hardware UOMs (`BOX_100`, `PK_50`, `CRATE_40`, `DZN`, `GROSS`, `MT` ↔ `KG` ↔ `EA`), resolves vendor SKUs via `SUPPLIER_CATALOG_CROSS_REF` or guarded Jaro-Winkler (`>= 0.85` with revision & transposition checks), and parses mixed date formats. | [`src/tonoplast/engine/harmonizer.py`](src/tonoplast/engine/harmonizer.py), [`src/tonoplast/rules/`](src/tonoplast/rules/) |
| **3. Triage & Approve Exceptions** | Flags `UNMATCHED_PO`, `SHORT_AGAINST_PO`, `INVALID_OR_MISSING_ETA`, `SKU_REVIEW_REQUIRED`, `CRITICAL_SHORT_SHIPMENT_EXPOSED`, and `DUPLICATE_PAYLOAD_SUPPRESSED`. Planners approve or roll back fixes into a local SHA-256 hash-chained ledger. | **Dispatch Exception Queue**, `vw_triage_dispatch_queue`, `AUDIT_LOG_LEDGER` |
| **4. True ATP & BOM Risk** | Computes physical **True ATP** (`max(0, Q_wms - Q_allocated - Q_hold)`) to expose phantom stock, then runs `WITH RECURSIVE` multi-level BOM explosions against `PRODUCTION_SCHEDULES` to quantify line coverage hours and stoppage exposure. | **Inventory & BOM Tree**, `vw_inventory_true_atp`, `vw_bom_line_starvation_risk` |
| **5. What-If Simulation** | Models transit delays, QA quarantine spikes, and demand surges with an additive exposure attribution waterfall. | **What-If Disruption Planner**, `SIMULATION_PARAMETERS` |
| **6. 3-Way AP Audit & Export** | Matches `PO ↔ ASN/GRN ↔ Supplier Invoice` to catch `DUPLICATE_INVOICE`, `RATE_ABOVE_PO`, `INVOICE_EXCEEDS_GRN`, and `SHORT_DELIVERY_VARIANCE` before payment release, and exports a currency-neutral 6-sheet `.xlsx` audit pack. | **3-Way AP Cash Defense**, **DuckDB SQL & Audit Ledger**, `GET /api/v1/export/reconciliation`, `tonoplast audit` |

---

## Live Preview: Operational Cockpit & Audit Export

### 1. Reconciliation Queue (`http://localhost:8000`)
Surfaces unmatched POs, supplier SKU/UOM conversions, short shipments, and duplicate notices alongside physical True ATP stock and production shortage exposure:

![Tonoplast Operational Reconciliation Queue](assets/screenshots/cockpit-triage.png)

### 2. Exported 6-Sheet Excel Reconciliation Pack (`tonoplast_reconciliation_pack.xlsx`)
One-click currency-neutral workbook export (`GET /api/v1/export/reconciliation`) containing `Executive_Summary`, `ASN_Reconciliation`, `True_ATP_&_Phantom_Stock`, `BOM_Starvation_Risks`, `AP_3Way_Reconciliation`, and `SHA256_Audit_Ledger`:

![Tonoplast Exported 6-Sheet Excel Reconciliation Pack](assets/screenshots/reconciliation-workbook.png)

---

## Quickstart

### Option A: Standalone Desktop App (No Python / Docker Needed)

Install and launch the native offline desktop app (includes SHA-256 verified in-app updates; no Windows admin rights required):

- **Windows (x64 1-Click Installer)**: [`tonoplast-desktop-windows-x64-setup.exe`](https://github.com/tonoplast-labs/tonoplast/releases/latest/download/tonoplast-desktop-windows-x64-setup.exe) *(portable: [`.zip`](https://github.com/tonoplast-labs/tonoplast/releases/latest/download/tonoplast-desktop-windows-x64.zip))*
- **macOS (Apple Disk Image)**: [`tonoplast-desktop-macos.dmg`](https://github.com/tonoplast-labs/tonoplast/releases/latest/download/tonoplast-desktop-macos.dmg) *(portable: [`.tar.gz`](https://github.com/tonoplast-labs/tonoplast/releases/latest/download/tonoplast-desktop-macos.tar.gz))*
- **Checksums**: [`SHA256SUMS.txt`](https://github.com/tonoplast-labs/tonoplast/releases/latest/download/SHA256SUMS.txt)

### Option B: Local Python / CLI (Fastest for Contributors & Pilots)

```bash
git clone https://github.com/tonoplast-labs/tonoplast.git
cd tonoplast

python -m venv .venv
source .venv/Scripts/activate   # Windows Git Bash (PowerShell: .\.venv\Scripts\Activate.ps1 | Linux/macOS: source .venv/bin/activate)
pip install -e ".[dev]"

# Launch Cockpit UI (:8000) + REST API (:8000/docs) with built-in deterministic sample plant data
tonoplast serve --demo

# Or boot clean with empty tables to upload your own CSV/XLSX files
tonoplast serve

# Or launch a persistent OS workspace (native window when installed with .[desktop])
tonoplast desktop --demo

# Or run headless CLI schema validation & 6-sheet Excel audit export
tonoplast validate path/to/asn_lines_raw.csv --table ASN_LINES_RAW
tonoplast audit --demo --out tonoplast_reconciliation_pack.xlsx
```

### Option C: Docker Compose

```bash
docker compose up -d

# Or pull the released image from GitHub Container Registry:
# docker pull ghcr.io/tonoplast-labs/tonoplast:latest
```

Starts with a clean empty workspace (`TONOPLAST_DEMO_MODE=false`): download starter templates in **Import & Column Mapper**, upload your `.csv`/`.xlsx` sheets, or click **Load Demo Plant Dataset** in **Dispatch Exception Queue** (or **Workspace → Load Demo Plant Dataset**) to explore prebuilt plant data.

- **Reconciliation Cockpit UI**: `http://localhost:8000`
- **REST API & Swagger Docs**: `http://localhost:8000/docs`

---

## Core Architecture & Repository Map

```
  CSV / Excel / PDF ──► Column Auto-Mapper ──► DuckDB Embedded Columnar SQL
  (ASNs, POs, WMS,       (YAML Rule Packs &     ├─ Python UDFs (UOM, Fuzzy SKU, Dates)
   BOMs, Schedules,       Validation Warnings)  ├─ True ATP Inventory View
   Supplier Invoices)                           ├─ Recursive N-Level BOM Explosion
                                                ├─ 3-Way AP Reconciliation View
                                                └─ Queue, Exceptions & Exposure Summary
                                                       │
                             ┌─────────────────────────┴─────────────────────────┐
                             ▼                                                   ▼
                   Cockpit SPA (:8000/)                              FastAPI REST API (:8000/docs)
```

| Path | Purpose |
| :--- | :--- |
| [`src/tonoplast/rules/`](src/tonoplast/rules/) | Git-versioned YAML rule packs for table aliases, ERP/marketplace profiles, UOM synonyms, and reason codes |
| [`src/tonoplast/ingestion/`](src/tonoplast/ingestion/) | CSV, Excel, and optional PDF (`tonoplast[pdf]`) ingestion, rule-pack loader, auto-mapper, and starter templates |
| [`src/tonoplast/engine/`](src/tonoplast/engine/) | DuckDB DDL (`schema.sql`), analytical views (`views.sql`), `harmonizer.py` UDFs, `TonoplastClient`, SHA-256 audit log, `plugins.py` |
| [`src/tonoplast/api/`](src/tonoplast/api/) | FastAPI REST endpoints (`/api/v1/*`, `/health`) and static SPA host |
| [`frontend/`](frontend/) | React + TypeScript + Tailwind Cockpit SPA (compiled into `src/tonoplast/web_dist/`) |
| [`src/tonoplast/desktop/`](src/tonoplast/desktop/) | Persistent OS plant workspace storage (`workspaces.py`) and `pywebview` desktop launcher |
| [`src/tonoplast/data_generator/`](src/tonoplast/data_generator/) | Deterministic manufacturing & chaos sample dataset generator (`seed=202610`) |
| [`tests/`](tests/) | Automated `pytest` suite covering harmonization, SQL views, BOM explosion, 3-way AP, API, and UI smoke checks |

---

## Contribute — Raise an Issue, Get Assigned Immediately

We don't want contributors stuck waiting for maintainers to publish `good first issue` tickets.

**Our First-Contribution Rule:**
- **Raise a valid issue → get assigned without question.** If you explore Tonoplast, spot a genuine bug, missing ERP/marketplace CSV adapter, UOM/date edge case, UI/UX rough edge, or missing test/doc, open an issue and check **"I would like to work on this issue"**. Once confirmed valid, **you have top priority and will be assigned right away**.
- You can also inspect [open issues](https://github.com/tonoplast-labs/tonoplast/issues) or [ROADMAP.md](ROADMAP.md) to propose and claim Phase 1 / Phase 2 Community improvements.

**Great areas to explore and raise your own issue:**
1. **ERP / Accounting / Marketplace Adapters (`src/tonoplast/rules/*.yml`)**: Add column aliases or UOM synonyms for real-world exports (SAP, TallyPrime, Zoho, QuickBooks, Odoo, NetSuite, Shopify, Amazon FBA, Blinkit/Zepto/Instamart).
2. **Ingestion & Harmonization Edge Cases**: Mixed date formats, decimal/comma locales, weird `.xlsx`/`.pdf` layouts, or SKU matching false positives/negatives.
3. **DuckDB SQL & 3-Way AP Logic (`views.sql`)**: Edge cases in True ATP, multi-level BOM scrap/cycles, or invoice rate/quantity tolerances.
4. **Cockpit UI & Accessibility (`frontend/src/`)**: Keyboard workflows, filter/search UX, clearer empty states, error handling, and mobile layout.
5. **Tests, CLI & Documentation (`tests/`, `cli.py`, `docs/`)**: Missing regression tests, helpful CLI error messages, or clearer onboarding guides.

Read the full **[1st Contribution Guide (`CONTRIBUTING.md`)](CONTRIBUTING.md)** before opening your first issue or PR.

---

## Open Core Edition Matrix

Tonoplast follows an Open Core model pairing this MIT-licensed Community codebase with optional commercial Enterprise plugins and managed Cloud hosting:

| Capability | Tonoplast Community (Free · Open Source) | Tonoplast Enterprise (Paid) | Tonoplast Cloud (Optional Managed SaaS) |
| :--- | :---: | :---: | :---: |
| CSV / Excel / PDF supplier data ingestion | Included | Included | Included |
| YAML rule packs, SKU and UOM normalization | Included | Included | Included |
| PO, ASN, and 3-Way AP reconciliation | Included | Included | Included |
| Inventory (True ATP) and recursive BOM calculations | Included | Included | Included |
| Shortage-risk cockpit dashboard & 6-sheet `.xlsx` export | Included | Included | Included |
| Local Docker / Desktop deployment & REST API + Swagger docs | Included | Included | Included |
| SAP / Oracle / other live ERP connectors | — | Included | Included |
| EDI integration (X12 / EDIFACT) | — | Included | Included |
| Multi-plant & multi-tenant management | — | Included | Included |
| Role-based permissions (RBAC) & SSO (SAML / OIDC) | — | Included | Included |
| Multi-step approval workflows & compliance audit exports | — | Included | Included |
| Advanced alerting & escalation (Slack, Teams, PagerDuty) | — | Included | Included |
| Managed upgrades & commercial support | — | Included | Included |
| Managed hosting, automated backups & centralized monitoring | — | — | Included |

Extension interfaces for custom connectors, auth providers, and notification sinks live in [`src/tonoplast/engine/plugins.py`](src/tonoplast/engine/plugins.py). See [ROADMAP.md](ROADMAP.md) for upcoming Core Engine, Multi-Pack, Enterprise, and Cloud milestones.

---

## Automated Tests

```bash
python -m pytest -v
```

Covers UOM/SKU/date harmonization, YAML rule packs, DuckDB analytical SQL views, recursive multi-level BOM explosions, 3-way AP invoice audits, SHA-256 audit chain integrity, CSV/Excel/PDF ingestion, FastAPI REST endpoints, plugin hooks, scale benchmarks, and React Cockpit SPA integration.

---

## Documentation & Problem Guides

- [Full Docs Site](https://tonoplast-labs.github.io/tonoplast/) &nbsp;|&nbsp; [AI Index (`llms.txt`)](docs/llms.txt) &nbsp;|&nbsp; [Full AI Spec (`llms-full.txt`)](docs/llms-full.txt) &nbsp;|&nbsp; [Agent Guide (`AGENTS.md`)](AGENTS.md)
- [Case Study: 3-Way AP & Shortage Recovery](docs/case-studies/3-way-ap-and-shortage-recovery.md) &nbsp;|&nbsp; [Canonical Schemas & Column Aliases](docs/reference/schemas.md) &nbsp;|&nbsp; [REST API Reference](docs/reference/rest-api.md) &nbsp;|&nbsp; [Python SDK & Plugins](docs/reference/python-and-plugins.md) &nbsp;|&nbsp; [Benchmarks](docs/reference/benchmarks.md)
- [Fix Supplier SKU & UOM Drift](docs/guides/sku-uom-harmonization.md)
- [Catch Phantom Inventory with True ATP](docs/guides/true-atp-phantom-stock.md)
- [Multi-Level BOM Starvation in SQL](docs/guides/bom-starvation-sql.md)
- [Reconcile SAP, Tally & Zoho Spreadsheets](docs/guides/spreadsheet-erp-reconciliation.md)
- [FAQ & Comparison](docs/faq-and-comparison.md)

---

## Support the Project

If Tonoplast saves your team reconciliation hours or gives you a great first open-source contribution, consider giving this repository a **Star** on GitHub — it helps other operations engineers and contributors discover the project.

---

## License

Licensed under the [MIT License](LICENSE).
