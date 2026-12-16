import { useMemo, useState } from 'react';
import { ChevronDown, ChevronRight, Download, Search } from 'lucide-react';
import type { WorkspaceConfigDto } from '../lib/api';
import { downloadCsv, formatCurrency, safeNumber } from '../lib/format';

interface InventoryBomTabProps {
  config: WorkspaceConfigDto | null;
  bomRows: Record<string, unknown>[];
  inventoryRows: Record<string, unknown>[];
  onGoImport: () => void;
}

export function InventoryBomTab({ config, bomRows, inventoryRows, onGoImport }: InventoryBomTabProps) {
  const [subView, setSubView] = useState<'bom' | 'inventory'>('bom');
  const [lineFilter, setLineFilter] = useState('');
  const [skuFilter, setSkuFilter] = useState('');
  const [binFilter, setBinFilter] = useState('');
  const [onlyRisk, setOnlyRisk] = useState(false);
  const [collapsedLines, setCollapsedLines] = useState<Record<string, boolean>>({});

  const groupedBom = useMemo(() => {
    const lq = lineFilter.trim().toLowerCase();
    const sq = skuFilter.trim().toLowerCase();
    const filtered = bomRows
      .filter((row) => {
        const line = String(row.assembly_line_id || '').toLowerCase();
        const sku = String(row.component_part_num || '').toLowerCase();
        const hours = safeNumber(row.hours_to_starvation_harmonized);
        const deficit = safeNumber(row.true_net_deficit_qty);
        if (lq && !line.includes(lq)) return false;
        if (sq && !sku.includes(sq)) return false;
        if (onlyRisk && deficit <= 0 && hours >= 24) return false;
        return true;
      })
      .sort((a, b) => safeNumber(a.hours_to_starvation_harmonized) - safeNumber(b.hours_to_starvation_harmonized));

    const groups = new Map<
      string,
      { lineId: string; minHours: number; totalExposure: number; rows: Record<string, unknown>[] }
    >();
    for (const row of filtered) {
      const lineId = String(row.assembly_line_id || 'UNASSIGNED');
      const hours = safeNumber(row.hours_to_starvation_harmonized);
      const exp = safeNumber(row.total_stoppage_exposure || row.revenue_at_risk_net);
      const existing = groups.get(lineId);
      if (!existing) {
        groups.set(lineId, { lineId, minHours: hours, totalExposure: exp, rows: [row] });
      } else {
        existing.minHours = Math.min(existing.minHours, hours);
        existing.totalExposure += exp;
        existing.rows.push(row);
      }
    }
    return [...groups.values()].sort((a, b) => a.minHours - b.minHours);
  }, [bomRows, lineFilter, skuFilter, onlyRisk]);

  const filteredInv = useMemo(() => {
    const sq = skuFilter.trim().toLowerCase();
    const bq = binFilter.trim().toLowerCase();
    return [...inventoryRows]
      .filter((row) => {
        const sku = String(row.internal_part_num || '').toLowerCase();
        const bin = String(row.storage_bin_id || '').toLowerCase();
        const phantom = safeNumber(row.phantom_inventory_qty);
        if (sq && !sku.includes(sq)) return false;
        if (bq && !bin.includes(bq)) return false;
        if (onlyRisk && phantom <= 0) return false;
        return true;
      })
      .sort((a, b) => safeNumber(b.phantom_inventory_value) - safeNumber(a.phantom_inventory_value));
  }, [inventoryRows, skuFilter, binFilter, onlyRisk]);

  const toggleLine = (lineId: string) => {
    setCollapsedLines((prev) => ({ ...prev, [lineId]: !prev[lineId] }));
  };

  const isEmpty = subView === 'bom' ? !bomRows.length : !inventoryRows.length;

  return (
    <div className="flex-1 min-h-0 flex flex-col overflow-hidden">
      {/* Top Toolbar */}
      <div className="h-10 shrink-0 border-b border-border bg-surface-muted px-3 flex items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <div className="inline-flex border border-border bg-surface rounded-sm p-0.5 text-[11px]">
            <button
              type="button"
              onClick={() => setSubView('bom')}
              className={`px-2.5 py-0.5 font-semibold rounded-xs ${subView === 'bom' ? 'bg-forest text-white' : 'text-moss hover:text-ink'}`}
            >
              BOM Starvation Tree ({bomRows.length})
            </button>
            <button
              type="button"
              onClick={() => setSubView('inventory')}
              className={`px-2.5 py-0.5 font-semibold rounded-xs ${subView === 'inventory' ? 'bg-forest text-white' : 'text-moss hover:text-ink'}`}
            >
              Warehouse True ATP ({inventoryRows.length})
            </button>
          </div>

          <label className="inline-flex items-center gap-1.5 text-[11px] font-medium text-ink cursor-pointer select-none ml-1">
            <input
              type="checkbox"
              checked={onlyRisk}
              onChange={(e) => setOnlyRisk(e.target.checked)}
              className="accent-[#245D43]"
            />
            <span>{subView === 'bom' ? 'Critical / Deficit Only' : 'Phantom Delta Only'}</span>
          </label>
        </div>

        <div className="flex items-center gap-1.5">
          {subView === 'bom' && groupedBom.length > 0 && (
            <button
              type="button"
              onClick={() => {
                const allCollapsed = groupedBom.every((g) => collapsedLines[g.lineId]);
                const next: Record<string, boolean> = {};
                groupedBom.forEach((g) => {
                  next[g.lineId] = !allCollapsed;
                });
                setCollapsedLines(next);
              }}
              className="h-7 px-2 rounded-sm border border-border bg-surface text-[11px] font-medium text-ink hover:border-forest"
            >
              Collapse / Expand All
            </button>
          )}
          <button
            type="button"
            onClick={() =>
              downloadCsv(
                subView === 'bom' ? 'tonoplast_bom_starvation.csv' : 'tonoplast_true_atp.csv',
                subView === 'bom' ? bomRows : filteredInv,
              )
            }
            className="h-7 px-2.5 rounded-sm border border-border bg-surface hover:border-forest text-[11px] font-semibold text-ink inline-flex items-center gap-1"
          >
            <Download className="h-3 w-3" />
            CSV
          </button>
        </div>
      </div>

      {isEmpty ? (
        <div className="flex-1 flex items-center justify-center p-8 bg-ivory">
          <div className="max-w-lg w-full border border-border bg-surface p-6 space-y-3">
            <h2 className="text-sm font-bold text-ink">
              {subView === 'bom' ? 'No BOM / Production Schedule Loaded' : 'No Physical Inventory Counts Loaded'}
            </h2>
            <p className="text-xs text-moss">
              Import <code>ITEM_MASTER</code>, <code>BILL_OF_MATERIALS</code>, <code>PRODUCTION_SCHEDULES</code>, and{' '}
              <code>WAREHOUSE_INVENTORY_LEDGER</code> via the Import Mapper or load sample plant data.
            </p>
            <button
              type="button"
              onClick={onGoImport}
              className="h-8 px-3 rounded-sm bg-forest text-white text-xs font-semibold hover:bg-canopy"
            >
              Go to Import &amp; Mapper
            </button>
          </div>
        </div>
      ) : subView === 'bom' ? (
        <div className="flex-1 min-h-0 flex flex-col overflow-hidden">
          <div className="flex-1 overflow-auto wb-scroll">
            <table className="w-full border-collapse text-left text-[11.5px]">
              <thead className="sticky top-0 z-10 bg-surface-muted border-b border-border text-[10.5px] uppercase tracking-wider text-moss">
                <tr>
                  <th className="px-2.5 py-1.5 border-r border-border-light font-semibold">Assembly Line</th>
                  <th className="px-2.5 py-1.5 border-r border-border-light font-semibold">Component SKU</th>
                  <th className="px-2.5 py-1.5 border-r border-border-light text-right font-semibold">Gross Req</th>
                  <th className="px-2.5 py-1.5 border-r border-border-light text-right font-semibold">Norm Avail</th>
                  <th className="px-2.5 py-1.5 border-r border-border-light text-right font-semibold">Net Deficit</th>
                  <th className="px-2.5 py-1.5 border-r border-border-light font-semibold w-44">Coverage vs 48h</th>
                  <th className="px-2.5 py-1.5 text-right font-semibold">Stoppage Exposure</th>
                </tr>
                {/* Inline Column Filters (ERPNext style) */}
                <tr className="bg-ivory border-b border-border">
                  <th className="px-2 py-1 border-r border-border-light">
                    <div className="relative">
                      <Search className="h-2.5 w-2.5 text-moss absolute left-1.5 top-1.5" />
                      <input
                        type="search"
                        value={lineFilter}
                        onChange={(e) => setLineFilter(e.target.value)}
                        placeholder="Filter line..."
                        className="w-full h-5 pl-5 pr-1.5 rounded-xs border border-border bg-surface text-[11px] font-normal text-ink"
                      />
                    </div>
                  </th>
                  <th className="px-2 py-1 border-r border-border-light">
                    <input
                      type="search"
                      value={skuFilter}
                      onChange={(e) => setSkuFilter(e.target.value)}
                      placeholder="Filter SKU..."
                      className="w-full h-5 px-1.5 rounded-xs border border-border bg-surface text-[11px] font-normal text-ink"
                    />
                  </th>
                  <th colSpan={5} className="px-2 py-1 text-[10px] font-normal normal-case text-moss">
                    Click any Assembly Line group row to expand/collapse its BOM components
                  </th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border-light">
                {groupedBom.map((group) => {
                  const collapsed = Boolean(collapsedLines[group.lineId]);
                  const critLine = group.minHours < 24;
                  return (
                    <>
                      <tr
                        key={`grp-${group.lineId}`}
                        onClick={() => toggleLine(group.lineId)}
                        className="bg-surface-muted/75 hover:bg-sage-soft/50 cursor-pointer font-semibold"
                      >
                        <td className="px-2.5 py-1.5 border-r border-border-light font-mono text-ink whitespace-nowrap">
                          <span className="inline-flex items-center gap-1">
                            {collapsed ? <ChevronRight className="h-3.5 w-3.5 text-moss" /> : <ChevronDown className="h-3.5 w-3.5 text-moss" />}
                            {group.lineId}
                          </span>
                        </td>
                        <td className="px-2.5 py-1.5 border-r border-border-light text-[11px] text-moss">
                          {group.rows.length} component(s)
                        </td>
                        <td colSpan={3} className="px-2.5 py-1.5 border-r border-border-light" />
                        <td className={`px-2.5 py-1.5 border-r border-border-light font-mono tabular-nums ${critLine ? 'text-danger' : 'text-forest'}`}>
                          Min {group.minHours.toFixed(1)}h
                        </td>
                        <td className="px-2.5 py-1.5 text-right font-mono tabular-nums text-ink">
                          {formatCurrency(group.totalExposure, config || undefined)}
                        </td>
                      </tr>
                      {!collapsed &&
                        group.rows.map((row, rIdx) => {
                          const hours = Math.min(72, Math.max(0, safeNumber(row.hours_to_starvation_harmonized)));
                          const pct = Math.min(100, (hours / 48) * 100);
                          const critical = hours < 24;
                          const deficit = safeNumber(row.true_net_deficit_qty);
                          return (
                            <tr key={`${group.lineId}-${rIdx}`} className="hover:bg-ivory">
                              <td className="px-2.5 py-1.5 border-r border-border-light pl-7 font-mono text-[11px] text-moss">
                                &lfloor; {group.lineId}
                              </td>
                              <td className="px-2.5 py-1.5 border-r border-border-light font-mono text-forest">
                                {String(row.component_part_num || '—')}
                              </td>
                              <td className="px-2.5 py-1.5 border-r border-border-light text-right font-mono tabular-nums">
                                {safeNumber(row.gross_required_qty).toLocaleString()}
                              </td>
                              <td className="px-2.5 py-1.5 border-r border-border-light text-right font-mono tabular-nums">
                                {safeNumber(row.harmonized_total_available_qty).toLocaleString()}
                              </td>
                              <td className={`px-2.5 py-1.5 border-r border-border-light text-right font-mono font-semibold tabular-nums ${deficit > 0 ? 'text-danger' : 'text-forest'}`}>
                                {deficit.toLocaleString()}
                              </td>
                              <td className="px-2.5 py-1.5 border-r border-border-light">
                                <div className="flex items-center gap-2">
                                  <div className="flex-1 h-2 bg-surface-muted rounded-xs overflow-hidden">
                                    <div
                                      className={`h-full ${critical ? 'bg-danger' : 'bg-forest'}`}
                                      style={{ width: `${Math.max(4, pct)}%` }}
                                    />
                                  </div>
                                  <span className={`w-11 text-right font-mono tabular-nums ${critical ? 'text-danger font-bold' : 'text-ink'}`}>
                                    {hours.toFixed(1)}h
                                  </span>
                                </div>
                              </td>
                              <td className="px-2.5 py-1.5 text-right font-mono font-semibold tabular-nums">
                                {formatCurrency(row.total_stoppage_exposure || row.revenue_at_risk_net, config || undefined)}
                              </td>
                            </tr>
                          );
                        })}
                    </>
                  );
                })}
              </tbody>
            </table>
          </div>
          <div className="h-7 shrink-0 border-t border-border bg-surface-muted px-3 flex items-center justify-between text-[11px] font-mono text-moss">
            <span>{groupedBom.length} Assembly Line(s)</span>
            <span>Green &ge; 24h buffered &bull; Red &lt; 24h critical shortage</span>
          </div>
        </div>
      ) : (
        <div className="flex-1 min-h-0 flex flex-col overflow-hidden">
          <div className="flex-1 overflow-auto wb-scroll">
            <table className="w-full border-collapse text-left text-[11.5px]">
              <thead className="sticky top-0 z-10 bg-surface-muted border-b border-border text-[10.5px] uppercase tracking-wider text-moss">
                <tr>
                  <th className="px-2.5 py-1.5 border-r border-border-light font-semibold">Part Num</th>
                  <th className="px-2.5 py-1.5 border-r border-border-light font-semibold">Storage Bin</th>
                  <th className="px-2.5 py-1.5 border-r border-border-light text-right font-semibold">ERP Book Qty</th>
                  <th className="px-2.5 py-1.5 border-r border-border-light text-right font-semibold">WMS Physical</th>
                  <th className="px-2.5 py-1.5 border-r border-border-light text-right font-semibold">Phantom Delta</th>
                  <th className="px-2.5 py-1.5 border-r border-border-light text-right font-semibold">True Pickable ATP</th>
                  <th className="px-2.5 py-1.5 text-right font-semibold">Phantom Value</th>
                </tr>
                <tr className="bg-ivory border-b border-border">
                  <th className="px-2 py-1 border-r border-border-light">
                    <input
                      type="search"
                      value={skuFilter}
                      onChange={(e) => setSkuFilter(e.target.value)}
                      placeholder="Filter SKU..."
                      className="w-full h-5 px-1.5 rounded-xs border border-border bg-surface text-[11px] font-normal text-ink"
                    />
                  </th>
                  <th className="px-2 py-1 border-r border-border-light">
                    <input
                      type="search"
                      value={binFilter}
                      onChange={(e) => setBinFilter(e.target.value)}
                      placeholder="Filter bin..."
                      className="w-full h-5 px-1.5 rounded-xs border border-border bg-surface text-[11px] font-normal text-ink"
                    />
                  </th>
                  <th colSpan={5} />
                </tr>
              </thead>
              <tbody className="divide-y divide-border-light">
                {filteredInv.slice(0, 200).map((row, idx) => {
                  const phantom = safeNumber(row.phantom_inventory_qty);
                  return (
                    <tr key={idx} className={idx % 2 === 1 ? 'bg-ivory/50 hover:bg-sage-soft/30' : 'hover:bg-sage-soft/30'}>
                      <td className="px-2.5 py-1.5 border-r border-border-light font-mono font-semibold text-ink">
                        {String(row.internal_part_num || '—')}
                      </td>
                      <td className="px-2.5 py-1.5 border-r border-border-light font-mono text-moss">
                        {String(row.storage_bin_id || '—')}
                      </td>
                      <td className="px-2.5 py-1.5 border-r border-border-light text-right font-mono tabular-nums">
                        {safeNumber(row.erp_system_on_hand_qty).toLocaleString()}
                      </td>
                      <td className="px-2.5 py-1.5 border-r border-border-light text-right font-mono tabular-nums">
                        {safeNumber(row.wms_physical_counted_qty).toLocaleString()}
                      </td>
                      <td className={`px-2.5 py-1.5 border-r border-border-light text-right font-mono font-semibold tabular-nums ${phantom > 0 ? 'text-danger' : 'text-moss'}`}>
                        {phantom.toLocaleString()}
                      </td>
                      <td className="px-2.5 py-1.5 border-r border-border-light text-right font-mono font-semibold text-forest tabular-nums">
                        {safeNumber(row.true_pickable_atp_qty).toLocaleString()}
                      </td>
                      <td className="px-2.5 py-1.5 text-right font-mono tabular-nums">
                        {formatCurrency(row.phantom_inventory_value, config || undefined)}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          <div className="h-7 shrink-0 border-t border-border bg-surface-muted px-3 flex items-center justify-between text-[11px] font-mono text-moss">
            <span>{filteredInv.length.toLocaleString()} Storage Bin Record(s)</span>
            <span>Sorted by Phantom Inventory Value (descending)</span>
          </div>
        </div>
      )}
    </div>
  );
}
