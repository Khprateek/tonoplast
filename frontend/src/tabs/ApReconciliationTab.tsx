import { useEffect, useMemo, useRef, useState } from 'react';
import { Check, ChevronDown, ChevronUp, Copy, Download, Search, X } from 'lucide-react';
import type { WorkspaceConfigDto } from '../lib/api';
import { downloadCsv, formatCurrency, safeNumber } from '../lib/format';
import { isTypingTarget } from '../lib/tableMeta';

const AP_LABELS: Record<string, { label: string; badge: string; hint: string }> = {
  DUPLICATE_INVOICE: {
    label: 'Duplicate Invoice',
    badge: 'bg-danger-soft text-danger border-danger/30',
    hint: 'Same vendor bill reference detected multiple times against receipt/PO.',
  },
  RATE_ABOVE_PO: {
    label: 'Rate Overcharge vs PO',
    badge: 'bg-warning-soft text-warning border-warning/30',
    hint: 'Effective billed unit price exceeds Purchase Order contract unit rate.',
  },
  INVOICE_EXCEEDS_GRN: {
    label: 'Billed Exceeds GRN',
    badge: 'bg-danger-soft text-danger border-danger/30',
    hint: 'Billed harmonized quantity exceeds physically received GRN quantity.',
  },
  UNMATCHED_PO: {
    label: 'Unmatched PO',
    badge: 'bg-warning-soft text-warning border-warning/30',
    hint: 'Invoice references a PO number absent from PURCHASE_ORDER_LINES.',
  },
  SHORT_DELIVERY_VARIANCE: {
    label: 'Short Delivery Variance',
    badge: 'bg-warning-soft text-warning border-warning/30',
    hint: 'GRN received quantity is lower than ordered PO quantity.',
  },
  CLEAN_3WAY_MATCH: {
    label: 'Clean 3-Way Match',
    badge: 'bg-sage-soft text-forest border-forest/30',
    hint: 'Invoice quantity and unit price match PO and verified GRN receipts.',
  },
};

interface ApReconciliationTabProps {
  config: WorkspaceConfigDto | null;
  apRows: Record<string, unknown>[];
  apSummary: Record<string, unknown>;
  onGoImport: () => void;
  onLoadDemo: () => Promise<void>;
}

