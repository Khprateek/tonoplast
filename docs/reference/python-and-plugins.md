# Python SDK & Open Core Plugins

You can embed Tonoplast directly in Python scripts, data pipelines, or custom FastAPI services without launching the web UI server.

## 1. Ingestion & Harmonization Helpers

```python
from tonoplast.ingestion import load_tabular_file, validate_and_prepare_table
from tonoplast.engine.harmonizer import (
    normalize_uom_quantity,
    parse_asn_date,
    resolve_supplier_sku,
)

# Parse CSV/XLSX bytes or path and map columns into a canonical schema
raw_df = load_tabular_file("supplier_asn.xlsx")
report = validate_and_prepare_table(raw_df, target_table="ASN_LINES_RAW")
if not report.is_valid:
    raise ValueError(f"Missing columns: {report.missing_required}")

# Deterministic UOM, date, and SKU utilities
qty_ea = normalize_uom_quantity(2, "CASE_24", "EA")          # -> 48.0
qty_cs = normalize_uom_quantity(1, "CS100", "EA")            # -> 100.0
eta = parse_asn_date("10.12.26", supplier_date_fmt="MM.DD.YY")  # -> date(2026, 10, 12)
part, method, conf = resolve_supplier_sku(
    "6204ZZ",
    po_part_num="ENG-BRG-6204-01",
    catalog_map={"6204ZZ": "ENG-BRG-6204-01"},
)
```

---

## 2. Running `TonoplastClient` Headlessly

```python
from tonoplast.engine import TonoplastClient

client = TonoplastClient(
    data_dir="./workspace_data",
    db_path=":memory:",
    demo_mode=False,
)

client.ingest_table("ASN_LINES_RAW", report.dataframe)
marts = client.compute_analytical_marts()

print("Exposure summary:", marts["financial_roi_mart"])
print("Triage rows:", len(marts["triage_queue"]))

# Export the 6-sheet Excel reconciliation pack
xlsx_bytes = client.export_reconciliation_workbook()
with open("reconciliation_pack.xlsx", "wb") as fh:
    fh.write(xlsx_bytes)

client.close()
```

### Key `TonoplastClient` Methods
- `ingest_table(table_name, df, persist_csv=True)`: Replaces a table in RAM, optionally saves `<table_name>.csv`, and syncs to DuckDB.
- `compute_analytical_marts()`: Evaluates all 6 DuckDB views (`inventory_mart`, `asn_lineage_mart`, `bom_risk_mart`, `financial_roi_mart`, `triage_queue`, `ap_reconciliation_mart`, `telemetry`).
- `compute_simulation_marts(transit_delay_days=0, quarantine_defect_pct=0.0, demand_surge_multiplier=1.0)`: Evaluates session-isolated scenarios and additive waterfall attribution.
- `approve_harmonization_override(...)` / `revert_planner_override(...)` / `get_verified_audit_ledger()`: Manages overrides with sequential SHA-256 hash chaining.
- `export_reconciliation_workbook()`: Builds the 6-sheet `.xlsx` audit workbook in memory.

---

## 3. Open Core Plugin Extension Points (`tonoplast.plugins`)

[`src/tonoplast/engine/plugins.py`](https://github.com/tonoplast-labs/tonoplast/blob/main/src/tonoplast/engine/plugins.py) defines three `Protocol` interfaces discovered automatically at `TonoplastClient` startup via Python `entry_points(group="tonoplast.plugins")`:

1. **`ConnectorPlugin`**: Pulls ERP/EDI tables (`fetch_table(table_name: str, tenant: TenantContext) -> pd.DataFrame`).
2. **`AuthProvider`**: Resolves active `TenantContext` (`current_tenant()`) and enforces write RBAC (`can_approve_override(tenant)`).
3. **`NotificationSink`**: Receives shortage/override payloads (`notify_shortage(payload: dict, tenant: TenantContext)`).

### Packaging an External Plugin

```python
# my_tonoplast_plugin/__init__.py
from tonoplast.engine.plugins import PluginRegistry, TenantContext

class WebhookAlertSink:
    def notify_shortage(self, payload: dict, tenant: TenantContext) -> None:
        # Dispatch alert to Slack, Teams, or webhook endpoint
        print(f"[{tenant.plant_id}] {payload}")

def register(registry: PluginRegistry) -> None:
    registry.register_notification_sink(WebhookAlertSink())
```

Register in the external package's `pyproject.toml`:

```toml
[project.entry-points."tonoplast.plugins"]
my_alerts = "my_tonoplast_plugin:register"
```

Verify active plugins at runtime via `GET /health` (`discovered_plugins`, `connectors`) or `marts["telemetry"]["plugins"]`.

## 4. YAML Rule Packs

Add column-header aliases, UOM synonyms, and mismatch reason-code taxonomies without editing Python. Community defaults ship in `src/tonoplast/rules/` (`00_core_tables.yml`, `01_sap_mb52_me2n.yml`, `02_tallyprime_zoho.yml`, `03_erp_marketplaces.yml`, `10_uom_synonyms.yml`, `20_reason_codes.yml`) and load automatically at startup. Custom packs only add to built-in `TABLE_SCHEMAS` aliases, `UOM_SYNONYM_MAP`, and `REASON_CODE_TAXONOMY`, and built-in rules keep priority.

```yaml
# rules/acme-sap.yml
version: 1
name: acme-sap-profile
column_aliases:
  PURCHASE_ORDER_LINES:
    po_number: ["Einkaufsbeleg"]
    internal_part_num: ["Materialnummer"]
uom_synonyms:
  STK: EA
reason_codes:
  CUSTOM_QC_HOLD:
    category: triage
    severity: warning
    description: Incoming batch held pending dimensional inspection.
    action_hint: Route to metrology lab before release.
```

Point `TONOPLAST_RULE_PACKS` at pack files or directories (separated by `:`, or `;` on Windows) and they load at startup. You can also load them from Python:

```python
from tonoplast.ingestion import load_rule_packs
load_rule_packs(["rules/"])
```

Packs are validated with Pydantic. An unknown version, table, column, severity, or key raises an error instead of being skipped silently.

## 5. PDF Tables (optional extra)

Text-based supplier PDFs (POs, packing slips, dispatch challans) can be imported like CSV/XLSX once the extra is installed:

```bash
pip install "tonoplast[pdf]"
```

```python
from tonoplast.ingestion import load_tabular_file, validate_and_prepare_table
df = load_tabular_file("challan.pdf")      # first table row = header, cells copied verbatim as strings
df.attrs["source_pages"]                    # 1-based PDF page for each row
rep = validate_and_prepare_table(df, "ASN_LINES_RAW")
```

`POST /api/v1/ingest/{table_name}` and the Import tab accept `.pdf` uploads the same way. Extraction is purely deterministic (`pdfplumber`, MIT): no OCR, no LLM, no arithmetic. Scanned or image-only PDFs return a "No tables found" error. Without the extra, PDF uploads return a 400 error with the install hint.
