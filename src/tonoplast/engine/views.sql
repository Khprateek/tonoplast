-- Tonoplast Analytical Views: True ATP, ASN Harmonization, Multi-Level BOM Risk & Exposure Summary
-- Target Schema: tonoplast (DuckDB / Portable Columnar SQL)

-- 1. True Available-to-Promise (ATP) & Phantom Inventory Reconciliation View
CREATE OR REPLACE VIEW tonoplast.vw_inventory_true_atp AS
SELECT
    w.ledger_id,
    w.facility_code,
    w.storage_bin_id,
    w.internal_part_num,
    i.part_description,
    i.part_category,
    i.base_uom,
    i.standard_cost,
    i.safety_stock_qty,
    w.erp_system_on_hand_qty,
    w.wms_physical_counted_qty,
    w.allocated_to_prod_qty,
    w.quality_hold_qty,
    GREATEST(0.0, w.erp_system_on_hand_qty - w.wms_physical_counted_qty) AS phantom_inventory_qty,
    ROUND(GREATEST(0.0, w.erp_system_on_hand_qty - w.wms_physical_counted_qty) * i.standard_cost, 2) AS phantom_inventory_value,
    GREATEST(0.0, w.erp_system_on_hand_qty - w.allocated_to_prod_qty) AS erp_apparent_atp_qty,
    GREATEST(0.0, w.wms_physical_counted_qty - w.allocated_to_prod_qty - w.quality_hold_qty) AS true_pickable_atp_qty,
    w.last_cycle_count_ts
FROM tonoplast.WAREHOUSE_INVENTORY_LEDGER w
JOIN tonoplast.ITEM_MASTER i
    ON w.internal_part_num = i.internal_part_num;

