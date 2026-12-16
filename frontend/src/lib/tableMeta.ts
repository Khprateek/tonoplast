export interface CanonicalTableMeta {
  label: string;
  tier: 'core' | 'supporting';
  step?: number;
  hint: string;
}

export const CANONICAL_TABLE_META: Record<string, CanonicalTableMeta> = {
  PURCHASE_ORDER_LINES: {
    label: 'Purchase Orders',
    tier: 'core',
    step: 1,
    hint: 'Open PO quantities, rates & promised dates',
  },
  ITEM_MASTER: {
    label: 'Item Master & UOM',
    tier: 'core',
    step: 2,
    hint: 'Canonical SKUs, base UOM & pack conversions',
  },
  WAREHOUSE_INVENTORY_LEDGER: {
    label: 'Warehouse Stock',
    tier: 'core',
    step: 3,
    hint: 'Physical counts, allocated & QA hold stock',
  },
  ASN_LINES_RAW: {
    label: 'Inbound ASNs',
    tier: 'core',
    step: 4,
    hint: 'Raw supplier dispatch notices for queue triage',
  },
  SUPPLIER_INVOICES: {
    label: 'Supplier Invoices',
    tier: 'core',
    step: 5,
    hint: 'Vendor bills for 3-Way AP cash defense',
  },
  BILL_OF_MATERIALS: {
    label: 'Bill of Materials',
    tier: 'supporting',
    hint: 'Parent-component BOM & scrap rates',
  },
  PRODUCTION_SCHEDULES: {
    label: 'Production Schedules',
    tier: 'supporting',
    hint: 'Line burn rate & downtime exposure',
  },
  SUPPLIER_MASTER: {
    label: 'Suppliers & Dates',
    tier: 'supporting',
    hint: 'Vendor directory & regional date formats',
  },
  SUPPLIER_CATALOG_CROSS_REF: {
    label: 'SKU Alias Cross-Ref',
    tier: 'supporting',
    hint: 'Supplier SKU -> internal SKU mappings',
  },
};

export const TRIAGE_VERDICT_LABELS: Record<string, { label: string; isRisk: boolean }> = {
  CRITICAL_SHORT_SHIPMENT_EXPOSED: { label: 'Line Shortage', isRisk: true },
  SHORT_AGAINST_PO: { label: 'Short vs PO', isRisk: true },
  UNMATCHED_PO: { label: 'Unmatched PO', isRisk: true },
  SKU_REVIEW_REQUIRED: { label: 'SKU Review', isRisk: true },
  INVALID_OR_MISSING_ETA: { label: 'Missing ETA', isRisk: true },
  DUPLICATE_PAYLOAD_SUPPRESSED: { label: 'Duplicate ASN', isRisk: false },
  FALSE_STARVATION_CLEARED_BY_UDF: { label: 'UOM Resolved', isRisk: false },
  HARMONIZED_BUFFER_RESTORED: { label: 'Buffer Restored', isRisk: false },
  CLEAN_MATCH: { label: 'Clean Match', isRisk: false },
};

export function getTableLabel(tableName: string): string {
  return CANONICAL_TABLE_META[tableName]?.label || tableName;
}

export function isTypingTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  const tag = target.tagName;
  return tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || target.isContentEditable;
}