export function ApReconciliationTab({
  config,
  apRows,
  apSummary,
  onGoImport,
  onLoadDemo,
}: ApReconciliationTabProps) {
  const [filterMode, setFilterMode] = useState<'all' | 'disputed' | 'flagged'>('all');
  const [search, setSearch] = useState('');
  const [selectedIdx, setSelectedIdx] = useState(0);
  const [inspectorOpen, setInspectorOpen] = useState(true);
  const [copiedInv, setCopiedInv] = useState(false);
  const searchInputRef = useRef<HTMLInputElement>(null);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return apRows.filter((row) => {
      if (filterMode === 'disputed' && safeNumber(row.disputed_cash_amount) <= 0) return false;
      if (filterMode === 'flagged' && String(row.ap_verdict || '') === 'CLEAN_3WAY_MATCH') return false;
      if (!q) return true;
      return (
        String(row.invoice_number || '').toLowerCase().includes(q) ||
        String(row.po_number_ref || '').toLowerCase().includes(q) ||
        String(row.internal_part_num || '').toLowerCase().includes(q) ||
        String(row.ap_verdict || '').toLowerCase().includes(q)
      );
    });
  }, [apRows, filterMode, search]);

  const activeRow = filtered[selectedIdx] || filtered[0] || null;

  const stepRow = (delta: number) => {
    if (!filtered.length) return;
    setSelectedIdx((prev) => (prev + delta + filtered.length) % filtered.length);
    setInspectorOpen(true);
  };

  useEffect(() => {
    if (!apRows.length) return;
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

  if (!apRows.length) {
    return (
      <div className="flex-1 flex items-center justify-center p-8 bg-ivory">
        <div className="max-w-lg w-full border border-border bg-surface p-6 space-y-4">
          <div className="text-[11px] font-mono uppercase tracking-wider text-moss">
            vw_ap_three_way_reconciliation &bull; 0 rows
          </div>
          <h2 className="text-base font-bold text-ink">3-Way AP Cash Defense (PO &harr; GRN &harr; Invoice)</h2>
          <p className="text-xs text-moss leading-relaxed">
            Upload vendor bills to <code>SUPPLIER_INVOICES</code> to audit billed quantities and unit prices against Purchase Orders and harmonized Goods Receipts before payment release.
          </p>
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              onClick={onGoImport}
              className="h-8 px-3.5 rounded-sm bg-forest text-white text-xs font-semibold hover:bg-canopy"
            >
              Import Invoices
            </button>
            <button
              type="button"
              onClick={onLoadDemo}
              className="h-8 px-3.5 rounded-sm border border-border bg-ivory text-ink text-xs font-semibold hover:border-forest"
            >
              Load Sample Plant &amp; AP Dataset
            </button>
          </div>
        </div>
      </div>
    );
  }

  const totalBilled = safeNumber(apSummary.total_billed_amount);
  const disputedCash = safeNumber(apSummary.disputed_cash_amount);
  const approvedPayable = safeNumber(apSummary.approved_payable_amount);
  const rateOver = safeNumber(apSummary.rate_overcharge_amount);
  const qtyOver = safeNumber(apSummary.qty_overbill_amount);
  const flaggedCount = safeNumber(apSummary.flagged_invoice_count);

  const billedQty = activeRow ? safeNumber(activeRow.harmonized_billed_qty) : 0;
  const grnQty = activeRow ? safeNumber(activeRow.effective_grn_received_qty) : 0;
  const billedRate = activeRow ? safeNumber(activeRow.effective_billed_unit_price) : 0;
  const poRate = activeRow ? safeNumber(activeRow.po_unit_price) : 0;
  const billedExt = billedQty * billedRate;
  const verifiedExt = safeNumber(activeRow?.approved_payable_amount);
  const qtyVariance = billedQty - grnQty;
  const rateVariance = billedRate - poRate;
  const activeVerdict = String(activeRow?.ap_verdict || '');
  const activeMeta = AP_LABELS[activeVerdict] || {
    label: activeVerdict,
    badge: 'bg-surface-muted text-ink border-border',
    hint: 'Review PO rate and GRN quantity tolerance.',
  };

  return (
    <div className="flex-1 min-h-0 flex flex-col overflow-hidden">
      {/* Compact Top AP Totals Ribbon (Oracle Match Summary Strip style) */}
      <div className="shrink-0 border-b border-border bg-surface px-3 py-1.5 flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center divide-x divide-border-light text-xs">
          <div className="pr-3">
            <span className="text-[10px] uppercase tracking-wider text-moss block">Total Billed</span>
            <span className="font-mono font-bold text-ink tabular-nums">
              {formatCurrency(totalBilled, config || undefined)}
            </span>
          </div>
          <div className="px-3">
            <span className="text-[10px] uppercase tracking-wider text-danger block">Blocked Cash Leak</span>
            <span className="font-mono font-bold text-danger tabular-nums">
              {formatCurrency(disputedCash, config || undefined)}
            </span>
          </div>
          <div className="px-3">
            <span className="text-[10px] uppercase tracking-wider text-forest block">Approved Payable</span>
            <span className="font-mono font-bold text-canopy tabular-nums">
              {formatCurrency(approvedPayable, config || undefined)}
            </span>
          </div>
          <div className="px-3 hidden sm:block">
            <span className="text-[10px] uppercase tracking-wider text-moss block">Rate / Qty Overcharge</span>
            <span className="font-mono text-ink tabular-nums">
              {formatCurrency(rateOver, config || undefined)} / {formatCurrency(qtyOver, config || undefined)}
            </span>
          </div>
        </div>

        <div className="flex items-center gap-1.5">
          <div className="inline-flex border border-border bg-ivory rounded-sm p-0.5 text-[11px]">
            <button
              type="button"
              onClick={() => {
                setFilterMode('all');
                setSelectedIdx(0);
              }}
              className={`px-2 py-0.5 font-medium rounded-xs ${filterMode === 'all' ? 'bg-forest text-white' : 'text-moss'}`}
            >
              All ({apRows.length})
            </button>
            <button
              type="button"
              onClick={() => {
                setFilterMode('disputed');
                setSelectedIdx(0);
              }}
              className={`px-2 py-0.5 font-medium rounded-xs ${filterMode === 'disputed' ? 'bg-danger text-white' : 'text-moss'}`}
            >
              Disputed
            </button>
            <button
              type="button"
              onClick={() => {
                setFilterMode('flagged');
                setSelectedIdx(0);
              }}
              className={`px-2 py-0.5 font-medium rounded-xs ${filterMode === 'flagged' ? 'bg-forest text-white' : 'text-moss'}`}
            >
              Flagged ({flaggedCount})
            </button>
          </div>

          <div className="relative">
            <Search className="h-3 w-3 text-moss absolute left-2 top-2" />
            <input
              ref={searchInputRef}
              type="search"
              value={search}
              onChange={(e) => {
                setSearch(e.target.value);
                setSelectedIdx(0);
              }}
              placeholder="Invoice, PO, SKU... (/)"
              className="h-7 w-44 rounded-sm border border-border bg-ivory pl-6 pr-2 text-[11px] text-ink focus:outline-none focus:border-forest"
            />
          </div>

          <button
            type="button"
            onClick={() => downloadCsv('tonoplast_ap_discrepancies.csv', filtered)}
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
              Detail Match
            </button>
          )}
        </div>
      </div>

      {/* Master-Detail Split View */}
      <div className="flex-1 min-h-0 flex overflow-hidden">
        {/* Dense AP Discrepancy Grid */}
        <div className="flex-1 min-w-0 flex flex-col overflow-hidden">
          <div className="flex-1 overflow-auto wb-scroll">
            <table className="w-full border-collapse text-left text-[11.5px]">
              <thead className="sticky top-0 z-10 bg-surface-muted border-b border-border text-[10.5px] uppercase tracking-wider text-moss">
                <tr>
                  <th className="px-2.5 py-1.5 border-r border-border-light font-semibold">Invoice</th>
                  <th className="px-2.5 py-1.5 border-r border-border-light font-semibold">Verdict</th>
                  <th className="px-2.5 py-1.5 border-r border-border-light font-semibold">PO Ref</th>
                  <th className="px-2.5 py-1.5 border-r border-border-light font-semibold">Part Num</th>
                  <th className="px-2.5 py-1.5 border-r border-border-light text-right font-semibold">Billed / GRN</th>
                  <th className="px-2.5 py-1.5 border-r border-border-light text-right font-semibold">Rate / PO</th>
                  <th className="px-2.5 py-1.5 border-r border-border-light text-right font-semibold">Blocked Cash</th>
                  <th className="px-2.5 py-1.5 text-right font-semibold">Payable</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border-light">
                {filtered.map((row, idx) => {
                  const verdict = String(row.ap_verdict || '');
                  const meta = AP_LABELS[verdict] || {
                    label: verdict,
                    badge: 'bg-surface-muted text-ink border-border',
                    hint: '',
                  };
                  const disputed = safeNumber(row.disputed_cash_amount);
                  const selected = idx === selectedIdx;
                  return (
                    <tr
                      key={idx}
                      onClick={() => {
                        setSelectedIdx(idx);
                        setInspectorOpen(true);
                      }}
                      className={`cursor-pointer ${
                        selected ? 'bg-sage-soft/75' : idx % 2 === 1 ? 'bg-ivory/50 hover:bg-sage-soft/30' : 'hover:bg-sage-soft/30'
                      }`}
                    >
                      <td className="px-2.5 py-1.5 border-r border-border-light font-mono font-semibold text-ink whitespace-nowrap">
                        {String(row.invoice_number || '')}
                      </td>
                      <td className="px-2.5 py-1.5 border-r border-border-light whitespace-nowrap">
                        <span className={`inline-flex rounded-xs border px-1.5 py-0.5 text-[10px] font-semibold ${meta.badge}`}>
                          {meta.label}
                        </span>
                      </td>
                      <td className="px-2.5 py-1.5 border-r border-border-light font-mono text-moss whitespace-nowrap">
                        {String(row.po_number_ref || '—')}
                      </td>
                      <td className="px-2.5 py-1.5 border-r border-border-light font-mono text-forest whitespace-nowrap">
                        {String(row.internal_part_num || '—')}
                      </td>
                      <td className="px-2.5 py-1.5 border-r border-border-light text-right font-mono tabular-nums whitespace-nowrap">
                        {safeNumber(row.harmonized_billed_qty).toLocaleString()} / {safeNumber(row.effective_grn_received_qty).toLocaleString()}
                      </td>
                      <td className="px-2.5 py-1.5 border-r border-border-light text-right font-mono tabular-nums whitespace-nowrap">
                        {safeNumber(row.effective_billed_unit_price).toFixed(2)} / {safeNumber(row.po_unit_price).toFixed(2)}
                      </td>
                      <td className={`px-2.5 py-1.5 border-r border-border-light text-right font-mono font-semibold tabular-nums whitespace-nowrap ${disputed > 0 ? 'text-danger' : 'text-moss'}`}>
                        {formatCurrency(disputed, config || undefined)}
                      </td>
                      <td className="px-2.5 py-1.5 text-right font-mono font-semibold text-forest tabular-nums whitespace-nowrap">
                        {formatCurrency(row.approved_payable_amount, config || undefined)}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>

          <div className="h-7 shrink-0 border-t border-border bg-surface-muted px-3 flex items-center justify-between text-[11px] font-mono text-moss">
            <span>{filtered.length.toLocaleString()} Invoice Line(s)</span>
            <span>Click any row to inspect 3-Way Match Variance</span>
          </div>
        </div>

        {/* Right 3-Way Detail Match Inspector (Oracle Retail Invoice Matching style) */}
        {inspectorOpen && activeRow && (
          <aside className="flex w-[300px] sm:w-[320px] shrink-0 border-l border-border bg-ivory flex-col overflow-hidden">
            <div className="h-9 px-2.5 border-b border-border bg-surface flex items-center justify-between gap-1">
              <div className="flex items-center gap-1.5 min-w-0">
                <span className="text-[10.5px] font-bold uppercase tracking-wider text-moss">3-Way</span>
                <span className="font-mono text-xs font-bold text-ink truncate">
                  {String(activeRow.invoice_number || '')}
                </span>
                <button
                  type="button"
                  onClick={() => {
                    void navigator.clipboard?.writeText(String(activeRow.invoice_number || ''));
                    setCopiedInv(true);
                    window.setTimeout(() => setCopiedInv(false), 1200);
                  }}
                  className="p-0.5 rounded-xs text-moss hover:text-forest hover:bg-surface-muted"
                  title="Copy Invoice Number"
                >
                  {copiedInv ? <Check className="h-3 w-3 text-forest" /> : <Copy className="h-3 w-3" />}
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
              <div className={`border rounded-sm p-2.5 space-y-1 ${activeMeta.badge}`}>
                <div className="text-xs font-bold">{activeMeta.label}</div>
                <div className="text-[11px] opacity-90 leading-snug">{activeMeta.hint}</div>
              </div>

              {/* Detail Match Matrix */}
              <div className="border border-border bg-surface rounded-sm overflow-hidden">
                <div className="px-2.5 py-1.5 bg-surface-muted border-b border-border-light flex items-center justify-between text-[10.5px] font-bold uppercase tracking-wider text-moss">
                  <span>Invoice vs. GRN &amp; PO</span>
                  <span className="font-mono text-ink">{String(activeRow.internal_part_num || '—')}</span>
                </div>
                <table className="w-full text-[11px] border-collapse">
                  <thead className="bg-ivory border-b border-border-light text-[10px] uppercase text-moss">
                    <tr>
                      <th className="px-2 py-1 text-left">Metric</th>
                      <th className="px-2 py-1 text-right">Invoice</th>
                      <th className="px-2 py-1 text-right">PO / GRN</th>
                      <th className="px-2 py-1 text-right">Variance</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border-light font-mono tabular-nums">
                    <tr>
                      <td className="px-2 py-1.5 font-sans text-moss">Quantity</td>
                      <td className="px-2 py-1.5 text-right text-ink">{billedQty.toLocaleString()}</td>
                      <td className="px-2 py-1.5 text-right text-ink">{grnQty.toLocaleString()}</td>
                      <td className={`px-2 py-1.5 text-right font-bold ${qtyVariance !== 0 ? 'text-danger' : 'text-forest'}`}>
                        {qtyVariance > 0 ? `+${qtyVariance.toLocaleString()}` : qtyVariance.toLocaleString()}
                      </td>
                    </tr>
                    <tr>
                      <td className="px-2 py-1.5 font-sans text-moss">Unit Rate</td>
                      <td className="px-2 py-1.5 text-right text-ink">{billedRate.toFixed(2)}</td>
                      <td className="px-2 py-1.5 text-right text-ink">{poRate.toFixed(2)}</td>
                      <td className={`px-2 py-1.5 text-right font-bold ${rateVariance > 0 ? 'text-danger' : 'text-forest'}`}>
                        {rateVariance > 0 ? `+${rateVariance.toFixed(2)}` : rateVariance.toFixed(2)}
                      </td>
                    </tr>
                    <tr>
                      <td className="px-2 py-1.5 font-sans text-moss">Extended</td>
                      <td className="px-2 py-1.5 text-right text-ink">{formatCurrency(billedExt, config || undefined)}</td>
                      <td className="px-2 py-1.5 text-right text-forest font-semibold">
                        {formatCurrency(verifiedExt, config || undefined)}
                      </td>
                      <td className="px-2 py-1.5 text-right font-bold text-danger">
                        {formatCurrency(activeRow.disputed_cash_amount, config || undefined)}
                      </td>
                    </tr>
                  </tbody>
                </table>
              </div>

              <div className="border border-border bg-surface rounded-sm p-2.5 space-y-1.5 text-[11px]">
                <div className="flex justify-between">
                  <span className="text-moss">PO Reference</span>
                  <span className="font-mono font-semibold text-ink">{String(activeRow.po_number_ref || '—')}</span>
                </div>
                <div className="flex justify-between">
                  <span className="text-moss">Blocked Release Amount</span>
                  <span className="font-mono font-bold text-danger">
                    {formatCurrency(activeRow.disputed_cash_amount, config || undefined)}
                  </span>
                </div>
                <div className="flex justify-between border-t border-border-light pt-1.5">
                  <span className="font-semibold text-ink">Verified Net Payable</span>
                  <span className="font-mono font-bold text-forest">
                    {formatCurrency(activeRow.approved_payable_amount, config || undefined)}
                  </span>
                </div>
              </div>
            </div>
          </aside>
        )}
      </div>
    </div>
  );
}