-- 2. Harmonized ASN Lineage View (Deduplication, Relational Fast-Path, Python UDFs & Overrides)
CREATE OR REPLACE VIEW tonoplast.vw_asn_harmonized_lineage AS
WITH deduplicated_asn AS (
    SELECT
        a.*,
        ROW_NUMBER() OVER (
            PARTITION BY
                UPPER(TRIM(CAST(a.asn_number AS VARCHAR))),
                UPPER(TRIM(CAST(a.po_number_ref AS VARCHAR))),
                UPPER(TRIM(CAST(a.raw_supplier_sku AS VARCHAR))),
                COALESCE(TRY_CAST(REPLACE(CAST(a.raw_shipped_qty AS VARCHAR), ',', '') AS DOUBLE), 0.0)
            ORDER BY a.ingested_at ASC
        ) AS transmission_seq
    FROM tonoplast.ASN_LINES_RAW a
),
asn_prep AS (
    SELECT
        d.asn_line_id,
        d.asn_number,
        d.supplier_id,
        d.po_number_ref,
        d.po_line_number_ref,
        d.raw_supplier_sku,
        d.raw_shipped_qty,
        d.raw_shipped_uom,
        d.raw_shipment_date,
        d.raw_eta_date,
        d.carrier_name,
        d.vehicle_lorry_no,
        d.source_format,
        d.legacy_etl_status,
        d.anomaly_type,
        d.ingested_at,
        d.transmission_seq,
        (po_chk.po_number IS NOT NULL) AS po_exists,
        p.internal_part_num AS po_part_num,
        p.ordered_qty AS po_ordered_qty,
        p.ordered_uom AS po_ordered_uom,
        s.supplier_name,
        s.tier_level,
        s.default_date_format,
        MIN(xref.internal_part_num) AS catalog_part_num
    FROM deduplicated_asn d
    LEFT JOIN (
        SELECT DISTINCT po_number
        FROM tonoplast.PURCHASE_ORDER_LINES
    ) po_chk
        ON d.po_number_ref = po_chk.po_number
    LEFT JOIN tonoplast.PURCHASE_ORDER_LINES p
        ON d.po_number_ref = p.po_number
       AND COALESCE(d.po_line_number_ref, 1) = p.line_number
    LEFT JOIN tonoplast.SUPPLIER_MASTER s
        ON d.supplier_id = s.supplier_id
    LEFT JOIN tonoplast.SUPPLIER_CATALOG_CROSS_REF xref
        ON (xref.supplier_id = d.supplier_id OR xref.supplier_id = 'GLOBAL')
       AND REGEXP_REPLACE(UPPER(TRIM(d.raw_supplier_sku)), '[^A-Z0-9]', '', 'g') = xref.clean_supplier_part_num
       AND xref.is_active = TRUE
    GROUP BY
        d.asn_line_id, d.asn_number, d.supplier_id, d.po_number_ref, d.po_line_number_ref,
        d.raw_supplier_sku, d.raw_shipped_qty, d.raw_shipped_uom, d.raw_shipment_date,
        d.raw_eta_date, d.carrier_name, d.vehicle_lorry_no, d.source_format,
        d.legacy_etl_status, d.anomaly_type, d.ingested_at, d.transmission_seq,
        po_chk.po_number, p.internal_part_num, p.ordered_qty, p.ordered_uom,
        s.supplier_name, s.tier_level, s.default_date_format
),
sku_fast_path AS (
    SELECT
        a.asn_line_id,
        a.asn_number,
        a.supplier_id,
        a.po_number_ref,
        a.po_line_number_ref,
        a.raw_supplier_sku,
        a.raw_shipped_qty,
        a.raw_shipped_uom,
        a.raw_shipment_date,
        a.raw_eta_date,
        a.carrier_name,
        a.vehicle_lorry_no,
        a.source_format,
        a.legacy_etl_status,
        a.anomaly_type,
        a.ingested_at,
        a.transmission_seq,
        a.po_exists,
        a.po_part_num,
        a.po_ordered_qty,
        a.po_ordered_uom,
        a.supplier_name,
        a.tier_level,
        a.default_date_format,
        CASE
            WHEN a.catalog_part_num IS NOT NULL THEN a.catalog_part_num
            ELSE a.po_part_num
        END AS resolved_part_num,
        CASE
            WHEN a.catalog_part_num IS NOT NULL THEN 'VENDOR_CATALOG_ALIAS'
            WHEN UPPER(TRIM(a.raw_supplier_sku)) = UPPER(TRIM(a.po_part_num)) THEN 'EXACT_MATCH'
            ELSE 'HYPHEN_NORMALIZED'
        END AS sku_match_method,
        CASE
            WHEN a.catalog_part_num IS NOT NULL THEN 0.95
            WHEN UPPER(TRIM(a.raw_supplier_sku)) = UPPER(TRIM(a.po_part_num)) THEN 1.00
            ELSE 0.98
        END AS sku_confidence
    FROM asn_prep a
    WHERE a.catalog_part_num IS NOT NULL
       OR (a.po_part_num IS NOT NULL AND (
           UPPER(TRIM(a.raw_supplier_sku)) = UPPER(TRIM(a.po_part_num))
           OR REGEXP_REPLACE(UPPER(TRIM(a.raw_supplier_sku)), '[^A-Z0-9]', '', 'g')
              = REGEXP_REPLACE(UPPER(TRIM(a.po_part_num)), '[^A-Z0-9]', '', 'g')
       ))
),
sku_udf_input AS (
    SELECT
        a.*,
        udf_resolve_supplier_sku(a.raw_supplier_sku, a.po_part_num, NULL) AS sku_res
    FROM asn_prep a
    WHERE a.catalog_part_num IS NULL
      AND (
          a.po_part_num IS NULL
          OR (
              UPPER(TRIM(a.raw_supplier_sku)) != UPPER(TRIM(a.po_part_num))
              AND REGEXP_REPLACE(UPPER(TRIM(a.raw_supplier_sku)), '[^A-Z0-9]', '', 'g')
                  != REGEXP_REPLACE(UPPER(TRIM(a.po_part_num)), '[^A-Z0-9]', '', 'g')
          )
      )
),
sku_udf_resolved AS (
    SELECT
        u.asn_line_id,
        u.asn_number,
        u.supplier_id,
        u.po_number_ref,
        u.po_line_number_ref,
        u.raw_supplier_sku,
        u.raw_shipped_qty,
        u.raw_shipped_uom,
        u.raw_shipment_date,
        u.raw_eta_date,
        u.carrier_name,
        u.vehicle_lorry_no,
        u.source_format,
        u.legacy_etl_status,
        u.anomaly_type,
        u.ingested_at,
        u.transmission_seq,
        u.po_exists,
        u.po_part_num,
        u.po_ordered_qty,
        u.po_ordered_uom,
        u.supplier_name,
        u.tier_level,
        u.default_date_format,
        u.sku_res.resolved_part_num AS resolved_part_num,
        u.sku_res.sku_match_method AS sku_match_method,
        u.sku_res.sku_confidence AS sku_confidence
    FROM sku_udf_input u
),
sku_resolved AS (
    SELECT * FROM sku_fast_path
    UNION ALL
    SELECT * FROM sku_udf_resolved
)
SELECT
    sr.asn_line_id,
    sr.asn_number,
    sr.supplier_id,
    COALESCE(sr.supplier_name, sr.supplier_id) AS supplier_name,
    sr.tier_level,
    sr.po_number_ref,
    sr.po_exists,
    COALESCE(ov.resolved_part_num, sr.resolved_part_num) AS internal_part_num,
    sr.raw_supplier_sku,
    CASE WHEN ov.resolved_part_num IS NOT NULL THEN 'PLANNER_VERIFIED' ELSE sr.sku_match_method END AS sku_match_method,
    CASE WHEN ov.resolved_part_num IS NOT NULL THEN 1.00 ELSE sr.sku_confidence END AS sku_confidence,
    COALESCE(ov.resolved_part_num, sr.resolved_part_num) AS resolved_part_num,
    sr.transmission_seq,
    sr.po_line_number_ref,
    sr.default_date_format,
    sr.raw_shipped_qty,
    sr.raw_shipped_uom,
    COALESCE(im.base_uom, sr.po_ordered_uom, sr.raw_shipped_uom, 'EA') AS canonical_uom,
    CASE
        WHEN sr.transmission_seq > 1 THEN 0.0
        WHEN ov.normalized_qty IS NOT NULL THEN ov.normalized_qty
        ELSE udf_normalize_uom(
            sr.raw_shipped_qty,
            sr.raw_shipped_uom,
            COALESCE(im.base_uom, sr.po_ordered_uom, sr.raw_shipped_uom, 'EA'),
            COALESCE(im.standard_pack_size_ea, 1.0),
            COALESCE(im.unit_weight_kg, 1.0)
        )
    END AS harmonized_shipped_qty,
    CASE
        WHEN sr.legacy_etl_status IN ('ACCEPTED', 'PENDING_RECON') AND sr.transmission_seq = 1 THEN sr.raw_shipped_qty
        ELSE 0.0
    END AS legacy_visible_qty,
    sr.raw_shipment_date,
    sr.raw_eta_date,
    COALESCE(
        ov.normalized_eta_date,
        udf_parse_asn_date(sr.raw_eta_date, COALESCE(sr.default_date_format, 'YYYY-MM-DD'))
    ) AS harmonized_eta_date,
    sr.carrier_name,
    sr.vehicle_lorry_no,
    sr.source_format,
    sr.legacy_etl_status,
    CASE
        WHEN sr.legacy_etl_status = 'HISTORICAL_ARCHIVE' THEN 'HISTORICAL_ARCHIVE'
        WHEN sr.transmission_seq > 1 THEN 'DUPLICATE_SUPPRESSED'
        WHEN ov.resolution_action IS NOT NULL THEN ov.resolution_action
        WHEN NOT sr.po_exists THEN 'UNMATCHED_PO'
        WHEN sr.legacy_etl_status = 'ACCEPTED' THEN 'CLEAN_INGESTED'
        ELSE 'RECONCILED_PENDING_REVIEW'
    END AS harmonization_state,
    sr.anomaly_type,
    sr.ingested_at
FROM sku_resolved sr
LEFT JOIN tonoplast.ASN_PLANNER_OVERRIDES ov
    ON sr.asn_line_id = ov.asn_line_id
LEFT JOIN tonoplast.ITEM_MASTER im
    ON COALESCE(ov.resolved_part_num, sr.resolved_part_num, sr.po_part_num) = im.internal_part_num;

