import { useEffect, useMemo, useRef, useState } from 'react';
import {
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Copy,
  Download,
  FileSpreadsheet,
  RotateCcw,
  Search,
  ShieldCheck,
  Sparkles,
  Upload,
  X,
} from 'lucide-react';
import type { SummaryDto, WorkspaceConfigDto } from '../lib/api';
import { api } from '../lib/api';
import { downloadCsv, formatCurrency, safeNumber } from '../lib/format';
import { CANONICAL_TABLE_META, isTypingTarget } from '../lib/tableMeta';

const ACTION_VERDICTS = new Set([
  'UNMATCHED_PO',
  'SKU_REVIEW_REQUIRED',
  'INVALID_OR_MISSING_ETA',
  'CRITICAL_SHORT_SHIPMENT_EXPOSED',
  'SHORT_AGAINST_PO',
]);

const VERDICT_LABELS: Record<string, { label: string; badge: string }> = {
  CRITICAL_SHORT_SHIPMENT_EXPOSED: { label: 'Line Shortage', badge: 'bg-danger-soft text-danger border-danger/30' },
  SHORT_AGAINST_PO: { label: 'Short vs PO', badge: 'bg-warning-soft text-warning border-warning/30' },
  UNMATCHED_PO: { label: 'Unmatched PO', badge: 'bg-danger-soft text-danger border-danger/30' },
  SKU_REVIEW_REQUIRED: { label: 'SKU Review', badge: 'bg-warning-soft text-warning border-warning/30' },
  INVALID_OR_MISSING_ETA: { label: 'Missing ETA', badge: 'bg-warning-soft text-warning border-warning/30' },
  DUPLICATE_PAYLOAD_SUPPRESSED: { label: 'Duplicate', badge: 'bg-surface-muted text-moss border-border' },
  FALSE_STARVATION_CLEARED_BY_UDF: { label: 'UOM Resolved', badge: 'bg-sage-soft text-forest border-forest/30' },
  HARMONIZED_BUFFER_RESTORED: { label: 'Buffer Restored', badge: 'bg-sage-soft text-forest border-forest/30' },
  CLEAN_MATCH: { label: 'Clean Match', badge: 'bg-sage-soft text-forest border-forest/30' },
};

const CORE_SETUP_STEPS = [
  'PURCHASE_ORDER_LINES',
  'ITEM_MASTER',
  'WAREHOUSE_INVENTORY_LEDGER',
  'ASN_LINES_RAW',
  'SUPPLIER_INVOICES',
] as const;

interface TriageTabProps {
  config: WorkspaceConfigDto | null;
  summary: SummaryDto | null;
  triageRows: Record<string, unknown>[];
  externalVerdict?: string;
  onVerdictChange?: (verdict: string) => void;
  onGoImport: (tableName?: string) => void;
  onLoadDemo: () => Promise<void>;
  onRefresh: () => Promise<void>;
}

