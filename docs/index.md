# Tonoplast

**Tonoplast** is an open-core reconciliation engine that turns messy supplier, inventory, and dispatch spreadsheets into verified stock truth, prevented shortages, and recovered cash—without an ERP overhaul.

Powered by embedded **DuckDB** columnar SQL, deterministic Python UOM/SKU/date harmonization UDFs, and a sequential local **SHA-256 override log**, Tonoplast reconciles CSV and Excel sheets on your local machine or server with zero external ETL servers.

> **Local-First Quickstart (Zero Cloud Upload):** Install from PyPI (`pip install "tonoplast[desktop]" && tonoplast desktop`) or inspect the **[3-Way AP & Shortage Case Study](case-studies/3-way-ap-and-shortage-recovery.md)**.

---

## What Tonoplast Solves

1. **Unmatched POs & Dispatch Exceptions**: Surfaces `UNMATCHED_PO`, `SHORT_AGAINST_PO`, `INVALID_OR_MISSING_ETA`, `SKU_REVIEW_REQUIRED`, and duplicates cleanly instead of silently dropping unlinked ASNs.
2. **Supplier SKU Drift & Packaging Mismatches**: Maps uploaded vendor SKU aliases and converts `BOX_100`, `PK_50`, `CRATE_40`, `BAG_250`, `DZN`, and `MT` ↔ `KG` ↔ `EA` quantities deterministically inside DuckDB.
3. **Phantom Warehouse Inventory (`True ATP`)**: Deducts unpickable allocations, physical cycle-count variance, and QA holds (`ATP = max(0, Q_wms - Q_allocated - Q_hold)`).
4. **Multi-Level BOM, 3-Way AP Audit & 6-Sheet Excel Export**: Traces component deficits across arbitrary BOM depths (`WITH RECURSIVE`), blocks `RATE_ABOVE_PO` / `INVOICE_EXCEEDS_GRN` / `DUPLICATE_INVOICE` overbilling in `vw_ap_three_way_reconciliation`, and exports a currency-neutral `.xlsx` Reconciliation Pack (`GET /api/v1/export/reconciliation`).

---

## Live Preview

### Reconciliation Queue (`:8000`)
Surfaces unmatched purchase orders, SKU/UOM conversions, short shipments, and duplicate notices alongside physical warehouse True ATP and BOM shortages:

![Tonoplast Operational Reconciliation Queue](assets/screenshots/cockpit-triage.png)

### Exported 6-Sheet Reconciliation Workbook (`tonoplast_reconciliation_pack.xlsx`)
Download the currency-neutral 6-sheet audit pack (`Executive_Summary`, `ASN_Reconciliation`, `True_ATP_&_Phantom_Stock`, `BOM_Starvation_Risks`, `AP_3Way_Reconciliation`, `SHA256_Audit_Ledger`) directly from the UI or `GET /api/v1/export/reconciliation`:

![Tonoplast Exported 6-Sheet Excel Reconciliation Pack](assets/screenshots/reconciliation-workbook.png)

---

## 2-Minute Quickstart

```bash
# Run with Docker Compose (Cockpit UI on :8000, Swagger API on :8000/docs)
docker compose up -d

# Or pull the prebuilt image from GitHub Container Registry
docker pull ghcr.io/tonoplast-labs/tonoplast:latest
```

To boot cleanly on your own spreadsheets with zero synthetic demo data:

```bash
TONOPLAST_DEMO_MODE=false docker compose up -d
```

See the [Run & Operations Guide](run-guide.md) for local Python execution, blank starter templates, and API security flags.

---

## Problem-First Guides & Case Study

- **[Case Study: Blocking 30.5% Invoice Overbilling & Clearing False Production Halts](case-studies/3-way-ap-and-shortage-recovery.md)** *(Reproducible 3-Way AP & True ATP benchmark)*
- [How to Fix Supplier SKU & UOM Drift in Spreadsheets](guides/sku-uom-harmonization.md)
- [True ATP: Catching Phantom Inventory Between ERP Book Counts & WMS Bins](guides/true-atp-phantom-stock.md)
- [Multi-Level Recursive BOM Starvation & What-If Modeling in DuckDB](guides/bom-starvation-sql.md)
- [Reconciling SAP, TallyPrime & Zoho CSV Exports Without Overhauling Your ERP](guides/spreadsheet-erp-reconciliation.md)
- [FAQ & Comparison (Excel Macros vs. Tonoplast vs. Heavy ERP)](faq-and-comparison.md)

---

## Technical Reference

- [Canonical Schemas & Column Aliases](reference/schemas.md)
- [REST API Reference (`/api/v1/*`)](reference/rest-api.md)
- [Python SDK & Open Core Plugins (`tonoplast.plugins`)](reference/python-and-plugins.md)
- [Benchmarks & Scalability](reference/benchmarks.md)

---

## AI & Machine-Readable Index

AI assistants and coding agents can read the compact index at [`llms.txt`](llms.txt) or the full technical specification at [`llms-full.txt`](llms-full.txt).

---

## Support the Project

If Tonoplast saves your team reconciliation hours, consider [starring the repository on GitHub](https://github.com/tonoplast-labs/tonoplast) — it helps other operations engineers and contributors discover the project.