-- 3. Multi-Level Recursive BOM Explosion & Assembly Line Starvation Risk View
CREATE OR REPLACE VIEW tonoplast.vw_bom_line_starvation_risk AS
WITH RECURSIVE sim_params AS (
    SELECT
        COALESCE(MAX(transit_delay_days), 0) AS sim_transit_delay_days,
        COALESCE(MAX(quarantine_defect_pct), 0.0) AS sim_quarantine_defect_pct,
        COALESCE(MAX(demand_surge_multiplier), 1.0) AS sim_demand_surge_multiplier
    FROM tonoplast.SIMULATION_PARAMETERS
    WHERE session_id = COALESCE(CAST(getvariable('tonoplast_session_id') AS VARCHAR), 'default')
),
domain_policy AS (
    SELECT
        COALESCE(MAX(CASE WHEN policy_key = 'PLANNING_HORIZON_HOURS' THEN policy_value END), 48.0) AS planning_horizon_hours,
        COALESCE(MAX(CASE WHEN policy_key = 'EBITDA_MARGIN_RATIO' THEN policy_value END), 0.15) AS ebitda_margin_ratio,
        COALESCE(MAX(CASE WHEN policy_key = 'FREIGHT_BASE' THEN policy_value END), 0.0) AS freight_base,
        COALESCE(MAX(CASE WHEN policy_key = 'FREIGHT_MAX' THEN policy_value END), 0.0) AS freight_max,
        COALESCE(MAX(CASE WHEN policy_key = 'FREIGHT_WEIGHT_TARIFF_PER_KG' THEN policy_value END), 0.0) AS freight_weight_tariff,
        COALESCE(MAX(CASE WHEN policy_key = 'TRANSIT_DELAY_DAILY_DECAY' THEN policy_value END), 0.18) AS transit_decay_rate
    FROM tonoplast.POLICY_PARAMETERS
),
bom_tree AS (
    SELECT
        b.parent_part_num AS root_parent_part_num,
        b.component_part_num,
        b.qty_per_assembly AS effective_qty_per_assembly,
        b.qty_per_assembly * (1.0 + b.scrap_allowance_pct) AS effective_gross_factor,
        b.scrap_allowance_pct,
        1 AS bom_depth,
        b.assembly_station_code,
        '|' || b.parent_part_num || '|' || b.component_part_num || '|' AS bom_path
    FROM tonoplast.BILL_OF_MATERIALS b
    WHERE b.bom_level = 1

    UNION ALL

    SELECT
        bt.root_parent_part_num,
        child.component_part_num,
        bt.effective_qty_per_assembly * child.qty_per_assembly AS effective_qty_per_assembly,
        bt.effective_gross_factor * child.qty_per_assembly * (1.0 + child.scrap_allowance_pct) AS effective_gross_factor,
        child.scrap_allowance_pct,
        bt.bom_depth + 1 AS bom_depth,
        child.assembly_station_code,
        bt.bom_path || child.component_part_num || '|' AS bom_path
    FROM bom_tree bt
    JOIN tonoplast.BILL_OF_MATERIALS child
        ON bt.component_part_num = child.parent_part_num
       AND child.bom_level > 1
    WHERE bt.bom_depth < 10
      AND INSTR(bt.bom_path, '|' || child.component_part_num || '|') = 0
),
inv_by_part AS (
    SELECT
        internal_part_num,
        SUM(erp_apparent_atp_qty) AS erp_apparent_atp_qty,
        SUM(true_pickable_atp_qty) AS true_pickable_atp_qty,
        SUM(quality_hold_qty) AS quality_hold_qty,
        SUM(phantom_inventory_qty) AS phantom_inventory_qty,
        SUM(phantom_inventory_value) AS phantom_inventory_value
    FROM tonoplast.vw_inventory_true_atp
    GROUP BY internal_part_num
),
asn_line_agg AS (
    SELECT
        po_number_ref,
        resolved_part_num,
        COALESCE(po_line_number_ref, 1) AS po_line_number_ref,
        SUM(legacy_visible_qty) AS legacy_inbound_qty,
        SUM(harmonized_shipped_qty) AS harmonized_inbound_qty,
        COUNT(asn_line_id) AS asn_shipment_count
    FROM tonoplast.vw_asn_harmonized_lineage
    WHERE po_exists = TRUE
    GROUP BY
        po_number_ref,
        resolved_part_num,
        COALESCE(po_line_number_ref, 1)
),
po_lines_matched AS (
    SELECT
        p.po_line_id,
        p.po_number,
        p.line_number,
        p.supplier_id,
        p.internal_part_num,
        p.ordered_qty,
        p.ordered_uom,
        p.promised_delivery_date,
        p.po_line_status,
        COALESCE(a.legacy_inbound_qty, 0.0) AS legacy_inbound_qty,
        COALESCE(a.harmonized_inbound_qty, 0.0) AS harmonized_inbound_qty,
        COALESCE(a.asn_shipment_count, 0) AS asn_shipment_count
    FROM tonoplast.PURCHASE_ORDER_LINES p
    LEFT JOIN asn_line_agg a
        ON p.po_number = a.po_number_ref
       AND p.internal_part_num = a.resolved_part_num
       AND p.line_number = a.po_line_number_ref
    WHERE p.po_line_status = 'OPEN'
),
po_asn_rollup AS (
    SELECT
        internal_part_num,
        MIN(po_number) AS po_number,
        MIN(supplier_id) AS supplier_id,
        SUM(ordered_qty) AS po_ordered_qty,
        MIN(ordered_uom) AS ordered_uom,
        MIN(promised_delivery_date) AS promised_delivery_date,
        SUM(legacy_inbound_qty) AS legacy_inbound_qty,
        SUM(harmonized_inbound_qty) AS harmonized_inbound_qty,
        SUM(asn_shipment_count) AS asn_shipment_count
    FROM po_lines_matched
    GROUP BY internal_part_num
),
base_bom AS (
    SELECT
        ps.schedule_id,
        ps.assembly_line_id,
        ps.assembly_line_name,
        ps.parent_part_num,
        ROUND(ps.planned_output_units * sp.sim_demand_surge_multiplier, 0) AS planned_output_units,
        ps.finished_unit_value,
        ps.downtime_burn_rate_hr,
        b.component_part_num,
        b.component_part_num AS internal_part_num,
        im.part_description AS part_description,
        im.part_description AS component_description,
        COALESCE(inv.phantom_inventory_value, 0.0) AS phantom_inventory_value,
        im.base_uom,
        im.unit_weight_kg,
        im.standard_cost,
        b.assembly_station_code,
        b.bom_depth AS bom_level,
        b.effective_qty_per_assembly AS qty_per_assembly,
        ROUND(ROUND(ps.planned_output_units * sp.sim_demand_surge_multiplier, 0) * b.effective_gross_factor, 2) AS gross_required_qty,
        ROUND(ROUND(ROUND(ps.planned_output_units * sp.sim_demand_surge_multiplier, 0) * b.effective_gross_factor, 2) / dp.planning_horizon_hours, 2) AS hourly_burn_qty,
        COALESCE(inv.erp_apparent_atp_qty, 0.0) AS erp_apparent_atp_qty,
        GREATEST(0.0, COALESCE(inv.true_pickable_atp_qty, 0.0) - (COALESCE(inv.quality_hold_qty, 0.0) * sp.sim_quarantine_defect_pct * 2.0)) AS true_pickable_atp_qty,
        COALESCE(inv.phantom_inventory_qty, 0.0) AS phantom_inventory_qty,
        pa.po_number,
        pa.supplier_id,
        COALESCE(pa.po_ordered_qty, 0.0) AS po_ordered_qty,
        CASE
            WHEN sp.sim_transit_delay_days > 0 OR sp.sim_quarantine_defect_pct > 0
            THEN ROUND(COALESCE(pa.legacy_inbound_qty, 0.0) * GREATEST(0.0, 1.0 - (sp.sim_transit_delay_days * dp.transit_decay_rate)) * GREATEST(0.0, 1.0 - sp.sim_quarantine_defect_pct), 2)
            ELSE COALESCE(pa.legacy_inbound_qty, 0.0)
        END AS legacy_inbound_qty,
        CASE
            WHEN sp.sim_transit_delay_days > 0 OR sp.sim_quarantine_defect_pct > 0
            THEN ROUND(COALESCE(pa.harmonized_inbound_qty, 0.0) * GREATEST(0.0, 1.0 - (sp.sim_transit_delay_days * dp.transit_decay_rate)) * GREATEST(0.0, 1.0 - sp.sim_quarantine_defect_pct), 2)
            ELSE COALESCE(pa.harmonized_inbound_qty, 0.0)
        END AS harmonized_inbound_qty,
        GREATEST(0.0, COALESCE(pa.po_ordered_qty, 0.0) - (
            CASE
                WHEN sp.sim_transit_delay_days > 0 OR sp.sim_quarantine_defect_pct > 0
                THEN ROUND(COALESCE(pa.harmonized_inbound_qty, 0.0) * GREATEST(0.0, 1.0 - (sp.sim_transit_delay_days * dp.transit_decay_rate)) * GREATEST(0.0, 1.0 - sp.sim_quarantine_defect_pct), 2)
                ELSE COALESCE(pa.harmonized_inbound_qty, 0.0)
            END
        )) AS supplier_short_shipped_qty,
        (
            GREATEST(0.0, COALESCE(inv.true_pickable_atp_qty, 0.0) - (COALESCE(inv.quality_hold_qty, 0.0) * sp.sim_quarantine_defect_pct * 2.0)) +
            CASE
                WHEN sp.sim_transit_delay_days > 0 OR sp.sim_quarantine_defect_pct > 0
                THEN ROUND(COALESCE(pa.legacy_inbound_qty, 0.0) * GREATEST(0.0, 1.0 - (sp.sim_transit_delay_days * dp.transit_decay_rate)) * GREATEST(0.0, 1.0 - sp.sim_quarantine_defect_pct), 2)
                ELSE COALESCE(pa.legacy_inbound_qty, 0.0)
            END
        ) AS legacy_total_available_qty,
        (
            GREATEST(0.0, COALESCE(inv.true_pickable_atp_qty, 0.0) - (COALESCE(inv.quality_hold_qty, 0.0) * sp.sim_quarantine_defect_pct * 2.0)) +
            CASE
                WHEN sp.sim_transit_delay_days > 0 OR sp.sim_quarantine_defect_pct > 0
                THEN ROUND(COALESCE(pa.harmonized_inbound_qty, 0.0) * GREATEST(0.0, 1.0 - (sp.sim_transit_delay_days * dp.transit_decay_rate)) * GREATEST(0.0, 1.0 - sp.sim_quarantine_defect_pct), 2)
                ELSE COALESCE(pa.harmonized_inbound_qty, 0.0)
            END
        ) AS harmonized_total_available_qty
    FROM tonoplast.PRODUCTION_SCHEDULES ps
    CROSS JOIN sim_params sp
    CROSS JOIN domain_policy dp
    JOIN bom_tree b
        ON ps.parent_part_num = b.root_parent_part_num
    JOIN tonoplast.ITEM_MASTER im
        ON b.component_part_num = im.internal_part_num
    LEFT JOIN inv_by_part inv
        ON b.component_part_num = inv.internal_part_num
    LEFT JOIN po_asn_rollup pa
        ON b.component_part_num = pa.internal_part_num
),
core AS (
    SELECT
        bb.*,
        ROUND(GREATEST(0.0, bb.gross_required_qty - bb.legacy_total_available_qty), 2) AS legacy_deficit_qty,
        ROUND(GREATEST(0.0, bb.gross_required_qty - bb.harmonized_total_available_qty), 2) AS true_net_deficit_qty,
        ROUND(LEAST(dp.planning_horizon_hours, COALESCE(bb.legacy_total_available_qty / NULLIF(bb.hourly_burn_qty, 0), dp.planning_horizon_hours)), 1) AS hours_to_starvation_legacy,
        ROUND(LEAST(dp.planning_horizon_hours, COALESCE(bb.harmonized_total_available_qty / NULLIF(bb.hourly_burn_qty, 0), dp.planning_horizon_hours)), 1) AS hours_to_starvation_harmonized,
        LEAST(bb.planned_output_units, CEIL(ROUND(GREATEST(0.0, bb.gross_required_qty - bb.legacy_total_available_qty), 2) / NULLIF(bb.qty_per_assembly, 0))) AS starved_parent_units_legacy,
        LEAST(bb.planned_output_units, CEIL(ROUND(GREATEST(0.0, bb.gross_required_qty - bb.harmonized_total_available_qty), 2) / NULLIF(bb.qty_per_assembly, 0))) AS starved_parent_units_net,
        ROUND(LEAST(bb.planned_output_units, CEIL(ROUND(GREATEST(0.0, bb.gross_required_qty - bb.legacy_total_available_qty), 2) / NULLIF(bb.qty_per_assembly, 0))) * bb.finished_unit_value, 2) AS revenue_at_risk_legacy,
        ROUND(LEAST(bb.planned_output_units, CEIL(ROUND(GREATEST(0.0, bb.gross_required_qty - bb.harmonized_total_available_qty), 2) / NULLIF(bb.qty_per_assembly, 0))) * bb.finished_unit_value, 2) AS revenue_at_risk_net,
        ROUND(GREATEST(0.0, dp.planning_horizon_hours - ROUND(LEAST(dp.planning_horizon_hours, COALESCE(bb.harmonized_total_available_qty / NULLIF(bb.hourly_burn_qty, 0), dp.planning_horizon_hours)), 1)), 1) AS downtime_hours_net,
        ROUND(ROUND(GREATEST(0.0, dp.planning_horizon_hours - ROUND(LEAST(dp.planning_horizon_hours, COALESCE(bb.harmonized_total_available_qty / NULLIF(bb.hourly_burn_qty, 0), dp.planning_horizon_hours)), 1)), 1) * bb.downtime_burn_rate_hr, 2) AS plant_idle_cost,
        CASE
            WHEN (dp.freight_base > 0 OR dp.freight_weight_tariff > 0)
             AND ROUND(GREATEST(0.0, bb.gross_required_qty - bb.harmonized_total_available_qty), 2) > 0
            THEN ROUND(
                CASE
                    WHEN dp.freight_max > 0
                    THEN LEAST(dp.freight_max, GREATEST(dp.freight_base, dp.freight_base + ROUND(GREATEST(0.0, bb.gross_required_qty - bb.harmonized_total_available_qty), 2) * bb.unit_weight_kg * dp.freight_weight_tariff))
                    ELSE dp.freight_base + ROUND(GREATEST(0.0, bb.gross_required_qty - bb.harmonized_total_available_qty), 2) * bb.unit_weight_kg * dp.freight_weight_tariff
                END,
                2
            )
            ELSE 0.0
        END AS expedited_freight_cost
    FROM base_bom bb
    CROSS JOIN domain_policy dp
)
SELECT
    core.*,
    ROUND(core.revenue_at_risk_net + core.plant_idle_cost, 2) AS total_stoppage_exposure
