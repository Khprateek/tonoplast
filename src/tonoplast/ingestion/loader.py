"""
CSV and Excel ingestion pipeline with column auto-mapping and schema validation.

Enables plants using Tonoplast Community to upload supplier dispatch sheets (ASN CSV/XLSX),
purchase order exports, warehouse cycle counts, BOMs, item masters, and schedules without
requiring proprietary ERP connectors.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from io import BytesIO
import json
import math
from pathlib import Path
import re
from typing import Any, BinaryIO, Dict, List, Optional, Tuple
import pandas as pd

from tonoplast.engine.harmonizer import parse_asn_date


TABLE_SCHEMAS: Dict[str, Dict[str, Any]] = {
    "ASN_LINES_RAW": {
        "required": ["po_number_ref", "raw_supplier_sku", "raw_shipped_qty", "raw_shipped_uom"],
        "defaults": {
            "asn_line_id": lambda i: f"ASN-UPL-{i + 1:05d}",
            "asn_number": lambda i: f"ASN-BATCH-{i + 1:05d}",
            "supplier_id": "UNSPECIFIED",
            "po_line_number_ref": 1,
            "raw_shipment_date": "",
            "raw_eta_date": "",
            "carrier_name": "Standard Carrier",
            "vehicle_lorry_no": "N/A",
            "source_format": "CSV_XLSX_UPLOAD",
            "legacy_etl_status": "PENDING_RECON",
            "anomaly_type": "SUPPLIER_DISPATCH_UPLOAD",
            "ingested_at": lambda _: datetime.now(),
        },
        "aliases": {
            "asn_line_id": ["asn_line_id", "line_id", "dispatch_line_id"],
            "asn_number": ["asn_number", "asn_no", "asn", "dispatch_no", "shipment_id", "waybill", "inbound_shipment_id"],
            "supplier_id": ["supplier_id", "vendor_id", "vendor_code", "supplier_code"],
            "po_number_ref": ["po_number_ref", "po_number", "po_no", "po", "purchase_order"],
            "po_line_number_ref": ["po_line_number_ref", "po_line", "line_number", "line_no", "po_item", "item_no", "line_item"],
            "raw_supplier_sku": [
                "raw_supplier_sku",
                "supplier_sku",
                "vendor_sku",
                "part_number",
                "sku",
                "item_code",
                "merchant_sku",
                "msku",
                "seller_sku",
                "variant_sku",
            ],
            "raw_shipped_qty": [
                "raw_shipped_qty",
                "shipped_qty",
                "qty",
                "quantity",
                "dispatch_qty",
                "quantity_shipped",
                "units_shipped",
            ],
            "raw_shipped_uom": ["raw_shipped_uom", "shipped_uom", "uom", "unit", "pack_unit"],
            "raw_shipment_date": ["raw_shipment_date", "ship_date", "dispatch_date"],
            "raw_eta_date": ["raw_eta_date", "eta_date", "eta", "expected_delivery", "delivery_date"],
            "carrier_name": ["carrier_name", "carrier", "transporter", "logistics_partner"],
            "vehicle_lorry_no": ["vehicle_lorry_no", "vehicle_no", "truck_no", "lorry_no"],
            "source_format": ["source_format", "channel", "format"],
            "legacy_etl_status": ["legacy_etl_status", "erp_status", "etl_status"],
            "anomaly_type": ["anomaly_type", "defect_type", "reason"],
        },
    },
    "ITEM_MASTER": {
        "required": ["internal_part_num", "part_description", "base_uom"],
        "defaults": {
            "part_category": "GENERAL",
            "standard_pack_size_ea": 1.0,
            "unit_weight_kg": 1.0,
            "standard_cost": 0.0,
            "safety_stock_qty": 0.0,
            "planned_lead_time_days": 7.0,
            "criticality_class": "B",
        },
        "aliases": {
            "internal_part_num": ["internal_part_num", "part_num", "part_no", "sku", "material_code", "material", "item_code", "stock_item"],
            "part_description": ["part_description", "description", "part_name", "material_desc", "item_name"],
            "part_category": ["part_category", "category", "commodity"],
            "base_uom": ["base_uom", "uom", "base_unit", "unit"],
            "standard_pack_size_ea": ["standard_pack_size_ea", "pack_size", "std_pack"],
            "unit_weight_kg": ["unit_weight_kg", "weight_kg", "unit_weight"],
            "standard_cost": ["standard_cost", "standard_cost_inr", "unit_cost", "cost"],
            "safety_stock_qty": ["safety_stock_qty", "safety_stock"],
            "planned_lead_time_days": ["planned_lead_time_days", "lead_time_days", "lead_time"],
            "criticality_class": ["criticality_class", "abc_class", "criticality"],
        },
    },
    "BILL_OF_MATERIALS": {
        "required": ["parent_part_num", "component_part_num", "qty_per_assembly"],
        "defaults": {
            "bom_id": lambda i: f"BOM-UPL-{i + 1:05d}",
            "scrap_allowance_pct": 0.0,
            "bom_level": 1,
            "assembly_station_code": "STN-MAIN",
        },
        "aliases": {
            "bom_id": ["bom_id", "id"],
            "parent_part_num": ["parent_part_num", "parent_sku", "parent_part", "assembly_part"],
            "component_part_num": ["component_part_num", "component_sku", "child_part", "component"],
            "qty_per_assembly": ["qty_per_assembly", "qty_per", "bom_qty", "usage_qty"],
            "scrap_allowance_pct": ["scrap_allowance_pct", "scrap_pct", "scrap"],
            "bom_level": ["bom_level", "level"],
            "assembly_station_code": ["assembly_station_code", "station", "work_center"],
        },
    },
    "PURCHASE_ORDER_LINES": {
        "required": ["po_number", "internal_part_num", "ordered_qty"],
        "defaults": {
            "po_line_id": lambda i: f"PO-UPL-{i + 1:05d}",
            "line_number": 1,
            "supplier_id": "UNSPECIFIED",
            "ordered_uom": "EA",
            "unit_price": 0.0,
            "order_date": None,
            "promised_delivery_date": None,
            "po_line_status": "OPEN",
        },
        "aliases": {
            "po_line_id": ["po_line_id"],
            "po_number": [
                "po_number", "po_no", "po", "purchasing_document", "purchase_order",
                "order_reference", "po_reference",
                "document_number", "purchase_order_number",
            ],
            "line_number": ["line_number", "po_line", "line_no", "po_item", "item_no", "line_item"],
            "supplier_id": [
                "supplier_id", "vendor_id", "vendor_name", "supplier", "vendor",
                "vendor_account", "supplier_account",
            ],
            "internal_part_num": [
                "internal_part_num",
                "part_num",
                "sku",
                "material_code",
                "material",
                "stock_item",
                "item_name",
                "product",
                "item_code",
                "item",
                "item_number",
            ],
            "ordered_qty": [
                "ordered_qty", "order_qty", "qty", "open_quantity", "quantity_ordered", "product_qty",
                "quantity", "ordered", "ordered_quantity",
            ],
            "ordered_uom": [
                "ordered_uom", "uom", "unit", "order_unit", "product_uom", "purchase_uom", "stock_uom",
                "units", "purchase_unit",
            ],
            "unit_price": ["unit_price", "unit_price_inr", "price"],
            "order_date": ["order_date"],
            "promised_delivery_date": [
                "promised_delivery_date", "promised_date", "due_date", "delivery_date",
                "scheduled_date", "required_by",
                "expected_receipt_date", "requested_receipt_date", "confirmed_delivery_date",
            ],
            "po_line_status": ["po_line_status", "status"],
        },
    },
    "WAREHOUSE_INVENTORY_LEDGER": {
        "required": ["internal_part_num", "wms_physical_counted_qty"],
        "defaults": {
            "ledger_id": lambda i: f"INV-UPL-{i + 1:05d}",
            "facility_code": "PLANT-1-STORE",
            "storage_bin_id": "BIN-DEFAULT",
            "erp_system_on_hand_qty": 0.0,
            "allocated_to_prod_qty": 0.0,
            "quality_hold_qty": 0.0,
            "last_cycle_count_ts": lambda _: datetime.now(),
        },
        "aliases": {
            "ledger_id": ["ledger_id"],
            "facility_code": [
                "facility_code",
                "plant",
                "warehouse",
                "site",
                "location_code",
                "fulfillment_center",
                "fulfillment_center_id",
            ],
            "storage_bin_id": [
                "storage_bin_id",
                "bin_id",
                "bin",
                "storage_location",
                "location",
                "bin_code",
                "bin_number",
            ],
            "internal_part_num": [
                "internal_part_num",
                "part_num",
                "sku",
                "material_code",
                "material",
                "stock_item",
                "item_name",
                "product",
                "item_code",
                "item",
                "item_number",
                "variant_sku",
                "merchant_sku",
                "msku",
                "seller_sku",
            ],
            "erp_system_on_hand_qty": [
                "erp_system_on_hand_qty",
                "erp_on_hand",
                "book_qty",
                "projected_qty",
                "available_quantity",
                "forecasted_quantity",
                "available_physical",
                "total_available",
            ],
            "wms_physical_counted_qty": [
                "wms_physical_counted_qty",
                "physical_qty",
                "wms_qty",
                "counted_qty",
                "unrestricted",
                "closing_balance",
                "on_hand_quantity",
                "actual_qty",
                "balance_qty",
                "on_hand",
                "physical_inventory",
                "qty_on_hand",
                "available",
                "fulfillable_quantity",
                "afn_fulfillable_quantity",
            ],
            "allocated_to_prod_qty": [
                "allocated_to_prod_qty",
                "allocated_qty",
                "reserved_qty",
                "committed",
                "reserved_quantity",
                "afn_reserved_quantity",
            ],
            "quality_hold_qty": [
                "quality_hold_qty",
                "hold_qty",
                "quarantine_qty",
                "in_quality_insp",
                "unavailable",
                "unsellable_quantity",
                "afn_unsellable_quantity",
            ],
        },
    },
    "PRODUCTION_SCHEDULES": {
        "required": ["assembly_line_id", "parent_part_num", "planned_output_units"],
        "defaults": {
            "schedule_id": lambda i: f"SCH-UPL-{i + 1:04d}",
            "assembly_line_name": lambda i: f"Assembly Line {i + 1}",
            "scheduled_start_ts": lambda _: datetime.now(),
            "scheduled_end_ts": lambda _: datetime.now(),
            "finished_unit_value": 0.0,
            "downtime_burn_rate_hr": 0.0,
            "schedule_status": "SCHEDULED_ACTIVE",
        },
        "aliases": {
            "schedule_id": ["schedule_id"],
            "assembly_line_id": ["assembly_line_id", "line_id", "line"],
            "assembly_line_name": ["assembly_line_name", "line_name"],
            "parent_part_num": ["parent_part_num", "parent_sku", "finished_sku", "product_sku"],
            "planned_output_units": ["planned_output_units", "planned_units", "target_qty"],
            "finished_unit_value": ["finished_unit_value", "finished_unit_value_inr", "unit_value", "sales_price"],
            "downtime_burn_rate_hr": ["downtime_burn_rate_hr", "downtime_burn_rate_inr_hr", "burn_rate_hr", "downtime_cost_hr"],
            "schedule_status": ["schedule_status", "status"],
        },
    },
    "SUPPLIER_MASTER": {
        "required": ["supplier_id", "supplier_name"],
        "defaults": {
            "tier_level": "TIER_2",
            "industrial_cluster": "LOCAL",
            "state_code": "NA",
            "integration_channel": "CSV_UPLOAD",
            "default_date_format": "YYYY-MM-DD",
            "historical_otd_rate": 0.85,
            "avg_lead_time_drift_days": 2.0,
        },
        "aliases": {
            "supplier_id": ["supplier_id", "vendor_id", "vendor_code"],
            "supplier_name": ["supplier_name", "vendor_name", "name"],
            "tier_level": ["tier_level", "tier"],
            "industrial_cluster": ["industrial_cluster", "cluster", "region"],
            "state_code": ["state_code", "state"],
            "integration_channel": ["integration_channel", "channel"],
            "default_date_format": ["default_date_format", "date_format"],
            "historical_otd_rate": ["historical_otd_rate", "otd_rate"],
            "avg_lead_time_drift_days": ["avg_lead_time_drift_days", "lead_time_drift"],
        },
    },
    "SUPPLIER_CATALOG_CROSS_REF": {
        "required": ["supplier_id", "supplier_part_num", "internal_part_num"],
        "defaults": {
            "cross_ref_id": lambda i: f"XREF-UPL-{i + 1:05d}",
            "clean_supplier_part_num": "",
            "mapping_confidence": 0.95,
            "is_active": True,
            "effective_date": lambda _: datetime.now().strftime("%Y-%m-%d"),
        },
        "aliases": {
            "cross_ref_id": ["cross_ref_id"],
            "supplier_id": ["supplier_id", "vendor_id"],
            "supplier_part_num": ["supplier_part_num", "vendor_sku", "raw_supplier_sku"],
            "clean_supplier_part_num": ["clean_supplier_part_num"],
            "internal_part_num": ["internal_part_num", "part_num", "sku"],
            "mapping_confidence": ["mapping_confidence", "confidence"],
            "is_active": ["is_active", "active"],
        },
    },
    "SUPPLIER_INVOICES": {
        "required": ["invoice_number", "po_number_ref", "billed_qty", "billed_unit_price"],
        "defaults": {
            "invoice_line_id": lambda i: f"INV-LINE-{i + 1:05d}",
            "invoice_date": None,
            "supplier_id": "UNSPECIFIED",
            "po_line_number_ref": 1,
            "grn_number_ref": "",
            "raw_supplier_sku": "",
            "billed_uom": "EA",
            "billed_line_amount": 0.0,
            "grn_received_qty": None,
            "invoice_status": "PENDING_AP_AUDIT",
            "ingested_at": lambda _: datetime.now(),
        },
        "aliases": {
            "invoice_line_id": ["invoice_line_id", "bill_line_id", "inv_line_id"],
            "invoice_number": ["invoice_number", "invoice_no", "inv_no", "bill_no", "bill_number", "vendor_invoice_no", "document_no"],
            "invoice_date": ["invoice_date", "bill_date", "inv_date", "posting_date"],
            "supplier_id": ["supplier_id", "vendor_id", "vendor_code", "supplier_code"],
            "po_number_ref": ["po_number_ref", "po_number", "po_no", "po", "purchasing_document"],
            "po_line_number_ref": ["po_line_number_ref", "po_line", "line_number", "line_no"],
            "grn_number_ref": ["grn_number_ref", "grn_no", "grn_number", "receipt_no", "asn_number", "asn_no"],
            "raw_supplier_sku": ["raw_supplier_sku", "supplier_sku", "vendor_sku", "part_number", "sku", "material", "item_code"],
            "billed_qty": ["billed_qty", "invoice_qty", "invoiced_qty", "qty", "quantity", "billed_quantity"],
            "billed_uom": ["billed_uom", "uom", "unit", "invoice_uom"],
            "billed_unit_price": ["billed_unit_price", "unit_price", "invoice_rate", "rate", "price"],
            "billed_line_amount": ["billed_line_amount", "line_amount", "invoice_amount", "amount", "total_amount", "net_amount"],
            "grn_received_qty": ["grn_received_qty", "grn_qty", "received_qty", "accepted_qty"],
            "invoice_status": ["invoice_status", "status", "payment_status"],
        },
    },
}

TEMPLATE_TABLE_ORDER: Tuple[str, ...] = (
    "ITEM_MASTER",
    "SUPPLIER_MASTER",
    "SUPPLIER_CATALOG_CROSS_REF",
    "BILL_OF_MATERIALS",
    "WAREHOUSE_INVENTORY_LEDGER",
    "PURCHASE_ORDER_LINES",
    "PRODUCTION_SCHEDULES",
    "ASN_LINES_RAW",
    "SUPPLIER_INVOICES",
)

TABLE_DESCRIPTIONS: Dict[str, str] = {
    "ITEM_MASTER": "Canonical internal SKUs, base UOMs, standard pack sizes, unit weights, and costs.",
    "SUPPLIER_MASTER": "Vendor directory, tier levels, date formats (DD/MM/YYYY vs MM/DD/YYYY), and OTD baseline.",
    "SUPPLIER_CATALOG_CROSS_REF": "Optional mapping from vendor catalog aliases to canonical internal part numbers.",
    "BILL_OF_MATERIALS": "Single- or multi-level parent-to-component BOM structure with scrap allowance.",
    "WAREHOUSE_INVENTORY_LEDGER": "Physical WMS cycle counts vs ERP book balances, allocations, and QA quarantine holds.",
    "PURCHASE_ORDER_LINES": "Open commercial PO lines used to validate inbound ASN quantities and unit prices.",
    "PRODUCTION_SCHEDULES": "Active production/assembly schedules driving gross burn rate and stoppage exposure.",
    "ASN_LINES_RAW": "Raw inbound supplier dispatch notices (ASNs) queued for SKU/UOM/date harmonization.",
    "SUPPLIER_INVOICES": "Vendor invoices/bills audited 3-way against PO rates, GRN/ASN receipts, and duplicates.",
}

_NUMERIC_COLUMNS_BY_TABLE: Dict[str, Tuple[str, ...]] = {
    "ASN_LINES_RAW": ("raw_shipped_qty",),
    "PURCHASE_ORDER_LINES": ("ordered_qty", "unit_price"),
    "PRODUCTION_SCHEDULES": ("planned_output_units", "finished_unit_value", "downtime_burn_rate_hr"),
    "BILL_OF_MATERIALS": ("qty_per_assembly", "scrap_allowance_pct"),
    "ITEM_MASTER": (
        "standard_pack_size_ea",
        "unit_weight_kg",
        "standard_cost",
        "safety_stock_qty",
        "planned_lead_time_days",
    ),
    "SUPPLIER_MASTER": ("historical_otd_rate", "avg_lead_time_drift_days"),
    "SUPPLIER_CATALOG_CROSS_REF": ("mapping_confidence",),
    "WAREHOUSE_INVENTORY_LEDGER": (
        "erp_system_on_hand_qty",
        "wms_physical_counted_qty",
        "allocated_to_prod_qty",
        "quality_hold_qty",
    ),
    "SUPPLIER_INVOICES": ("billed_qty", "billed_unit_price", "billed_line_amount"),
}

_OPTIONAL_NUMERIC_COLUMNS_BY_TABLE: Dict[str, Tuple[str, ...]] = {
    "SUPPLIER_INVOICES": ("grn_received_qty",),
}

_INT_COLUMNS_BY_TABLE: Dict[str, Tuple[str, ...]] = {
    "ASN_LINES_RAW": ("po_line_number_ref",),
    "PURCHASE_ORDER_LINES": ("line_number",),
    "BILL_OF_MATERIALS": ("bom_level",),
    "SUPPLIER_INVOICES": ("po_line_number_ref",),
}

_DATE_COLUMNS_BY_TABLE: Dict[str, Tuple[str, ...]] = {
    "PURCHASE_ORDER_LINES": ("order_date", "promised_delivery_date"),
    "SUPPLIER_CATALOG_CROSS_REF": ("effective_date",),
    "SUPPLIER_INVOICES": ("invoice_date",),
}

_TIMESTAMP_COLUMNS_BY_TABLE: Dict[str, Tuple[str, ...]] = {
    "ASN_LINES_RAW": ("ingested_at",),
    "WAREHOUSE_INVENTORY_LEDGER": ("last_cycle_count_ts",),
    "PRODUCTION_SCHEDULES": ("scheduled_start_ts", "scheduled_end_ts"),
    "SUPPLIER_INVOICES": ("ingested_at",),
}

_BOOL_COLUMNS_BY_TABLE: Dict[str, Tuple[str, ...]] = {
    "SUPPLIER_CATALOG_CROSS_REF": ("is_active",),
}

_STRING_ID_COLUMNS_BY_TABLE: Dict[str, Tuple[str, ...]] = {
    "ASN_LINES_RAW": (
        "asn_line_id",
        "asn_number",
        "supplier_id",
        "po_number_ref",
        "raw_supplier_sku",
        "raw_shipped_uom",
        "raw_shipment_date",
        "raw_eta_date",
        "carrier_name",
        "vehicle_lorry_no",
        "source_format",
        "legacy_etl_status",
        "anomaly_type",
    ),
    "ITEM_MASTER": (
        "internal_part_num",
        "part_description",
        "part_category",
        "base_uom",
        "criticality_class",
    ),
    "BILL_OF_MATERIALS": (
        "bom_id",
        "parent_part_num",
        "component_part_num",
        "assembly_station_code",
    ),
    "PURCHASE_ORDER_LINES": (
        "po_line_id",
        "po_number",
        "supplier_id",
        "internal_part_num",
        "ordered_uom",
        "po_line_status",
    ),
    "WAREHOUSE_INVENTORY_LEDGER": (
        "ledger_id",
        "facility_code",
        "storage_bin_id",
        "internal_part_num",
    ),
    "PRODUCTION_SCHEDULES": (
        "schedule_id",
        "assembly_line_id",
        "assembly_line_name",
        "parent_part_num",
        "schedule_status",
    ),
    "SUPPLIER_MASTER": (
        "supplier_id",
        "supplier_name",
        "tier_level",
        "industrial_cluster",
        "state_code",
        "integration_channel",
        "default_date_format",
    ),
    "SUPPLIER_CATALOG_CROSS_REF": (
        "cross_ref_id",
        "supplier_id",
        "supplier_part_num",
        "clean_supplier_part_num",
        "internal_part_num",
    ),
    "SUPPLIER_INVOICES": (
        "invoice_line_id",
        "invoice_number",
        "supplier_id",
        "po_number_ref",
        "grn_number_ref",
        "raw_supplier_sku",
        "billed_uom",
        "invoice_status",
    ),
}

STOCK_BUCKET_MODES: Dict[str, str] = {
    "gross_physical": "Gross Physical Count (QA hold subtracted from physical stock)",
    "unrestricted_only": "Unrestricted Stock Only (QA hold is disjoint, e.g. SAP MB52 Unrestricted)",
}

_STOCK_BUCKET_ALIASES: Dict[str, str] = {
    "gross": "gross_physical",
    "gross_physical": "gross_physical",
    "gross_count": "gross_physical",
    "unrestricted": "unrestricted_only",
    "unrestricted_only": "unrestricted_only",
    "disjoint_unrestricted": "unrestricted_only",
}


def normalize_stock_bucket_mode(mode: str | None) -> str:
    """Validate and normalize inventory stock-bucket interpretation mode."""
    if mode is None or not str(mode).strip():
        return "gross_physical"
    normalized = _STOCK_BUCKET_ALIASES.get(str(mode).strip().lower())
    if not normalized:
        supported = ", ".join(sorted(STOCK_BUCKET_MODES.keys()))
        raise ValueError(f"Unsupported stock_bucket_mode '{mode}'. Expected one of: {supported}")
    return normalized

_TEMPLATE_EXAMPLE_ROWS: Dict[str, Dict[str, Any]] = {
    "ITEM_MASTER": {
        "internal_part_num": "PART-001",
        "part_description": "Deep Groove Ball Bearing 6204",
        "part_category": "MECHANICAL",
        "base_uom": "EA",
        "standard_pack_size_ea": 100.0,
        "unit_weight_kg": 0.12,
        "standard_cost": 250.0,
        "safety_stock_qty": 500.0,
        "planned_lead_time_days": 7.0,
        "criticality_class": "A",
    },
    "SUPPLIER_MASTER": {
        "supplier_id": "SUP-001",
        "supplier_name": "Precision Components Pvt Ltd",
        "tier_level": "TIER_1",
        "industrial_cluster": "WEST",
        "state_code": "MH",
        "integration_channel": "CSV_UPLOAD",
        "default_date_format": "YYYY-MM-DD",
        "historical_otd_rate": 0.92,
        "avg_lead_time_drift_days": 1.0,
    },
    "SUPPLIER_CATALOG_CROSS_REF": {
        "cross_ref_id": "XREF-0001",
        "supplier_id": "SUP-001",
        "supplier_part_num": "6204ZZ-BOX",
        "clean_supplier_part_num": "6204ZZBOX",
        "internal_part_num": "PART-001",
        "mapping_confidence": 0.98,
        "is_active": True,
    },
    "BILL_OF_MATERIALS": {
        "bom_id": "BOM-0001",
        "parent_part_num": "ASSY-MOTOR-01",
        "component_part_num": "PART-001",
        "qty_per_assembly": 2.0,
        "scrap_allowance_pct": 0.02,
        "bom_level": 1,
        "assembly_station_code": "LINE-1",
    },
    "WAREHOUSE_INVENTORY_LEDGER": {
        "ledger_id": "INV-0001",
        "facility_code": "PLANT-1-STORE",
        "storage_bin_id": "BIN-A01",
        "internal_part_num": "PART-001",
        "erp_system_on_hand_qty": 1000.0,
        "wms_physical_counted_qty": 950.0,
        "allocated_to_prod_qty": 200.0,
        "quality_hold_qty": 50.0,
    },
    "PURCHASE_ORDER_LINES": {
        "po_line_id": "PO-LINE-0001",
        "po_number": "PO-2026-0001",
        "line_number": 1,
        "supplier_id": "SUP-001",
        "internal_part_num": "PART-001",
        "ordered_qty": 1000.0,
        "ordered_uom": "EA",
        "unit_price": 250.0,
        "order_date": "2026-10-01",
        "promised_delivery_date": "2026-10-12",
        "po_line_status": "OPEN",
    },
    "PRODUCTION_SCHEDULES": {
        "schedule_id": "SCH-0001",
        "assembly_line_id": "LINE-1",
        "assembly_line_name": "Main Assembly Line 1",
        "parent_part_num": "ASSY-MOTOR-01",
        "planned_output_units": 500.0,
        "finished_unit_value": 25000.0,
        "downtime_burn_rate_hr": 500000.0,
        "schedule_status": "SCHEDULED_ACTIVE",
    },
    "ASN_LINES_RAW": {
        "asn_line_id": "ASN-LINE-0001",
        "asn_number": "ASN-2026-0001",
        "supplier_id": "SUP-001",
        "po_number_ref": "PO-2026-0001",
        "po_line_number_ref": 1,
        "raw_supplier_sku": "6204ZZ-BOX",
        "raw_shipped_qty": 10.0,
        "raw_shipped_uom": "BOX_100",
        "raw_shipment_date": "2026-10-10",
        "raw_eta_date": "2026-10-12",
        "carrier_name": "BlueDart Freight",
        "vehicle_lorry_no": "MH-12-AB-1234",
        "source_format": "CSV_UPLOAD",
        "legacy_etl_status": "PENDING_RECON",
        "anomaly_type": "SUPPLIER_DISPATCH_UPLOAD",
    },
    "SUPPLIER_INVOICES": {
        "invoice_line_id": "INV-LINE-00001",
        "invoice_number": "VINV-2026-0001",
        "invoice_date": "2026-10-13",
        "supplier_id": "SUP-001",
        "po_number_ref": "PO-2026-0001",
        "po_line_number_ref": 1,
        "grn_number_ref": "ASN-2026-0001",
        "raw_supplier_sku": "6204ZZ-BOX",
        "billed_qty": 10.0,
        "billed_uom": "BOX_100",
        "billed_unit_price": 25000.0,
        "billed_line_amount": 250000.0,
        "grn_received_qty": 1000.0,
        "invoice_status": "PENDING_AP_AUDIT",
    },
}


@dataclass
class IngestionReport:
    """Structured result of parsing, mapping, and validating an inbound file."""

    table_name: str
    rows_loaded: int
    mapped_columns: Dict[str, str]
    missing_required: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    dataframe: pd.DataFrame = field(default_factory=pd.DataFrame)

    @property
    def is_valid(self) -> bool:
        return len(self.missing_required) == 0 and self.rows_loaded > 0


def _normalize_header(col: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(col).strip().lower()).strip("_")


def _is_excel_filename(name: str) -> bool:
    return name.lower().endswith((".xlsx", ".xlsm", ".xls"))


def list_excel_sheets(source: str | Path | bytes | BinaryIO, filename: str | None = None) -> List[str]:
    """Return worksheet names for Excel files, or an empty list for CSV files."""
    name = filename or (str(source) if isinstance(source, (str, Path)) else "upload.csv")
    if not _is_excel_filename(name):
        return []
    import openpyxl

    if isinstance(source, bytes):
        wb = openpyxl.load_workbook(BytesIO(source), read_only=True, data_only=True)
    else:
        if hasattr(source, "seek"):
            source.seek(0)
        wb = openpyxl.load_workbook(source, read_only=True, data_only=True)
    try:
        return list(wb.sheetnames)
    finally:
        wb.close()


def _read_csv_with_fallback(source: str | Path | bytes | BinaryIO) -> pd.DataFrame:
    last_exc: Exception | None = None
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            buf: Any = BytesIO(source) if isinstance(source, bytes) else source
            if hasattr(buf, "seek"):
                buf.seek(0)
            df = pd.read_csv(buf, encoding=enc, dtype=str)
            if len(df.columns) == 1:
                header_text = str(df.columns[0])
                for sep in (";", "\t"):
                    if sep in header_text:
                        sep_buf: Any = BytesIO(source) if isinstance(source, bytes) else source
                        if hasattr(sep_buf, "seek"):
                            sep_buf.seek(0)
                        alt_df = pd.read_csv(sep_buf, encoding=enc, sep=sep, dtype=str)
                        if len(alt_df.columns) > 1:
                            return alt_df
            return df
        except UnicodeDecodeError as exc:
            last_exc = exc
            continue
    if isinstance(source, bytes):
        return pd.read_csv(BytesIO(source), dtype=str)
    if hasattr(source, "seek"):
        source.seek(0)
    try:
        return pd.read_csv(source, dtype=str)
    except Exception:
        if last_exc is not None:
            raise last_exc
        raise


def load_tabular_file(
    source: str | Path | bytes | BinaryIO,
    filename: str | None = None,
    sheet_name: str | int = 0,
) -> pd.DataFrame:
    """Loads a CSV or Excel (.xlsx/.xlsm) file into a Pandas DataFrame preserving string ERP IDs."""
    name = filename or (str(source) if isinstance(source, (str, Path)) else "upload.csv")
    if _is_excel_filename(name):
        if isinstance(source, bytes):
            return pd.read_excel(BytesIO(source), sheet_name=sheet_name, engine="openpyxl", dtype=str)
        if hasattr(source, "seek"):
            source.seek(0)
        return pd.read_excel(source, sheet_name=sheet_name, engine="openpyxl", dtype=str)
    return _read_csv_with_fallback(source)


def get_all_canonical_columns(table_name: str) -> List[str]:
    """Return ordered canonical column names (required, aliased, and defaulted) for a table."""
    table_key = table_name.upper()
    if table_key not in TABLE_SCHEMAS:
        raise ValueError(f"Unsupported target table '{table_name}'")
    schema = TABLE_SCHEMAS[table_key]
    ordered: List[str] = []
    for col in (*schema["required"], *schema["aliases"].keys(), *schema["defaults"].keys()):
        if col not in ordered:
            ordered.append(col)
    return ordered


def _resolve_column_mapping(
    df: pd.DataFrame,
    target_table: str,
    explicit_mapping: Dict[str, str] | None = None,
) -> Tuple[Dict[str, str], List[str]]:
    """Resolve 1-to-1 source->canonical column mappings without producing duplicate target columns."""
    table_key = target_table.upper()
    schema = TABLE_SCHEMAS.get(table_key)
    if not schema:
        raise ValueError(f"Unsupported target table '{target_table}'")

    canonical_cols = get_all_canonical_columns(table_key)
    canonical_norm_map: Dict[str, str] = {_normalize_header(c): c for c in canonical_cols}
    alias_lookup: Dict[str, Tuple[str, int]] = {}
    for canonical_col, aliases in schema["aliases"].items():
        alias_lookup[_normalize_header(canonical_col)] = (canonical_col, -1)
        for idx, al in enumerate(aliases):
            norm_al = _normalize_header(al)
            if norm_al not in alias_lookup:
                alias_lookup[norm_al] = (canonical_col, idx)

    explicit_clean: Dict[Any, str | None] = {}
    if explicit_mapping:
        for k, v in explicit_mapping.items():
            explicit_clean[k] = str(v).strip() if v is not None and str(v).strip() else None

    rename_map: Dict[Any, str] = {}
    claimed_targets: Dict[str, Any] = {}
    suppressed: set[Any] = set()
    warnings: List[str] = []

    def _lookup_explicit(col: Any) -> Tuple[bool, str | None]:
        if col in explicit_clean:
            return True, explicit_clean[col]
        col_str = str(col)
        if col_str in explicit_clean:
            return True, explicit_clean[col_str]
        return False, None

    # 1. Explicit caller overrides win over auto-detected aliases
    for orig_col in df.columns:
        has_override, target = _lookup_explicit(orig_col)
        if not has_override:
            continue
        if target is None:
            suppressed.add(orig_col)
            continue
        if target not in canonical_cols:
            allowed = ", ".join(canonical_cols)
            raise ValueError(
                f"Unknown target column '{target}' for table '{table_key}'. Expected one of: {allowed}"
            )
        if target not in claimed_targets:
            rename_map[orig_col] = target
            claimed_targets[target] = orig_col
        else:
            warnings.append(
                f"Duplicate mapping for '{target}': skipped '{orig_col}' because '{claimed_targets[target]}' is already mapped."
            )

    # 2. Exact canonical header matches (excluding suppressed or already-mapped columns)
    for orig_col in df.columns:
        if orig_col in suppressed or orig_col in rename_map:
            continue
        norm = _normalize_header(str(orig_col))
        if norm in canonical_norm_map:
            canon = canonical_norm_map[norm]
            if canon not in claimed_targets:
                rename_map[orig_col] = canon
                claimed_targets[canon] = orig_col
            else:
                warnings.append(
                    f"Duplicate column '{orig_col}' skipped because '{claimed_targets[canon]}' already mapped to '{canon}'."
                )

    # 3. Alias matches (more specific alias-list order wins; ties keep first header; duplicates warn safely)
    locked_targets = set(claimed_targets.keys())
    alias_winners: Dict[str, Tuple[Any, int]] = {}
    for orig_col in df.columns:
        if orig_col in suppressed or orig_col in rename_map:
            continue
        norm = _normalize_header(str(orig_col))
        if norm in alias_lookup:
            canon, priority = alias_lookup[norm]
            if canon in locked_targets:
                warnings.append(
                    f"Duplicate alias column '{orig_col}' skipped because '{claimed_targets[canon]}' already mapped to '{canon}'."
                )
                continue
            existing = alias_winners.get(canon)
            if existing is None:
                rename_map[orig_col] = canon
                claimed_targets[canon] = orig_col
                alias_winners[canon] = (orig_col, priority)
            elif priority < existing[1]:
                prev_col = existing[0]
                del rename_map[prev_col]
                rename_map[orig_col] = canon
                claimed_targets[canon] = orig_col
                alias_winners[canon] = (orig_col, priority)
                warnings.append(
                    f"Duplicate alias column '{prev_col}' skipped because '{orig_col}' already mapped to '{canon}'."
                )
            else:
                warnings.append(
                    f"Duplicate alias column '{orig_col}' skipped because '{existing[0]}' already mapped to '{canon}'."
                )

    return {str(k): v for k, v in rename_map.items()}, warnings


def _apply_column_mapping(df: pd.DataFrame, rename_map: Dict[str, str]) -> pd.DataFrame:
    """Apply 1-to-1 rename mapping while ensuring unique output column names."""
    clean_df = df.loc[:, ~df.columns.duplicated()].copy()
    claimed_names = set(rename_map.values())
    safe_rename: Dict[Any, str] = {}
    used_names: set[str] = set()

    for col in clean_df.columns:
        col_key = str(col)
        if col_key in rename_map:
            target = rename_map[col_key]
            safe_rename[col] = target
            used_names.add(target)
        elif col_key in claimed_names:
            # An unmapped column shares a literal name with an explicitly mapped target; park it safely.
            suffix = 1
            candidate = f"{col_key}__unmapped"
            while candidate in claimed_names or candidate in used_names:
                suffix += 1
                candidate = f"{col_key}__unmapped_{suffix}"
            safe_rename[col] = candidate
            used_names.add(candidate)
        else:
            used_names.add(col_key)

    return clean_df.rename(columns=safe_rename).copy()


def auto_map_columns(
    df: pd.DataFrame,
    target_table: str,
    explicit_mapping: Dict[str, str] | None = None,
) -> Tuple[pd.DataFrame, Dict[str, str]]:
    """Renames input columns to canonical Tonoplast schema columns using aliases and overrides."""
    rename_map, _ = _resolve_column_mapping(df, target_table, explicit_mapping=explicit_mapping)
    mapped_df = _apply_column_mapping(df, rename_map)
    return mapped_df, rename_map


def suggest_column_mapping(
    df: pd.DataFrame,
    target_table: str,
    explicit_mapping: Dict[str, str] | None = None,
) -> Dict[str, str]:
    """Return a canonical_column -> source_header dictionary for UI column-mapper defaults."""
    rename_map, _ = _resolve_column_mapping(df, target_table, explicit_mapping=explicit_mapping)
    return {canon: src for src, canon in rename_map.items()}


def build_mapping_profile(
    table_name: str,
    explicit_mapping: Dict[str, str],
    stock_bucket_mode: str = "gross_physical",
    date_format: str = "DD/MM/YYYY",
) -> str:
    """Serialize a reusable JSON column-mapping profile for Tab 3 or REST API uploads."""
    table_key = table_name.upper()
    if table_key not in TABLE_SCHEMAS:
        raise ValueError(f"Unsupported target table '{table_name}'")
    bucket_mode = normalize_stock_bucket_mode(stock_bucket_mode)
    clean_map = {str(k): str(v).strip() for k, v in explicit_mapping.items() if v is not None and str(v).strip()}
    payload: Dict[str, Any] = {
        "table_name": table_key,
        "explicit_mapping": clean_map,
        "date_format": date_format,
    }
    if table_key == "WAREHOUSE_INVENTORY_LEDGER":
        payload["stock_bucket_mode"] = bucket_mode
    return json.dumps(payload, indent=2)


def parse_mapping_profile(
    raw_payload: bytes | str | Dict[str, Any],
    target_table: str | None = None,
) -> Dict[str, Any]:
    """Parse a mapping profile JSON (either full profile object or plain {source: canonical} map)."""
    if isinstance(raw_payload, bytes):
        data = json.loads(raw_payload.decode("utf-8"))
    elif isinstance(raw_payload, str):
        data = json.loads(raw_payload)
    elif isinstance(raw_payload, dict):
        data = raw_payload
    else:
        raise ValueError("Mapping profile must be JSON bytes, string, or object.")

    if not isinstance(data, dict):
        raise ValueError("Mapping profile JSON must be an object.")

    if "explicit_mapping" in data:
        raw_map = data["explicit_mapping"]
        profile_table = str(data.get("table_name") or target_table or "").upper() or None
        bucket_mode = normalize_stock_bucket_mode(data.get("stock_bucket_mode"))
        date_fmt = str(data.get("date_format") or "DD/MM/YYYY").strip() or "DD/MM/YYYY"
    else:
        raw_map = data
        profile_table = target_table.upper() if target_table else None
        bucket_mode = "gross_physical"
        date_fmt = "DD/MM/YYYY"

    if not isinstance(raw_map, dict):
        raise ValueError("'explicit_mapping' must be a JSON object mapping source headers to canonical columns.")

    if target_table and profile_table and profile_table != target_table.upper():
        raise ValueError(
            f"Mapping profile targets '{profile_table}', which does not match selected table '{target_table.upper()}'."
        )

    valid_cols = set(get_all_canonical_columns(target_table)) if target_table else None
    clean_map: Dict[str, str] = {}
    for src, canon in raw_map.items():
        if not isinstance(src, str) or (canon is not None and not isinstance(canon, str)):
            raise ValueError("Mapping keys and target column names must be strings.")
        if canon is None or not canon.strip():
            clean_map[src] = ""
            continue
        target_col = canon.strip()
        if valid_cols is not None and target_col not in valid_cols:
            raise ValueError(f"Unknown target column '{target_col}' for table '{target_table.upper()}'.")
        clean_map[src] = target_col

    return {
        "table_name": profile_table or (target_table.upper() if target_table else None),
        "explicit_mapping": clean_map,
        "stock_bucket_mode": bucket_mode,
        "date_format": date_fmt,
    }


def _coerce_numeric_series(series: pd.Series, default: float = 0.0) -> pd.Series:
    return pd.to_numeric(
        series.astype(str).str.replace(",", "", regex=False).str.strip(),
        errors="coerce",
    ).fillna(default)


def _coerce_string_value(val: Any) -> str:
    if val is None or pd.isna(val):
        return ""
    if isinstance(val, bool):
        return str(val)
    if isinstance(val, int):
        return str(val)
    if isinstance(val, float):
        if math.isnan(val) or math.isinf(val):
            return ""
        if val.is_integer():
            return str(int(val))
        return str(val)
    text = str(val).strip()
    if text.lower() in {"nan", "none", "nat"}:
        return ""
    if re.fullmatch(r"\d+\.0+", text):
        return text.split(".", 1)[0]
    return text


def _coerce_string_series(series: pd.Series) -> pd.Series:
    return pd.Series([_coerce_string_value(v) for v in series.tolist()], index=series.index, dtype=object)


def _coerce_bool_series(series: pd.Series, default: bool = True) -> pd.Series:
    out: List[bool] = []
    for val in series.tolist():
        if val is None or pd.isna(val):
            out.append(default)
            continue
        if isinstance(val, bool):
            out.append(val)
            continue
        text = _coerce_string_value(val).strip().lower()
        if not text:
            out.append(default)
        elif text in {"1", "true", "yes", "y", "active", "on"}:
            out.append(True)
        elif text in {"0", "false", "no", "n", "inactive", "off"}:
            out.append(False)
        else:
            out.append(default)
    return pd.Series(out, index=series.index, dtype=bool)


def _normalize_date_series(
    series: pd.Series,
    date_format: str = "DD/MM/YYYY",
    required_non_null: bool = False,
) -> Tuple[pd.Series, int]:
    out: List[str | None] = []
    invalid_count = 0
    today_iso = datetime.now().date().isoformat()

    for val in series.tolist():
        if val is None or pd.isna(val):
            out.append(today_iso if required_non_null else None)
            continue
        if isinstance(val, (pd.Timestamp, datetime)):
            out.append(val.date().isoformat())
            continue
        if isinstance(val, date):
            out.append(val.isoformat())
            continue
        raw_str = _coerce_string_value(val)
        if not raw_str:
            out.append(today_iso if required_non_null else None)
            continue
        parsed = parse_asn_date(raw_str, supplier_date_fmt=date_format)
        if parsed is None:
            invalid_count += 1
            out.append(today_iso if required_non_null else None)
        else:
            out.append(parsed.isoformat())

    return pd.Series(out, index=series.index, dtype=object), invalid_count


def _normalize_timestamp_series(
    series: pd.Series,
    fallback: datetime,
    date_format: str = "DD/MM/YYYY",
) -> Tuple[pd.Series, int]:
    out: List[datetime] = []
    invalid_count = 0
    dayfirst = date_format.strip().upper().startswith(("DD", "D/", "D-", "D."))

    for val in series.tolist():
        if val is None or pd.isna(val):
            out.append(fallback)
            continue
        if isinstance(val, pd.Timestamp):
            out.append(val.to_pydatetime().replace(tzinfo=None))
            continue
        if isinstance(val, datetime):
            out.append(val.replace(tzinfo=None))
            continue
        if isinstance(val, date):
            out.append(datetime.combine(val, datetime.min.time()))
            continue
        raw_str = _coerce_string_value(val)
        if not raw_str:
            out.append(fallback)
            continue
        parsed_ts = pd.to_datetime(raw_str, dayfirst=dayfirst, errors="coerce")
        if pd.notna(parsed_ts):
            out.append(pd.Timestamp(parsed_ts).to_pydatetime().replace(tzinfo=None))
            continue
        parsed_d = parse_asn_date(raw_str, supplier_date_fmt=date_format)
        if parsed_d is not None:
            out.append(datetime.combine(parsed_d, datetime.min.time()))
        else:
            invalid_count += 1
            out.append(fallback)

    return pd.Series(out, index=series.index, dtype=object), invalid_count


def validate_and_prepare_table(
    raw_df: pd.DataFrame,
    target_table: str,
    explicit_mapping: Dict[str, str] | None = None,
    stock_bucket_mode: str = "gross_physical",
    date_format: str = "DD/MM/YYYY",
) -> IngestionReport:
    """Maps columns, checks required fields, populates defaults, and cleans numeric/date/ID types."""
    table_key = target_table.upper()
    if table_key not in TABLE_SCHEMAS:
        raise ValueError(f"Unsupported target table '{target_table}'")
    bucket_mode = normalize_stock_bucket_mode(stock_bucket_mode)

    schema = TABLE_SCHEMAS[table_key]
    non_empty_raw = raw_df.dropna(how="all")
    rename_map, mapping_warnings = _resolve_column_mapping(
        non_empty_raw,
        table_key,
        explicit_mapping=explicit_mapping,
    )
    df = _apply_column_mapping(non_empty_raw, rename_map)
    missing = [col for col in schema["required"] if col not in df.columns]
    warnings: List[str] = list(mapping_warnings)

    if missing:
        return IngestionReport(
            table_name=table_key,
            rows_loaded=0,
            mapped_columns=rename_map,
            missing_required=missing,
            warnings=warnings + [f"Missing required column(s): {', '.join(missing)}"],
            dataframe=pd.DataFrame(),
        )

    if len(df) == 0:
        return IngestionReport(
            table_name=table_key,
            rows_loaded=0,
            mapped_columns=rename_map,
            missing_required=[],
            warnings=warnings + ["Uploaded file contains headers only (0 non-empty data rows)."],
            dataframe=df,
        )

    _DEFAULT_FIELD_WARNINGS: Dict[str, Dict[str, str]] = {
        "ASN_LINES_RAW": {
            "supplier_id": "Column 'supplier_id' omitted — labeled 'UNSPECIFIED'.",
            "raw_eta_date": "Column 'raw_eta_date' omitted — blank ETA dates flagged for review.",
        },
        "ITEM_MASTER": {
            "standard_cost": "Column 'standard_cost' omitted — defaulted to 0.0 (unvalued items excluded from inventory variance cost).",
        },
        "PURCHASE_ORDER_LINES": {
            "unit_price": "Column 'unit_price' omitted — defaulted to 0.0.",
            "promised_delivery_date": "Column 'promised_delivery_date' omitted — left blank.",
        },
        "PRODUCTION_SCHEDULES": {
            "finished_unit_value": "Column 'finished_unit_value' omitted — defaulted to 0.0 (quantity deficits tracked without revenue value).",
            "downtime_burn_rate_hr": "Column 'downtime_burn_rate_hr' omitted — defaulted to 0.0 (hourly downtime cost excluded).",
        },
    }
    table_warnings = _DEFAULT_FIELD_WARNINGS.get(table_key, {})

    # Normalize blank whitespace in defaulted string columns before applying defaults.
    for col in schema["defaults"]:
        if col in df.columns and col not in _NUMERIC_COLUMNS_BY_TABLE.get(table_key, ()):
            cleaned_col = [
                None if (v is None or pd.isna(v) or str(v).strip() == "") else v
                for v in df[col].tolist()
            ]
            df[col] = pd.Series(cleaned_col, index=df.index, dtype=object)

    for col, default_val in schema["defaults"].items():
        if col not in df.columns:
            if callable(default_val):
                df[col] = [default_val(idx) for idx in range(len(df))]
            else:
                df[col] = default_val
            if col in table_warnings:
                warnings.append(table_warnings[col])
        else:
            if callable(default_val):
                mask = df[col].isna()
                if mask.any():
                    row_positions = [pos for pos, is_null in enumerate(mask.tolist()) if is_null]
                    df.loc[mask, col] = [default_val(pos) for pos in row_positions]
            elif default_val is None:
                pass
            else:
                if df[col].isna().any() and col in table_warnings:
                    warnings.append(table_warnings[col])
                df[col] = df[col].fillna(default_val)

    for num_col in _NUMERIC_COLUMNS_BY_TABLE.get(table_key, ()):
        if num_col in df.columns:
            df[num_col] = _coerce_numeric_series(df[num_col], default=0.0)

    for opt_num_col in _OPTIONAL_NUMERIC_COLUMNS_BY_TABLE.get(table_key, ()):
        if opt_num_col in df.columns:
            parsed_opt = pd.to_numeric(
                df[opt_num_col].astype(str).str.replace(",", "", regex=False).str.strip(),
                errors="coerce",
            )
            df[opt_num_col] = pd.Series(
                [None if pd.isna(v) else float(v) for v in parsed_opt.tolist()],
                index=df.index,
                dtype=object,
            )

    for int_col in _INT_COLUMNS_BY_TABLE.get(table_key, ()):
        if int_col in df.columns:
            df[int_col] = _coerce_numeric_series(df[int_col], default=1.0).astype(int)

    for str_col in _STRING_ID_COLUMNS_BY_TABLE.get(table_key, ()):
        if str_col in df.columns:
            df[str_col] = _coerce_string_series(df[str_col])

    for bool_col in _BOOL_COLUMNS_BY_TABLE.get(table_key, ()):
        if bool_col in df.columns:
            df[bool_col] = _coerce_bool_series(df[bool_col], default=True)

    for date_col in _DATE_COLUMNS_BY_TABLE.get(table_key, ()):
        if date_col in df.columns:
            is_req_date = date_col == "effective_date"
            norm_dates, bad_dates = _normalize_date_series(
                df[date_col],
                date_format=date_format,
                required_non_null=is_req_date,
            )
            df[date_col] = norm_dates
            if bad_dates > 0:
                action = "defaulted to today" if is_req_date else "set to blank"
                warnings.append(
                    f"Column '{date_col}' contained {bad_dates} unparseable date value(s) — {action}."
                )

    now_ts = datetime.now()
    for ts_col in _TIMESTAMP_COLUMNS_BY_TABLE.get(table_key, ()):
        if ts_col in df.columns:
            norm_ts, bad_ts = _normalize_timestamp_series(df[ts_col], fallback=now_ts, date_format=date_format)
            df[ts_col] = norm_ts
            if bad_ts > 0:
                warnings.append(
                    f"Column '{ts_col}' contained {bad_ts} unparseable timestamp value(s) — defaulted to current time."
                )

    if table_key == "ASN_LINES_RAW":
        df["raw_supplier_sku"] = df["raw_supplier_sku"].astype(str).str.strip()
        df["raw_shipped_uom"] = df["raw_shipped_uom"].astype(str).str.strip().str.upper()
        df["raw_eta_date"] = df["raw_eta_date"].fillna("").astype(str).str.strip()
        df["raw_shipment_date"] = df["raw_shipment_date"].fillna("").astype(str).str.strip()

    if table_key == "SUPPLIER_CATALOG_CROSS_REF":
        clean_mask = df["clean_supplier_part_num"].astype(str).str.strip() == ""
        if clean_mask.any():
            df.loc[clean_mask, "clean_supplier_part_num"] = (
                df.loc[clean_mask, "supplier_part_num"]
                .astype(str)
                .str.upper()
                .str.replace(r"[^A-Z0-9]", "", regex=True)
            )

    if table_key == "WAREHOUSE_INVENTORY_LEDGER":
        if bucket_mode == "unrestricted_only":
            df["wms_physical_counted_qty"] = df["wms_physical_counted_qty"] + df["quality_hold_qty"]
            warnings.append(
                "Applied 'unrestricted_only' stock bucket mode: added quality_hold_qty to unrestricted stock in "
                "wms_physical_counted_qty so True ATP preserves the uploaded unrestricted balance."
            )
        if (df["erp_system_on_hand_qty"] == 0).all() and (df["wms_physical_counted_qty"] > 0).any():
            df["erp_system_on_hand_qty"] = df["wms_physical_counted_qty"]
            warnings.append("erp_system_on_hand_qty defaulted to wms_physical_counted_qty.")

    if table_key == "SUPPLIER_INVOICES":
        df["raw_supplier_sku"] = df["raw_supplier_sku"].astype(str).str.strip()
        df["billed_uom"] = (
            df["billed_uom"].astype(str).str.strip().replace("", "EA").str.upper()
        )
        zero_amt_mask = df["billed_line_amount"] <= 0
        if zero_amt_mask.any():
            df.loc[zero_amt_mask, "billed_line_amount"] = (
                df.loc[zero_amt_mask, "billed_qty"] * df.loc[zero_amt_mask, "billed_unit_price"]
            ).round(2)
        zero_rate_mask = (df["billed_unit_price"] <= 0) & (df["billed_qty"] > 0) & (df["billed_line_amount"] > 0)
        if zero_rate_mask.any():
            df.loc[zero_rate_mask, "billed_unit_price"] = (
                df.loc[zero_rate_mask, "billed_line_amount"] / df.loc[zero_rate_mask, "billed_qty"]
            ).round(4)

    return IngestionReport(
        table_name=table_key,
        rows_loaded=len(df),
        mapped_columns=rename_map,
        missing_required=[],
        warnings=warnings,
        dataframe=df,
    )


def get_template_columns(table_name: str) -> List[str]:
    """Return ordered canonical column names for generating a blank upload template."""
    table_key = table_name.upper()
    if table_key not in TABLE_SCHEMAS:
        raise ValueError(f"Unsupported target table '{table_name}'")
    schema = TABLE_SCHEMAS[table_key]
    ordered: List[str] = []
    for col in (*schema["required"], *schema["aliases"].keys()):
        if col not in ordered:
            ordered.append(col)
    return ordered


def get_template_dataframe(table_name: str, include_example_row: bool = False) -> pd.DataFrame:
    """Build a blank (or 1-row example) DataFrame using canonical template column headers."""
    table_key = table_name.upper()
    cols = get_template_columns(table_key)
    if include_example_row and table_key in _TEMPLATE_EXAMPLE_ROWS:
        example = _TEMPLATE_EXAMPLE_ROWS[table_key]
        row = {col: example.get(col, "") for col in cols}
        return pd.DataFrame([row], columns=cols)
    return pd.DataFrame(columns=cols)


def export_table_template(
    table_name: str,
    fmt: str = "csv",
    include_example_row: bool = False,
) -> Tuple[bytes, str, str]:
    """Serialize a blank or example upload template for one table as CSV or XLSX bytes."""
    table_key = table_name.upper()
    ext = fmt.lower().lstrip(".")
    df = get_template_dataframe(table_key, include_example_row=include_example_row)

    if ext == "csv":
        return (
            df.to_csv(index=False).encode("utf-8"),
            f"{table_key.lower()}_template.csv",
            "text/csv",
        )
    if ext == "xlsx":
        buf = BytesIO()
        with pd.ExcelWriter(buf, engine="openpyxl") as writer:
            df.to_excel(writer, sheet_name=table_key, index=False)
        return (
            buf.getvalue(),
            f"{table_key.lower()}_template.xlsx",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
    raise ValueError(f"Unsupported template format '{fmt}'. Expected 'csv' or 'xlsx'.")


def export_all_templates_xlsx(include_example_rows: bool = False) -> bytes:
    """Build a multi-sheet XLSX starter workbook covering all 8 Tonoplast ingestion tables."""
    guide_rows = [
        {
            "upload_order": idx + 1,
            "target_table": tbl,
            "required_columns": ", ".join(TABLE_SCHEMAS[tbl]["required"]),
            "purpose": TABLE_DESCRIPTIONS.get(tbl, ""),
        }
        for idx, tbl in enumerate(TEMPLATE_TABLE_ORDER)
    ]
    buf = BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        pd.DataFrame(guide_rows).to_excel(writer, sheet_name="00_UPLOAD_GUIDE", index=False)
        for tbl in TEMPLATE_TABLE_ORDER:
            df = get_template_dataframe(tbl, include_example_row=include_example_rows)
            df.to_excel(writer, sheet_name=tbl, index=False)
    return buf.getvalue()


UNMAPPED_COLUMN_LABEL = "— Not mapped —"


def build_interactive_explicit_mapping(
    raw_columns: Sequence[str],
    selections: Dict[str, str],
) -> Tuple[Dict[str, str], List[str]]:
    """Convert canonical->source mapper selections into 1-to-1 source->canonical overrides."""
    explicit_mapping: Dict[str, str] = {}
    assigned_sources: Dict[str, List[str]] = {}

    for canon_col, src_col in selections.items():
        if not src_col or src_col == UNMAPPED_COLUMN_LABEL:
            continue
        assigned_sources.setdefault(src_col, []).append(canon_col)
        if len(assigned_sources[src_col]) == 1:
            explicit_mapping[src_col] = canon_col

    dup_errors = [
        f"Source column '{src}' is mapped to multiple target fields ({', '.join(targets)}). Assign each header to at most one field."
        for src, targets in assigned_sources.items()
        if len(targets) > 1
    ]

    for raw_col in raw_columns:
        raw_name = str(raw_col)
        if raw_name not in explicit_mapping:
            explicit_mapping[raw_name] = ""

    return explicit_mapping, dup_errors
