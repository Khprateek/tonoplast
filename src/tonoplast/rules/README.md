# Tonoplast YAML Rule Packs (5-Minute ERP Contribution Guide)

You **do not need to write Python or touch DuckDB SQL** to add support for a new ERP export, regional header language, marketplace CSV, or UOM synonym. Tonoplast loads every `*.yml` pack in `src/tonoplast/rules/` automatically and validates it with Pydantic (`src/tonoplast/engine/rule_schema.py`).

> **Rule:** Never include real customer names, proprietary vendor pricing, or private SKU lists. Use generic ERP export column names and synthetic examples only.

---

## 1. Where Existing Packs Live

- `00_core_tables.yml` — Core canonical column aliases across all 9 uploadable tables
- `01_sap_mb52_me2n.yml` — SAP `MB52` / `ME2N` aliases
- `02_tallyprime_zoho.yml` — TallyPrime & Zoho Inventory aliases
- `03_erp_marketplaces.yml` — Odoo, ERPNext, NetSuite, Dynamics 365, Shopify, Amazon FBA aliases
- `10_uom_synonyms.yml` — Unit-of-measure synonyms (`PCS -> EA`, `KGS -> KG`, `CTNS -> CTN`, etc.)
- `20_reason_codes.yml` — Exception triage & 3-Way AP audit reason-code metadata

---

## 2. YAML Rule Pack Format

```yaml
version: 1
name: my-erp-or-region-pack
column_aliases:
  PURCHASE_ORDER_LINES:
    po_number: ["Einkaufsbeleg", "Belegnummer"]
    internal_part_num: ["Materialnummer"]
    ordered_qty: ["Bestellmenge"]
    ordered_uom: ["Bestellmengeneinheit"]
uom_synonyms:
  STK: EA
  KARTON: CTN
```

Notes:
- **Header normalization:** Tonoplast automatically lowercases and collapses spaces/punctuation to underscores (`"Vendor Code"` → `vendor_code`). You can still write natural header names in YAML; `rule_packs.py` normalizes them on load.
- **Priority:** Built-in core aliases and synonyms keep priority over added pack entries.
- **Categories for `reason_codes` (optional):** `triage`, `ap`, `sku_resolution`, `ingestion` with severity `info`, `warning`, or `critical`.

---

## 3. Canonical Tables & Columns Reference

| Table | Required Columns | Other Common Canonical Columns |
| :--- | :--- | :--- |
| `ASN_LINES_RAW` | `po_number_ref`, `raw_supplier_sku`, `raw_shipped_qty`, `raw_shipped_uom` | `asn_line_id`, `asn_number`, `supplier_id`, `po_line_number_ref`, `raw_shipment_date`, `raw_eta_date`, `carrier_name`, `vehicle_lorry_no` |
| `PURCHASE_ORDER_LINES` | `po_number`, `internal_part_num`, `ordered_qty` | `po_line_id`, `line_number`, `supplier_id`, `ordered_uom`, `unit_price`, `order_date`, `promised_delivery_date`, `po_line_status` |
| `ITEM_MASTER` | `internal_part_num`, `part_description`, `base_uom` | `part_category`, `standard_pack_size_ea`, `unit_weight_kg`, `standard_cost`, `safety_stock_qty`, `planned_lead_time_days`, `criticality_class` |
| `WAREHOUSE_INVENTORY_LEDGER` | `internal_part_num`, `wms_physical_counted_qty` | `ledger_id`, `facility_code`, `storage_bin_id`, `erp_system_on_hand_qty`, `allocated_to_prod_qty`, `quality_hold_qty` |
| `BILL_OF_MATERIALS` | `parent_part_num`, `component_part_num`, `qty_per_assembly` | `bom_id`, `scrap_allowance_pct`, `bom_level`, `assembly_station_code` |
| `PRODUCTION_SCHEDULES` | `assembly_line_id`, `parent_part_num`, `planned_output_units` | `schedule_id`, `assembly_line_name`, `finished_unit_value`, `downtime_burn_rate_hr`, `schedule_status` |
| `SUPPLIER_MASTER` | `supplier_id`, `supplier_name` | `tier_level`, `industrial_cluster`, `state_code`, `integration_channel`, `default_date_format`, `historical_otd_rate`, `avg_lead_time_drift_days` |
| `SUPPLIER_CATALOG_CROSS_REF` | `supplier_id`, `supplier_part_num`, `internal_part_num` | `cross_ref_id`, `clean_supplier_part_num`, `mapping_confidence`, `is_active` |
| `SUPPLIER_INVOICES` | `invoice_number`, `po_number_ref`, `billed_qty`, `billed_unit_price` | `invoice_line_id`, `invoice_date`, `supplier_id`, `po_line_number_ref`, `grn_number_ref`, `raw_supplier_sku`, `billed_uom`, `billed_line_amount`, `grn_received_qty`, `invoice_status` |

---

## 4. Test Your Change in 2 Commands

If you are editing an existing pack (e.g. `01_sap_mb52_me2n.yml`, `03_erp_marketplaces.yml`, or `10_uom_synonyms.yml`), or testing a custom pack locally via `TONOPLAST_RULE_PACKS`:

```bash
# 1. Validate rule pack schema & bundled rule-pack loading
pytest -v tests/test_rule_packs.py tests/test_ingestion_and_api.py

# 2. Validate an anonymized sample CSV against the target table
tonoplast validate path/to/anonymized_sample.csv --table PURCHASE_ORDER_LINES
```

> **Note for new `.yml` files:** `tests/test_rule_packs.py` checks the bundled pack list in `test_bundled_community_rule_packs_and_meipass_resolution`. If you add a brand-new `.yml` file under `src/tonoplast/rules/`, update that test list and add a round-trip test in `tests/test_ingestion_and_api.py`.