FROM core;

-- 4. Operational Exposure & Plant Downtime Summary View
CREATE OR REPLACE VIEW tonoplast.vw_exposure_summary AS
WITH domain_policy AS (
    SELECT
        COALESCE(MAX(CASE WHEN policy_key = 'EBITDA_MARGIN_RATIO' THEN policy_value END), 0.15) AS ebitda_margin_ratio
    FROM tonoplast.POLICY_PARAMETERS
)
SELECT
    COALESCE(SUM(revenue_at_risk_legacy), 0.0) AS unreconciled_exposure,
    COALESCE(SUM(revenue_at_risk_net), 0.0) AS net_exposure,
    GREATEST(0.0, COALESCE(SUM(revenue_at_risk_legacy) - SUM(revenue_at_risk_net), 0.0)) AS false_alarm_value_cleared,
    COALESCE(SUM(plant_idle_cost), 0.0) AS plant_idle_cost,
    ROUND(COALESCE(SUM(revenue_at_risk_net), 0.0) * dp.ebitda_margin_ratio, 2) AS contribution_margin_at_risk,
    ROUND(COALESCE(SUM(plant_idle_cost), 0.0) + (COALESCE(SUM(revenue_at_risk_net), 0.0) * dp.ebitda_margin_ratio), 2) AS unrecoverable_stoppage_exposure,
    COALESCE(SUM(revenue_at_risk_net), 0.0) + COALESCE(SUM(plant_idle_cost), 0.0) AS total_stoppage_exposure,
    COALESCE(SUM(expedited_freight_cost), 0.0) AS estimated_expedite_cost
