# REST API Reference

Tonoplast exposes a FastAPI REST API (`:8000` by default) defined in [`src/tonoplast/api/server.py`](https://github.com/tonoplast-labs/tonoplast/blob/main/src/tonoplast/api/server.py). Interactive Swagger and ReDoc specs run live at `/docs` and `/redoc`.

## Authentication & Guardrails

- **Optional API Key (`TONOPLAST_API_KEY`):** When configured, every `/api/v1/*` route requires either `Authorization: Bearer <key>` or `X-API-Key: <key>` (checked with `hmac.compare_digest`). `/health` stays open for container healthchecks.
- **Upload Size Limit (`TONOPLAST_MAX_UPLOAD_MB`):** Streaming upload cap (default `25` MB); oversized uploads return HTTP `413`.
- **RBAC Write Guard:** Mutation routes (`POST /ingest/...`, `/overrides`, `/workspace/*`) enforce `AuthProvider.can_approve_override(tenant)` and return HTTP `403` for read-only roles.

- **Optional Rate Limit (`TONOPLAST_RATE_LIMIT_PER_MIN`):** A sliding 60-second limit per client IP on `/api/v1/*`, checked before the API key so key guessing is throttled too. Requests over the limit get HTTP `429` with `Retry-After`. It is in-process, so behind a reverse proxy or with several workers, enforce limits at the proxy instead.

- **Optional PII Hashing (`TONOPLAST_PII_COLUMNS`, `TONOPLAST_PII_SALT`):** The listed canonical columns (e.g. `vehicle_lorry_no,carrier_name`) are replaced with keyed HMAC-SHA256 tokens (`PII-<16 hex>`) before CSV and DuckDB persistence. Tokens are deterministic, so joins and duplicate checks still work. A salt is required.
- **CORS (`TONOPLAST_CORS_ORIGINS`):** Optional comma-separated allowed origins.

---

## System & Workspace Endpoints

| Method | Path | Description |
| :--- | :--- | :--- |
| `GET` | `/health` | Engine mode, schema, `session_id`, `demo_mode`, `state_version`, `db_path`, `api_key_enabled`, `max_upload_mb`, discovered plugins, and connectors. |
| `POST` | `/api/v1/workspace/load-demo?extra_asns=480` | Seed synthetic manufacturing demo CSVs into `data_dir` and re-bootstrap DuckDB (`extra_asns` in `0..10000`). |
| `POST` | `/api/v1/workspace/clear?delete_csvs=true` | Reset workspace tables to empty schemas without synthetic rows. |

---

## Ingestion, Templates & Export Endpoints

| Method | Path | Description |
| :--- | :--- | :--- |
| `GET` | `/api/v1/templates?include_examples=false` | Download the 10-sheet `.xlsx` starter workbook (`00_UPLOAD_GUIDE` + 9 canonical tables). |
| `GET` | `/api/v1/templates/{table_name}?format=csv&include_example=false` | Download a blank or 1-row sample template (`format=csv` or `xlsx`). |
| `POST` | `/api/v1/ingest/{table_name}` | Multipart `file` upload (`csv`, `xlsx`, `xlsm`) with optional `explicit_mapping` (JSON header override map or mapping profile), `stock_bucket_mode` (`gross_physical` or `unrestricted_only`), `date_format` (`DD/MM/YYYY` or `MM/DD/YYYY`), and `sheet_name`. Auto-maps headers, normalizes dates/IDs, persists CSV, and syncs DuckDB. Returns `400` on invalid mapping parameters and `422` on parse errors or missing required columns. |
| `GET` | `/api/v1/export/reconciliation` | Download the 6-sheet `.xlsx` reconciliation & audit workbook (`tonoplast_reconciliation_pack.xlsx`). |

```bash
# Upload an ASN spreadsheet with API key authentication
curl -X POST http://localhost:8000/api/v1/ingest/ASN_LINES_RAW \
  -H "X-API-Key: $TONOPLAST_API_KEY" \
  -F "file=@supplier_dispatches.xlsx"

# Download the 6-sheet reconciliation workbook
curl -o tonoplast_reconciliation_pack.xlsx \
  http://localhost:8000/api/v1/export/reconciliation
```

---

## Harmonization, Analytics & Simulation Endpoints

| Method | Path | Description |
| :--- | :--- | :--- |
| `POST` | `/api/v1/harmonize/check` | Preview SKU resolution, UOM normalization, and date parsing without modifying workspace state. |
| `GET` | `/api/v1/summary` | Workspace exposure metrics (`exposure_summary`), `ap_summary`, query latency, and engine telemetry. |
| `GET` | `/api/v1/triage?verdict=&limit=100` | Exception-first ASN triage queue (optional `verdict` filter, `limit` in `1..5000`). |
| `GET` | `/api/v1/inventory` | `vw_inventory_true_atp` rows (`erp_system_on_hand_qty`, `wms_physical_counted_qty`, `phantom_inventory_qty`, `true_pickable_atp_qty`). |
| `GET` | `/api/v1/starvation?shortages_only=false` | Multi-level BOM starvation risk rows from `vw_bom_line_starvation_risk`. |
| `GET` | `/api/v1/ap-discrepancies?verdict=&flagged_only=false&limit=100` | 3-Way AP discrepancy audit (`PO <-> ASN/GRN <-> Supplier Invoice`) flagging `DUPLICATE_INVOICE`, `RATE_ABOVE_PO`, `INVOICE_EXCEEDS_GRN`, `UNMATCHED_PO`, and `SHORT_DELIVERY_VARIANCE`. |
| `POST` | `/api/v1/simulate` | Run session-isolated disruption simulation (`transit_delay_days`, `quarantine_defect_pct`, `demand_surge_multiplier`) and return additive waterfall attribution. |

### `POST /api/v1/harmonize/check` Payload

```json
{
  "raw_sku": "6204ZZ",
  "po_part_num": "ENG-BRG-6204-01",
  "raw_qty": 22,
  "raw_uom": "BOX_100",
  "target_uom": "EA",
  "pack_size_ea": 1.0,
  "unit_weight_kg": 1.0,
  "raw_eta_date": "12/10/2026",
  "supplier_date_fmt": "DD/MM/YYYY"
}
```

### `POST /api/v1/simulate` Payload

```json
{
  "transit_delay_days": 3,
  "quarantine_defect_pct": 0.2,
  "demand_surge_multiplier": 1.25
}
```

Constraints: `transit_delay_days` (`0..30`), `quarantine_defect_pct` (`0.0..1.0`), `demand_surge_multiplier` (`0.5..5.0`).

---

## Planner Override & Cryptographic Audit Endpoints

| Method | Path | Description |
| :--- | :--- | :--- |
| `POST` | `/api/v1/overrides` | Commit a manual SKU/UOM/ETA override to DuckDB and append a SHA-256 hash-chained audit event. |
| `DELETE` | `/api/v1/overrides/{asn_line_id}?user=api_operator` | Revert an approved override and log a `ROLLBACK_REVERT_TO_BASELINE` audit entry. |
| `POST` | `/api/v1/overrides/reset` | Clear all planner overrides and log `SYSTEM_RESET_ALL_OVERRIDES`. |
| `POST` | `/api/v1/alerts/shortages?horizon_hours=48` | Send `CRITICAL_SHORTAGE` events to notification sinks for BOM lines that starve inside the horizon. Each line alerts once until it recovers, so this is safe to call from cron. |

Built-in sinks: set `TONOPLAST_WEBHOOK_URL` (raw JSON payload) and/or `TONOPLAST_SLACK_WEBHOOK_URL` (Slack/Teams `{"text": ...}` message). Override approvals and shortage alerts go to every registered sink. A failing sink is logged and never blocks the request.
| `GET` | `/api/v1/audit` | Verify the sequential SHA-256 hash chain (`chain_valid`) and return all audit ledger rows. |

### `POST /api/v1/overrides` Payload

```json
{
  "asn_line_id": "ASN-L-9011",
  "resolved_part_num": "AXL-HUB-DUC-14",
  "normalized_qty": 600.0,
  "normalized_uom": "EA",
  "normalized_eta_date": "2026-10-12",
  "action": "PLANNER_APPROVED_EXPEDITE",
  "user": "api_operator"
}
```