export function TriageTab({
  config,
  summary,
  triageRows,
  externalVerdict,
  onVerdictChange,
  onGoImport,
  onLoadDemo,
  onRefresh,
}: TriageTabProps) {
  const [filterMode, setFilterMode] = useState<'all' | 'action' | 'resolved'>('all');
  const [verdictFilter, setVerdictFilter] = useState(externalVerdict || 'ALL');
  const [search, setSearch] = useState('');
  const [selectedAsn, setSelectedAsn] = useState('');
  const [inspectorOpen, setInspectorOpen] = useState(true);
  const [copiedId, setCopiedId] = useState(false);

  const [partInput, setPartInput] = useState('');
  const [qtyInput, setQtyInput] = useState('');
  const [uomInput, setUomInput] = useState('EA');
  const [etaInput, setEtaInput] = useState('');
  const [statusMsg, setStatusMsg] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const searchInputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (externalVerdict) {
      setVerdictFilter(externalVerdict);
      setFilterMode('all');
    }
  }, [externalVerdict]);

  const verdictOptions = useMemo(() => {
    const set = new Set<string>();
    for (const r of triageRows) {
      if (r.operational_verdict) set.add(String(r.operational_verdict));
    }
    return ['ALL', ...Array.from(set).sort()];
  }, [triageRows]);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return triageRows.filter((row) => {
      const verdict = String(row.operational_verdict || '');
      if (filterMode === 'action' && !ACTION_VERDICTS.has(verdict)) return false;
      if (filterMode === 'resolved' && ACTION_VERDICTS.has(verdict)) return false;
      if (verdictFilter !== 'ALL' && verdict !== verdictFilter) return false;
      if (!q) return true;
      return (
        String(row.asn_line_id || '').toLowerCase().includes(q) ||
        String(row.po_number_ref || '').toLowerCase().includes(q) ||
        String(row.supplier_name || '').toLowerCase().includes(q) ||
        String(row.raw_supplier_sku || '').toLowerCase().includes(q) ||
        String(row.resolved_part_num || '').toLowerCase().includes(q)
      );
    });
  }, [triageRows, filterMode, verdictFilter, search]);

  const activeIdx = useMemo(() => {
    if (!filtered.length) return -1;
    const found = filtered.findIndex((r) => String(r.asn_line_id) === selectedAsn);
    return found >= 0 ? found : 0;
  }, [filtered, selectedAsn]);

  const activeRow = activeIdx >= 0 ? filtered[activeIdx] : null;

  const populateForm = (row: Record<string, unknown>) => {
    setSelectedAsn(String(row.asn_line_id || ''));
    setPartInput(String(row.resolved_part_num || row.po_internal_part_num || ''));
    setQtyInput(String(safeNumber(row.harmonized_shipped_qty || row.raw_shipped_qty)));
    setUomInput(String(row.normalized_uom || row.po_ordered_uom || 'EA'));
    setEtaInput(String(row.normalized_eta_date || new Date().toISOString().slice(0, 10)).slice(0, 10));
    setStatusMsg(null);
    setInspectorOpen(true);
  };

  const stepRow = (delta: number) => {
    if (!filtered.length) return;
    const nextIdx = (activeIdx + delta + filtered.length) % filtered.length;
    populateForm(filtered[nextIdx]);
  };

  useEffect(() => {
    if (!triageRows.length) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.ctrlKey || e.metaKey || e.altKey) return;
      if (isTypingTarget(e.target)) {
        if (e.key === 'Escape' && e.target === searchInputRef.current) {
          searchInputRef.current?.blur();
        }
        return;
      }
      if (e.key === 'j' || e.key === 'ArrowDown') {
        e.preventDefault();
        stepRow(1);
      } else if (e.key === 'k' || e.key === 'ArrowUp') {
        e.preventDefault();
        stepRow(-1);
      } else if (e.key === '/') {
        e.preventDefault();
        searchInputRef.current?.focus();
      } else if (e.key === 'Escape') {
        setInspectorOpen(false);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  });

  if (!triageRows.length) {
    const counts = summary?.telemetry?.table_row_counts || {};
    const readyCount = CORE_SETUP_STEPS.filter((tbl) => (counts[tbl] ?? 0) > 0).length;
    return (
      <div className="flex-1 overflow-y-auto wb-scroll p-6 bg-ivory flex items-center justify-center">
        <div className="max-w-2xl w-full border border-border bg-surface rounded-sm shadow-xs overflow-hidden">
          <div className="px-5 py-3.5 border-b border-border bg-surface-muted flex flex-wrap items-center justify-between gap-2">
            <div>
              <div className="text-[10.5px] font-mono uppercase tracking-wider text-moss">
                Workspace Setup Checklist &bull; {readyCount}/{CORE_SETUP_STEPS.length} tables loaded
              </div>
              <h2 className="text-sm font-bold text-ink mt-0.5">
                Start Reconciling: Upload ERP Exports or Try the Sample Plant
              </h2>
            </div>
            <div className="flex items-center gap-2">
              <a
                href="/api/v1/templates"
                download="tonoplast_starter_templates.xlsx"
                className="h-7 px-2.5 rounded-sm border border-border bg-surface hover:border-forest text-[11px] font-semibold text-ink inline-flex items-center gap-1"
              >
                <FileSpreadsheet className="h-3.5 w-3.5 text-forest" />
                Templates (.xlsx)
              </a>
              <button
                type="button"
                onClick={onLoadDemo}
                className="h-7 px-3 rounded-sm bg-forest hover:bg-canopy text-white text-[11px] font-semibold inline-flex items-center gap-1.5"
              >
                <Sparkles className="h-3.5 w-3.5" />
                Load Demo Plant
              </button>
            </div>
          </div>

          <div className="divide-y divide-border-light">
            {CORE_SETUP_STEPS.map((tableName, i) => {
              const meta = CANONICAL_TABLE_META[tableName];
              const rowCount = counts[tableName] ?? 0;
              const done = rowCount > 0;
              return (
                <div key={tableName} className="px-5 py-2.5 flex items-center justify-between gap-3 hover:bg-ivory/70">
                  <div className="flex items-center gap-3 min-w-0">
                    {done ? (
                      <CheckCircle2 className="h-4 w-4 text-forest shrink-0" />
                    ) : (
                      <span className="h-4 w-4 rounded-full border border-border bg-ivory text-[10px] font-mono font-bold text-moss inline-flex items-center justify-center shrink-0">
                        {i + 1}
                      </span>
                    )}
                    <div className="min-w-0">
                      <div className="flex items-center gap-2">
                        <span className="text-xs font-semibold text-ink">{meta?.label || tableName}</span>
                        <span className="font-mono text-[10px] text-moss">{tableName}</span>
                      </div>
                      <div className="text-[11px] text-moss truncate">{meta?.hint}</div>
                    </div>
                  </div>
                  <div className="flex items-center gap-2 shrink-0">
                    {done && (
                      <span className="font-mono text-[11px] font-semibold text-forest tabular-nums">
                        {rowCount.toLocaleString()} rows
                      </span>
                    )}
                    <button
                      type="button"
                      onClick={() => onGoImport(tableName)}
                      className={`h-7 px-2.5 rounded-sm border text-[11px] font-semibold inline-flex items-center gap-1 ${
                        done
                          ? 'border-border bg-ivory text-moss hover:border-forest hover:text-ink'
                          : 'border-forest/40 bg-sage-soft text-canopy hover:bg-forest hover:text-white'
                      }`}
                    >
                      <Upload className="h-3 w-3" />
                      {done ? 'Update' : 'Import'}
                    </button>
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      </div>
    );
  }

  const actionCount = triageRows.filter((r) => ACTION_VERDICTS.has(String(r.operational_verdict || ''))).length;
  const resolvedCount = triageRows.length - actionCount;
  const totalExposureFiltered = filtered.reduce((acc, r) => acc + safeNumber(r.revenue_at_risk_net), 0);

  return (
    <div className="flex-1 min-h-0 flex flex-col overflow-hidden">
      {/* Dense Action & Filter Toolbar */}
      <div className="min-h-10 shrink-0 border-b border-border bg-surface-muted px-3 py-1 flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2 min-w-0">
          <span className="text-xs font-bold text-ink whitespace-nowrap">Dispatch Queue</span>

          <div className="inline-flex border border-border bg-surface rounded-sm p-0.5 text-[11px]">
            <button
              type="button"
              onClick={() => setFilterMode('all')}
              className={`px-2 py-0.5 font-medium rounded-xs ${filterMode === 'all' ? 'bg-forest text-white' : 'text-moss hover:text-ink'}`}
            >
              All ({triageRows.length})
            </button>
            <button
              type="button"
              onClick={() => setFilterMode('action')}
              className={`px-2 py-0.5 font-medium rounded-xs ${filterMode === 'action' ? 'bg-danger text-white' : 'text-moss hover:text-ink'}`}
            >
              Action ({actionCount})
            </button>
            <button
              type="button"
              onClick={() => setFilterMode('resolved')}
              className={`px-2 py-0.5 font-medium rounded-xs ${filterMode === 'resolved' ? 'bg-forest text-white' : 'text-moss hover:text-ink'}`}
            >
              Cleared ({resolvedCount})
            </button>
          </div>
        </div>

        <div className="flex items-center gap-1.5">
          <select
            aria-label="Filter Verdict"
            value={verdictFilter}
            onChange={(e) => {
              setVerdictFilter(e.target.value);
              onVerdictChange?.(e.target.value);
            }}
            className="h-7 rounded-sm border border-border bg-surface px-1.5 text-[11px] text-ink max-w-[140px]"
          >
            {verdictOptions.map((v) => (
              <option key={v} value={v}>
                {v === 'ALL' ? 'Verdict: All' : VERDICT_LABELS[v]?.label || v}
              </option>
            ))}
          </select>

          <div className="relative">
            <Search className="h-3 w-3 text-moss absolute left-2 top-2" />
            <input
              ref={searchInputRef}
              type="search"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search ASN, PO, SKU... (/)"
              className="h-7 w-40 sm:w-48 rounded-sm border border-border bg-surface pl-6 pr-2 text-[11px] text-ink placeholder:text-moss focus:outline-none focus:border-forest"
            />
          </div>

          <button
            type="button"
            onClick={() => downloadCsv('tonoplast_reconciliation_queue.csv', filtered)}
            className="h-7 px-2.5 rounded-sm border border-border bg-surface hover:border-forest text-[11px] font-semibold text-ink inline-flex items-center gap-1"
          >
            <Download className="h-3 w-3" />
            CSV
          </button>

          {!inspectorOpen && activeRow && (
            <button
              type="button"
              onClick={() => setInspectorOpen(true)}
              className="h-7 px-2 rounded-sm border border-forest bg-sage-soft text-[11px] font-semibold text-canopy"
            >
              Inspector
            </button>
          )}
        </div>
      </div>

      {/* Master-Detail Split Pane */}
      <div className="flex-1 min-h-0 flex overflow-hidden">
        {/* Center Dense Spreadsheet Grid */}
        <div className="flex-1 min-w-0 flex flex-col overflow-hidden">
          <div className="flex-1 overflow-auto wb-scroll">
            <table className="w-full border-collapse text-left text-[11.5px]">
              <thead className="sticky top-0 z-10 bg-surface-muted border-b border-border text-[10.5px] uppercase tracking-wider text-moss">
                <tr>
                  <th className="px-2 py-1.5 border-r border-border-light font-semibold">#</th>
                  <th className="px-2 py-1.5 border-r border-border-light font-semibold">Verdict</th>
                  <th className="px-2 py-1.5 border-r border-border-light font-semibold">Dispatch ID</th>
                  <th className="px-2 py-1.5 border-r border-border-light font-semibold">PO Ref</th>
                  <th className="px-2 py-1.5 border-r border-border-light font-semibold">Supplier</th>
                  <th className="px-2 py-1.5 border-r border-border-light font-semibold">Raw SKU / Qty</th>
                  <th className="px-2 py-1.5 border-r border-border-light font-semibold">Resolved Part</th>
                  <th className="px-2 py-1.5 border-r border-border-light text-right font-semibold">Norm / PO</th>
                  <th className="px-2 py-1.5 text-right font-semibold">Net Risk</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border-light">
                {filtered.slice(0, 250).map((row, idx) => {
                  const id = String(row.asn_line_id || '');
                  const verdict = String(row.operational_verdict || '');
                  const badge = VERDICT_LABELS[verdict] || {
                    label: verdict,
                    badge: 'bg-surface-muted text-ink border-border',
                  };
                  const isSelected = activeRow && String(activeRow.asn_line_id) === id;
                  const netRisk = safeNumber(row.revenue_at_risk_net);
                  return (
                    <tr
                      key={id || idx}
                      onClick={() => populateForm(row)}
                      className={`cursor-pointer ${
                        isSelected ? 'bg-sage-soft/75' : idx % 2 === 1 ? 'bg-ivory/50 hover:bg-sage-soft/30' : 'hover:bg-sage-soft/30'
                      }`}
                    >
                      <td className="px-2 py-1.5 border-r border-border-light font-mono text-[10px] text-moss tabular-nums">
                        {idx + 1}
                      </td>
                      <td className="px-2 py-1.5 border-r border-border-light whitespace-nowrap">
                        <span className={`inline-flex rounded-xs border px-1.5 py-0.5 text-[10px] font-semibold ${badge.badge}`}>
                          {badge.label}
                        </span>
                      </td>
                      <td className="px-2 py-1.5 border-r border-border-light font-mono font-semibold text-ink whitespace-nowrap">
                        {id}
                      </td>
                      <td className="px-2 py-1.5 border-r border-border-light font-mono text-moss whitespace-nowrap">
                        {String(row.po_number_ref || '—')}
                      </td>
                      <td className="px-2 py-1.5 border-r border-border-light text-ink max-w-[110px] truncate" title={String(row.supplier_name || '')}>
                        {String(row.supplier_name || row.supplier_id || '—')}
                      </td>
                      <td className="px-2 py-1.5 border-r border-border-light font-mono text-moss max-w-[140px] truncate" title={`${String(row.raw_supplier_sku || '')} (${safeNumber(row.raw_shipped_qty)} ${String(row.raw_shipped_uom || '')})`}>
                        {String(row.raw_supplier_sku || '')} ({safeNumber(row.raw_shipped_qty)} {String(row.raw_shipped_uom || '')})
                      </td>
                      <td className="px-2 py-1.5 border-r border-border-light font-mono text-forest font-medium whitespace-nowrap">
                        {String(row.resolved_part_num || '—')}
                      </td>
                      <td className="px-2 py-1.5 border-r border-border-light text-right font-mono tabular-nums whitespace-nowrap">
                        {safeNumber(row.harmonized_shipped_qty).toLocaleString()} / {safeNumber(row.po_ordered_qty).toLocaleString()}
                      </td>
                      <td className={`px-2 py-1.5 text-right font-mono font-semibold tabular-nums whitespace-nowrap ${netRisk > 0 ? 'text-danger' : 'text-moss'}`}>
                        {formatCurrency(netRisk, config || undefined)}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>

          {/* Grid Footer Strip */}
          <div className="h-7 shrink-0 border-t border-border bg-surface-muted px-3 flex items-center justify-between text-[11px] font-mono text-moss">
            <span>
              Showing {Math.min(250, filtered.length).toLocaleString()} of {filtered.length.toLocaleString()} filtered row(s)
            </span>
            <span>
              Filtered Net Risk: <strong className="text-ink">{formatCurrency(totalExposureFiltered, config || undefined)}</strong>
            </span>
          </div>
        </div>

        {/* Right Detail Match & Override Inspector Drawer (Oracle/Retool Style) */}
        {inspectorOpen && activeRow && (
          <aside className="flex w-[300px] sm:w-[310px] shrink-0 border-l border-border bg-ivory flex-col overflow-hidden">
            <div className="h-9 px-2.5 border-b border-border bg-surface flex items-center justify-between gap-1">
              <div className="flex items-center gap-1.5 min-w-0">
                <span className="text-[10.5px] font-bold uppercase tracking-wider text-moss">Detail</span>
                <span className="font-mono text-xs font-bold text-ink truncate">
                  {String(activeRow.asn_line_id)}
                </span>
                <button
                  type="button"
                  onClick={() => {
                    void navigator.clipboard?.writeText(String(activeRow.asn_line_id || ''));
                    setCopiedId(true);
                    window.setTimeout(() => setCopiedId(false), 1200);
                  }}
                  className="p-0.5 rounded-xs text-moss hover:text-forest hover:bg-surface-muted"
                  title="Copy ASN Dispatch ID"
                >
                  {copiedId ? <Check className="h-3 w-3 text-forest" /> : <Copy className="h-3 w-3" />}
                </button>
              </div>
              <div className="flex items-center gap-0.5 shrink-0">
                <button
                  type="button"
                  onClick={() => stepRow(-1)}
                  className="p-1 rounded-xs text-moss hover:text-ink hover:bg-surface-muted"
                  title="Previous row (k / ↑)"
                >
                  <ChevronUp className="h-3.5 w-3.5" />
                </button>
                <button
                  type="button"
                  onClick={() => stepRow(1)}
                  className="p-1 rounded-xs text-moss hover:text-ink hover:bg-surface-muted"
                  title="Next row (j / ↓)"
                >
                  <ChevronDown className="h-3.5 w-3.5" />
                </button>
                <button
                  type="button"
                  onClick={() => setInspectorOpen(false)}
                  className="p-1 rounded-xs text-moss hover:text-ink hover:bg-surface-muted"
                  title="Close Inspector (Esc)"
                >
                  <X className="h-3.5 w-3.5" />
                </button>
              </div>
            </div>

            <div className="flex-1 overflow-y-auto wb-scroll p-3 space-y-3 text-xs">
              {/* Comparison Matrix: Submitted ASN vs Harmonized / PO */}
              <div className="border border-border bg-surface rounded-sm overflow-hidden">
                <div className="px-2.5 py-1.5 bg-surface-muted border-b border-border-light flex items-center justify-between text-[10.5px] font-bold uppercase tracking-wider text-moss">
                  <span>ASN vs. PO Harmonization</span>
                  <span className="font-mono text-ink">{String(activeRow.po_number_ref || 'NO PO')}</span>
                </div>
                <table className="w-full text-[11px] border-collapse">
                  <thead className="bg-ivory border-b border-border-light text-[10px] uppercase text-moss">
                    <tr>
                      <th className="px-2 py-1 text-left">Field</th>
                      <th className="px-2 py-1 text-right">Raw ASN</th>
                      <th className="px-2 py-1 text-right">Norm / PO</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border-light font-mono">
                    <tr>
                      <td className="px-2 py-1 font-sans text-moss">SKU</td>
                      <td className="px-2 py-1 text-right text-ink">{String(activeRow.raw_supplier_sku || '—')}</td>
                      <td className="px-2 py-1 text-right text-forest font-semibold">{String(activeRow.resolved_part_num || '—')}</td>
                    </tr>
                    <tr>
                      <td className="px-2 py-1 font-sans text-moss">Quantity</td>
                      <td className="px-2 py-1 text-right text-ink">
                        {safeNumber(activeRow.raw_shipped_qty)} {String(activeRow.raw_shipped_uom || '')}
                      </td>
                      <td className="px-2 py-1 text-right text-ink font-semibold">
                        {safeNumber(activeRow.harmonized_shipped_qty).toLocaleString()} / {safeNumber(activeRow.po_ordered_qty).toLocaleString()}
                      </td>
                    </tr>
                    <tr>
                      <td className="px-2 py-1 font-sans text-moss">ETA Date</td>
                      <td className="px-2 py-1 text-right text-ink">{String(activeRow.raw_eta_date || '—')}</td>
                      <td className="px-2 py-1 text-right text-ink">{String(activeRow.normalized_eta_date || '—').slice(0, 10)}</td>
                    </tr>
                    <tr>
                      <td className="px-2 py-1 font-sans text-moss">Exposure</td>
                      <td className="px-2 py-1 text-right text-moss">Stoppage</td>
                      <td className="px-2 py-1 text-right font-bold text-danger">
                        {formatCurrency(activeRow.revenue_at_risk_net, config || undefined)}
                      </td>
                    </tr>
                  </tbody>
                </table>
              </div>

              {/* Manual Override & Cryptographic SHA-256 Form */}
              <div className="border border-border bg-surface rounded-sm p-3 space-y-2.5">
                <div className="flex items-center justify-between border-b border-border-light pb-1.5">
                  <span className="inline-flex items-center gap-1.5 text-[11px] font-bold uppercase tracking-wider text-ink">
                    <ShieldCheck className="h-3.5 w-3.5 text-forest" />
                    SHA-256 Planner Override
                  </span>
                </div>

                <label className="block space-y-1">
                  <span className="text-[10.5px] font-semibold text-moss uppercase">Resolved Part Num</span>
                  <input
                    value={partInput || String(activeRow.resolved_part_num || '')}
                    onChange={(e) => setPartInput(e.target.value)}
                    className="w-full h-7 rounded-sm border border-border bg-ivory px-2 font-mono text-xs text-ink focus:outline-none focus:border-forest"
                  />
                </label>

                <div className="grid grid-cols-2 gap-2">
                  <label className="block space-y-1">
                    <span className="text-[10.5px] font-semibold text-moss uppercase">Norm Qty</span>
                    <input
                      type="number"
                      value={qtyInput || String(safeNumber(activeRow.harmonized_shipped_qty || activeRow.raw_shipped_qty))}
                      onChange={(e) => setQtyInput(e.target.value)}
                      className="w-full h-7 rounded-sm border border-border bg-ivory px-2 font-mono text-xs text-ink focus:outline-none focus:border-forest"
                    />
                  </label>
                  <label className="block space-y-1">
                    <span className="text-[10.5px] font-semibold text-moss uppercase">Norm UOM</span>
                    <input
                      value={uomInput}
                      onChange={(e) => setUomInput(e.target.value)}
                      className="w-full h-7 rounded-sm border border-border bg-ivory px-2 font-mono text-xs text-ink focus:outline-none focus:border-forest"
                    />
                  </label>
                </div>

                <label className="block space-y-1">
                  <span className="text-[10.5px] font-semibold text-moss uppercase">Normalized ETA Date</span>
                  <input
                    type="date"
                    value={etaInput || String(activeRow.normalized_eta_date || new Date().toISOString().slice(0, 10)).slice(0, 10)}
                    onChange={(e) => setEtaInput(e.target.value)}
                    className="w-full h-7 rounded-sm border border-border bg-ivory px-2 font-mono text-xs text-ink focus:outline-none focus:border-forest"
                  />
                </label>

                {statusMsg && (
                  <div className="rounded-xs border border-forest/30 bg-sage-soft px-2 py-1 text-[11px] font-medium text-canopy">
                    {statusMsg}
                  </div>
                )}

                <div className="flex items-center gap-2 pt-1">
                  <button
                    type="button"
                    disabled={submitting}
                    onClick={async () => {
                      setSubmitting(true);
                      setStatusMsg(null);
                      try {
                        await api.approveOverride({
                          asn_line_id: String(activeRow.asn_line_id),
                          resolved_part_num: (partInput || String(activeRow.resolved_part_num || 'UNKNOWN')).trim(),
                          normalized_qty: safeNumber(qtyInput || activeRow.harmonized_shipped_qty),
                          normalized_uom: uomInput.trim() || 'EA',
                          normalized_eta_date: (etaInput || new Date().toISOString().slice(0, 10)).slice(0, 10),
                          action: 'PLANNER_APPROVED_EXPEDITE',
                          user: 'cockpit_operator',
                        });
                        await onRefresh();
                        setStatusMsg('Approved and appended to SHA-256 audit ledger.');
                      } catch (err) {
                        setStatusMsg(err instanceof Error ? err.message : 'Approval failed.');
                      } finally {
                        setSubmitting(false);
                      }
                    }}
                    className="flex-1 h-7 rounded-sm bg-forest hover:bg-canopy text-white text-[11px] font-semibold inline-flex items-center justify-center gap-1 disabled:opacity-50"
                  >
                    <Check className="h-3.5 w-3.5" />
                    Approve &amp; Log
                  </button>
                  <button
                    type="button"
                    disabled={submitting}
                    onClick={async () => {
                      setSubmitting(true);
                      setStatusMsg(null);
                      try {
                        await api.revertOverride(String(activeRow.asn_line_id));
                        await onRefresh();
                        setStatusMsg('Reverted override and logged rollback hash.');
                      } catch (err) {
                        setStatusMsg(err instanceof Error ? err.message : 'Revert failed.');
                      } finally {
                        setSubmitting(false);
                      }
                    }}
                    className="h-7 px-2.5 rounded-sm border border-border bg-ivory hover:border-danger text-ink text-[11px] font-semibold inline-flex items-center gap-1 disabled:opacity-50"
                  >
                    <RotateCcw className="h-3 w-3" />
                    Revert
                  </button>
                </div>
              </div>
            </div>
          </aside>
        )}
      </div>
    </div>
  );
}