FROM tonoplast.vw_bom_line_starvation_risk
CROSS JOIN domain_policy dp
GROUP BY dp.ebitda_margin_ratio;

-- 5. Actionable Reconciliation Queue View (Left Joins POs so Unmatched POs surface cleanly)
CREATE OR REPLACE VIEW tonoplast.vw_triage_dispatch_queue AS
WITH comp_blast AS (
    SELECT
        component_part_num AS resolved_part_num,
        STRING_AGG(DISTINCT assembly_line_id, ', ') AS affected_lines,
        SUM(gross_required_qty) AS gross_required_qty,
        MIN(true_pickable_atp_qty) AS true_pickable_atp_qty,
        MIN(phantom_inventory_qty) AS phantom_inventory_qty,
        MIN(po_ordered_qty) AS po_ordered_qty,
        MIN(hours_to_starvation_legacy) AS min_hours_to_stop_legacy,
        MIN(hours_to_starvation_harmonized) AS min_hours_to_stop_harmonized,
        SUM(revenue_at_risk_legacy) AS revenue_at_risk_legacy,
        SUM(revenue_at_risk_net) AS revenue_at_risk_net,
        SUM(true_net_deficit_qty) AS true_net_deficit_qty,
        MAX(downtime_burn_rate_hr) AS downtime_burn_rate_hr,
        SUM(plant_idle_cost) AS plant_idle_cost,
        SUM(total_stoppage_exposure) AS total_stoppage_exposure,
        SUM(expedited_freight_cost) AS expedited_freight_cost
    FROM tonoplast.vw_bom_line_starvation_risk
    GROUP BY component_part_num
),
po_rollup AS (
    SELECT
        po_number,
        SUM(ordered_qty) AS po_total_ordered_qty
    FROM tonoplast.PURCHASE_ORDER_LINES
    GROUP BY po_number
),
triage_base AS (
    SELECT
        a.*,
        (po.po_number IS NOT NULL) AS po_matched,
        COALESCE(
            cb.affected_lines,
            CASE WHEN po.po_number IS NULL THEN 'UNMATCHED_PO' ELSE 'BUFFER_REPLENISHMENT' END
        ) AS affected_lines,
        COALESCE(cb.gross_required_qty, 0.0) AS gross_required_qty,
        COALESCE(cb.true_pickable_atp_qty, 0.0) AS true_pickable_atp_qty,
        COALESCE(cb.phantom_inventory_qty, 0.0) AS phantom_inventory_qty,
        COALESCE(cb.po_ordered_qty, po.po_total_ordered_qty, 0.0) AS po_ordered_qty,
        COALESCE(cb.min_hours_to_stop_legacy, 48.0) AS min_hours_to_stop_legacy,
        COALESCE(cb.min_hours_to_stop_harmonized, 48.0) AS min_hours_to_stop_harmonized,
        CASE WHEN a.transmission_seq > 1 THEN 0.0 ELSE COALESCE(cb.revenue_at_risk_legacy, 0.0) END AS revenue_at_risk_legacy,
        CASE WHEN a.transmission_seq > 1 THEN 0.0 ELSE COALESCE(cb.revenue_at_risk_net, 0.0) END AS revenue_at_risk_net,
        CASE WHEN a.transmission_seq > 1 THEN 0.0 ELSE COALESCE(cb.true_net_deficit_qty, 0.0) END AS true_net_deficit_qty,
        COALESCE(cb.downtime_burn_rate_hr, 0.0) AS downtime_burn_rate_hr,
        CASE WHEN a.transmission_seq > 1 THEN 0.0 ELSE COALESCE(cb.plant_idle_cost, 0.0) END AS plant_idle_cost,
        CASE WHEN a.transmission_seq > 1 THEN 0.0 ELSE COALESCE(cb.total_stoppage_exposure, 0.0) END AS total_stoppage_exposure,
        CASE WHEN a.transmission_seq > 1 THEN 0.0 ELSE COALESCE(cb.expedited_freight_cost, 0.0) END AS expedited_freight_cost
    FROM tonoplast.vw_asn_harmonized_lineage a
    LEFT JOIN po_rollup po
        ON a.po_number_ref = po.po_number
    LEFT JOIN comp_blast cb
        ON a.resolved_part_num = cb.resolved_part_num
    WHERE COALESCE(a.legacy_etl_status, '') != 'HISTORICAL_ARCHIVE'
      AND (
          a.legacy_etl_status IN ('QUARANTINED', 'PENDING_RECON')
          OR po.po_number IS NULL
          OR a.sku_match_method IN ('UNRESOLVED', 'REVISION_MISMATCH_SUSPECTED', 'NUMERIC_TRANSPOSITION_SUSPECTED', 'FUZZY_MATCH_REVIEW_BAND')
          OR a.harmonized_eta_date IS NULL
          OR a.transmission_seq > 1
      )
)
SELECT
    tb.*,
    CASE
        WHEN tb.transmission_seq > 1 THEN 'DUPLICATE_PAYLOAD_SUPPRESSED'
        WHEN NOT tb.po_matched THEN 'UNMATCHED_PO'
        WHEN tb.sku_match_method IN ('UNRESOLVED', 'REVISION_MISMATCH_SUSPECTED', 'NUMERIC_TRANSPOSITION_SUSPECTED') THEN 'SKU_REVIEW_REQUIRED'
        WHEN tb.harmonized_eta_date IS NULL THEN 'INVALID_OR_MISSING_ETA'
        WHEN tb.true_net_deficit_qty > 0 THEN 'CRITICAL_SHORT_SHIPMENT_EXPOSED'
        WHEN tb.revenue_at_risk_legacy > 0 AND tb.true_net_deficit_qty = 0 THEN 'FALSE_STARVATION_CLEARED_BY_UDF'
        WHEN COALESCE(tb.po_ordered_qty, 0.0) > 0 AND tb.harmonized_shipped_qty < tb.po_ordered_qty THEN 'SHORT_AGAINST_PO'
        WHEN tb.legacy_etl_status = 'PENDING_RECON'
         AND tb.sku_match_method = 'EXACT_MATCH'
         AND UPPER(TRIM(tb.raw_shipped_uom)) = UPPER(TRIM(tb.canonical_uom))
        THEN 'CLEAN_MATCH'
        ELSE 'HARMONIZED_BUFFER_RESTORED'
    END AS operational_verdict
FROM triage_base tb
ORDER BY tb.revenue_at_risk_net DESC, tb.po_matched ASC, tb.revenue_at_risk_legacy DESC, tb.true_net_deficit_qty DESC;

-- 6. 3-Way Accounts Payable Reconciliation View (PO <-> ASN/GRN <-> Supplier Invoice)
CREATE OR REPLACE VIEW tonoplast.vw_ap_three_way_reconciliation AS
WITH grn_by_po_line AS (
    SELECT
        po_number_ref,
        COALESCE(po_line_number_ref, 1) AS po_line_number_ref,
        SUM(harmonized_shipped_qty) AS harmonized_asn_received_qty,
        STRING_AGG(DISTINCT asn_number, ', ') AS matched_asn_numbers,
        COUNT(CASE WHEN transmission_seq = 1 THEN 1 END) AS matched_asn_count
    FROM tonoplast.vw_asn_harmonized_lineage
    WHERE COALESCE(legacy_etl_status, '') != 'HISTORICAL_ARCHIVE'
    GROUP BY po_number_ref, COALESCE(po_line_number_ref, 1)
),
explicit_grn_named AS (
    SELECT
        UPPER(TRIM(CAST(po_number_ref AS VARCHAR))) AS po_key,
        COALESCE(po_line_number_ref, 1) AS po_line_number_ref,
        UPPER(TRIM(grn_number_ref)) AS grn_key,
        MAX(grn_received_qty) AS grn_qty
    FROM tonoplast.SUPPLIER_INVOICES
    WHERE grn_received_qty IS NOT NULL
      AND TRIM(COALESCE(grn_number_ref, '')) != ''
    GROUP BY
        UPPER(TRIM(CAST(po_number_ref AS VARCHAR))),
        COALESCE(po_line_number_ref, 1),
        UPPER(TRIM(grn_number_ref))
),
explicit_grn_by_po_line AS (
    SELECT
        po_key,
        po_line_number_ref,
        COALESCE(SUM(named_qty), MAX(blank_qty)) AS explicit_po_line_grn_qty
    FROM (
        SELECT po_key, po_line_number_ref, grn_qty AS named_qty, CAST(NULL AS DOUBLE) AS blank_qty
        FROM explicit_grn_named
        UNION ALL
        SELECT
            UPPER(TRIM(CAST(po_number_ref AS VARCHAR))) AS po_key,
            COALESCE(po_line_number_ref, 1) AS po_line_number_ref,
            CAST(NULL AS DOUBLE) AS named_qty,
            MAX(grn_received_qty) AS blank_qty
        FROM tonoplast.SUPPLIER_INVOICES
        WHERE grn_received_qty IS NOT NULL
          AND TRIM(COALESCE(grn_number_ref, '')) = ''
        GROUP BY
            UPPER(TRIM(CAST(po_number_ref AS VARCHAR))),
            COALESCE(po_line_number_ref, 1)
    ) combined
    GROUP BY po_key, po_line_number_ref
),
po_chk_set AS (
    SELECT DISTINCT po_number
    FROM tonoplast.PURCHASE_ORDER_LINES
),
inv_prep AS (
    SELECT
        inv.invoice_line_id,
        inv.invoice_number,
        inv.invoice_date,
        CASE
            WHEN UPPER(TRIM(COALESCE(inv.supplier_id, ''))) IN ('', 'UNSPECIFIED')
                 AND po.supplier_id IS NOT NULL
            THEN po.supplier_id
            ELSE COALESCE(NULLIF(TRIM(inv.supplier_id), ''), 'UNSPECIFIED')
        END AS supplier_id,
        COALESCE(sup.supplier_name, po.supplier_id, inv.supplier_id, 'UNSPECIFIED') AS supplier_name,
        inv.po_number_ref,
        COALESCE(inv.po_line_number_ref, 1) AS po_line_number_ref,
        COALESCE(NULLIF(TRIM(inv.grn_number_ref), ''), grn.matched_asn_numbers, '') AS grn_number_ref,
        inv.raw_supplier_sku,
        (po_chk.po_number IS NOT NULL) AS po_exists,
        (po.po_line_id IS NOT NULL) AS po_line_matched,
        po.internal_part_num AS po_part_num,
        COALESCE(po.ordered_qty, 0.0) AS raw_po_ordered_qty,
        po.ordered_uom AS po_ordered_uom,
        COALESCE(po.unit_price, 0.0) AS raw_po_unit_price,
        CASE
            WHEN NULLIF(TRIM(COALESCE(inv.raw_supplier_sku, '')), '') IS NULL THEN po.internal_part_num
            WHEN MIN(xref.internal_part_num) IS NOT NULL THEN MIN(xref.internal_part_num)
            WHEN po.internal_part_num IS NOT NULL AND (
                UPPER(TRIM(inv.raw_supplier_sku)) = UPPER(TRIM(po.internal_part_num))
                OR REGEXP_REPLACE(UPPER(TRIM(inv.raw_supplier_sku)), '[^A-Z0-9]', '', 'g')
                   = REGEXP_REPLACE(UPPER(TRIM(po.internal_part_num)), '[^A-Z0-9]', '', 'g')
            ) THEN po.internal_part_num
            ELSE udf_resolve_supplier_sku(inv.raw_supplier_sku, po.internal_part_num, NULL).resolved_part_num
        END AS resolved_part_num,
        inv.billed_qty,
        inv.billed_uom,
        inv.billed_unit_price,
        ROUND(
            CASE
                WHEN COALESCE(inv.billed_line_amount, 0.0) > 0 THEN inv.billed_line_amount
                ELSE COALESCE(inv.billed_qty, 0.0) * COALESCE(inv.billed_unit_price, 0.0)
            END,
            2
        ) AS effective_billed_line_amount,
        COALESCE(exp.explicit_po_line_grn_qty, grn.harmonized_asn_received_qty, 0.0) AS effective_grn_received_qty,
        COALESCE(grn.matched_asn_count, 0) AS matched_asn_count,
        inv.invoice_status,
        inv.ingested_at
    FROM tonoplast.SUPPLIER_INVOICES inv
    LEFT JOIN po_chk_set po_chk
        ON inv.po_number_ref = po_chk.po_number
    LEFT JOIN tonoplast.PURCHASE_ORDER_LINES po
        ON inv.po_number_ref = po.po_number
       AND COALESCE(inv.po_line_number_ref, 1) = po.line_number
    LEFT JOIN tonoplast.SUPPLIER_MASTER sup
        ON CASE
               WHEN UPPER(TRIM(COALESCE(inv.supplier_id, ''))) IN ('', 'UNSPECIFIED') THEN po.supplier_id
               ELSE TRIM(inv.supplier_id)
           END = sup.supplier_id
    LEFT JOIN grn_by_po_line grn
        ON inv.po_number_ref = grn.po_number_ref
       AND COALESCE(inv.po_line_number_ref, 1) = grn.po_line_number_ref
    LEFT JOIN explicit_grn_by_po_line exp
        ON UPPER(TRIM(CAST(inv.po_number_ref AS VARCHAR))) = exp.po_key
       AND COALESCE(inv.po_line_number_ref, 1) = exp.po_line_number_ref
    LEFT JOIN tonoplast.SUPPLIER_CATALOG_CROSS_REF xref
        ON (
            xref.supplier_id = CASE
                WHEN UPPER(TRIM(COALESCE(inv.supplier_id, ''))) IN ('', 'UNSPECIFIED') THEN po.supplier_id
                ELSE TRIM(inv.supplier_id)
            END
            OR xref.supplier_id = 'GLOBAL'
        )
       AND REGEXP_REPLACE(UPPER(TRIM(COALESCE(inv.raw_supplier_sku, ''))), '[^A-Z0-9]', '', 'g') = xref.clean_supplier_part_num
       AND xref.is_active = TRUE
    GROUP BY
        inv.invoice_line_id, inv.invoice_number, inv.invoice_date, inv.supplier_id, sup.supplier_name,
        inv.po_number_ref, inv.po_line_number_ref, inv.grn_number_ref, inv.raw_supplier_sku,
        po_chk.po_number, po.po_line_id, po.supplier_id, po.internal_part_num,
        po.ordered_qty, po.ordered_uom, po.unit_price,
        inv.billed_qty, inv.billed_uom, inv.billed_unit_price, inv.billed_line_amount,
        exp.explicit_po_line_grn_qty, grn.harmonized_asn_received_qty, grn.matched_asn_numbers,
        grn.matched_asn_count, inv.invoice_status, inv.ingested_at
),
inv_harmonized AS (
    SELECT
        ip.*,
        COALESCE(im.base_uom, ip.po_ordered_uom, ip.billed_uom, 'EA') AS canonical_uom,
        im.part_description,
        udf_normalize_uom(
            ip.billed_qty,
            ip.billed_uom,
            COALESCE(im.base_uom, ip.po_ordered_uom, ip.billed_uom, 'EA'),
            COALESCE(im.standard_pack_size_ea, 1.0),
            COALESCE(im.unit_weight_kg, 1.0)
        ) AS harmonized_billed_qty,
        CASE
            WHEN NOT ip.po_line_matched THEN 0.0
            WHEN UPPER(TRIM(COALESCE(ip.po_ordered_uom, ''))) = UPPER(TRIM(COALESCE(im.base_uom, ip.po_ordered_uom, ip.billed_uom, 'EA')))
            THEN ip.raw_po_ordered_qty
            ELSE udf_normalize_uom(
                ip.raw_po_ordered_qty,
                ip.po_ordered_uom,
                COALESCE(im.base_uom, ip.po_ordered_uom, ip.billed_uom, 'EA'),
                COALESCE(im.standard_pack_size_ea, 1.0),
                COALESCE(im.unit_weight_kg, 1.0)
            )
        END AS po_ordered_qty,
        ROW_NUMBER() OVER (
            PARTITION BY
                UPPER(TRIM(CAST(ip.supplier_id AS VARCHAR))),
                UPPER(TRIM(CAST(ip.invoice_number AS VARCHAR))),
                UPPER(TRIM(CAST(ip.po_number_ref AS VARCHAR))),
                ip.po_line_number_ref,
                ROUND(ip.effective_billed_line_amount, 2)
            ORDER BY ip.ingested_at ASC, ip.invoice_line_id ASC
        ) AS dup_invoice_seq
    FROM inv_prep ip
    LEFT JOIN tonoplast.ITEM_MASTER im
        ON ip.resolved_part_num = im.internal_part_num
),
inv_scored AS (
    SELECT
        ih.invoice_line_id,
        ih.invoice_number,
        ih.invoice_date,
        ih.supplier_id,
        ih.supplier_name,
        ih.po_number_ref,
        ih.po_line_number_ref,
        ih.grn_number_ref,
        ih.po_exists,
        ih.po_line_matched,
        ih.raw_supplier_sku,
        ih.resolved_part_num AS internal_part_num,
        ih.part_description,
        ih.canonical_uom,
        ih.billed_qty,
        ih.billed_uom,
        ih.harmonized_billed_qty,
        ih.effective_grn_received_qty,
        ih.po_ordered_qty,
        ih.matched_asn_count,
        CASE
            WHEN NOT ih.po_line_matched OR ih.raw_po_unit_price <= 0 THEN 0.0
            WHEN ih.po_ordered_qty > 0 AND ih.raw_po_ordered_qty > 0 AND ABS(ih.po_ordered_qty - ih.raw_po_ordered_qty) > 0.001
            THEN ROUND((ih.raw_po_ordered_qty * ih.raw_po_unit_price) / ih.po_ordered_qty, 4)
            ELSE ROUND(ih.raw_po_unit_price, 4)
        END AS po_unit_price,
        CASE
            WHEN ih.harmonized_billed_qty > 0 THEN ROUND(ih.effective_billed_line_amount / ih.harmonized_billed_qty, 4)
            ELSE ROUND(ih.billed_unit_price, 4)
        END AS effective_billed_unit_price,
        ih.effective_billed_line_amount AS billed_line_amount,
        (ih.dup_invoice_seq > 1) AS has_duplicate_flag,
        ih.dup_invoice_seq,
        ih.invoice_status,
        ih.ingested_at
    FROM inv_harmonized ih
),
inv_cumulative AS (
    SELECT
        s.*,
        CASE
            WHEN s.has_duplicate_flag THEN 0.0
            ELSE COALESCE(
                SUM(CASE WHEN NOT s.has_duplicate_flag THEN s.harmonized_billed_qty ELSE 0.0 END) OVER (
                    PARTITION BY UPPER(TRIM(CAST(s.po_number_ref AS VARCHAR))), s.po_line_number_ref
                    ORDER BY s.invoice_date ASC NULLS LAST, s.ingested_at ASC, s.invoice_line_id ASC
                    ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING
                ),
                0.0
            )
        END AS prior_billed_qty
    FROM inv_scored s
),
inv_capacity AS (
    SELECT
        c.*,
        CASE
            WHEN c.has_duplicate_flag OR NOT c.po_exists THEN 0.0
            ELSE ROUND(GREATEST(0.0, c.effective_grn_received_qty - c.prior_billed_qty), 4)
        END AS remaining_grn_qty,
        CASE
            WHEN c.has_duplicate_flag OR NOT c.po_exists THEN 0.0
            ELSE ROUND(
                LEAST(
                    c.harmonized_billed_qty,
                    GREATEST(0.0, c.effective_grn_received_qty - c.prior_billed_qty)
                ),
                4
            )
        END AS covered_grn_qty
    FROM inv_cumulative c
),
inv_variances AS (
    SELECT
        s.*,
        CASE
            WHEN s.has_duplicate_flag OR NOT s.po_exists THEN 0.0
            ELSE ROUND(GREATEST(0.0, s.harmonized_billed_qty - s.remaining_grn_qty), 4)
        END AS excess_billed_qty,
        CASE
            WHEN s.has_duplicate_flag OR NOT s.po_exists THEN 0.0
            ELSE ROUND(GREATEST(0.0, s.harmonized_billed_qty - s.remaining_grn_qty) * s.effective_billed_unit_price, 2)
        END AS qty_overbill_amount,
        CASE
            WHEN s.has_duplicate_flag OR NOT s.po_exists OR s.po_unit_price <= 0 THEN 0.0
            ELSE ROUND(GREATEST(0.0, s.effective_billed_unit_price - s.po_unit_price), 4)
        END AS rate_variance_per_unit,
        CASE
            WHEN s.has_duplicate_flag OR NOT s.po_exists OR s.po_unit_price <= 0 THEN 0.0
            ELSE ROUND(s.covered_grn_qty * GREATEST(0.0, s.effective_billed_unit_price - s.po_unit_price), 2)
        END AS rate_overcharge_amount,
        CASE
            WHEN s.po_exists AND s.po_ordered_qty > 0 THEN ROUND(GREATEST(0.0, s.po_ordered_qty - s.effective_grn_received_qty), 4)
            ELSE 0.0
        END AS short_delivery_qty
    FROM inv_capacity s
)
SELECT
    v.*,
    (v.rate_overcharge_amount > 0.01) AS has_rate_overcharge,
    (v.qty_overbill_amount > 0.01) AS has_qty_overbill,
    (v.short_delivery_qty > 0.01) AS has_short_delivery,
    CASE
        WHEN v.has_duplicate_flag OR NOT v.po_exists THEN v.billed_line_amount
        ELSE ROUND(v.qty_overbill_amount + v.rate_overcharge_amount, 2)
    END AS disputed_cash_amount,
    ROUND(
        GREATEST(
            0.0,
            v.billed_line_amount - (
                CASE
                    WHEN v.has_duplicate_flag OR NOT v.po_exists THEN v.billed_line_amount
                    ELSE ROUND(v.qty_overbill_amount + v.rate_overcharge_amount, 2)
                END
            )
        ),
        2
    ) AS approved_payable_amount,
    CASE
        WHEN v.has_duplicate_flag THEN 'DUPLICATE_INVOICE'
        WHEN NOT v.po_exists THEN 'UNMATCHED_PO'
        WHEN v.rate_overcharge_amount > 0.01 THEN 'RATE_ABOVE_PO'
        WHEN v.qty_overbill_amount > 0.01 THEN 'INVOICE_EXCEEDS_GRN'
        WHEN v.short_delivery_qty > 0.01 THEN 'SHORT_DELIVERY_VARIANCE'
        ELSE 'CLEAN_3WAY_MATCH'
    END AS ap_verdict
FROM inv_variances v
ORDER BY disputed_cash_amount DESC, v.billed_line_amount DESC, v.invoice_number ASC;
