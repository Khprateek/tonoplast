import { useMemo, useState } from 'react';
import { ChevronDown, ChevronRight, Database, Eye, Play, Table2, Upload } from 'lucide-react';
import type { SummaryDto, TableSchemaMeta } from '../lib/api';
import { CANONICAL_TABLE_META, getTableLabel, TRIAGE_VERDICT_LABELS } from '../lib/tableMeta';
import type { WorkbenchViewId } from './TopCommandBar';

interface ExplorerPaneProps {
  schemaName: string;
  tables: TableSchemaMeta[];
  summary: SummaryDto | null;
  triageRows: Record<string, unknown>[];
  apRows: Record<string, unknown>[];
  bomRows: Record<string, unknown>[];
  inventoryRows: Record<string, unknown>[];
  activeView: WorkbenchViewId;
  onSelectView: (view: WorkbenchViewId) => void;
  onInspectSql: (sql: string) => void;
  onImportTable: (tableName: string) => void;
  onFilterVerdict?: (verdict: string) => void;
}

export function ExplorerPane({
  schemaName,
  tables,
  summary,
  triageRows,
  apRows,
  bomRows,
  inventoryRows,
  activeView,
  onSelectView,
  onInspectSql,
  onImportTable,
  onFilterVerdict,
}: ExplorerPaneProps) {
  const [viewsOpen, setViewsOpen] = useState(true);
  const [tablesOpen, setTablesOpen] = useState(true);
  const [diagOpen, setDiagOpen] = useState(true);
  const [tableFilter, setTableFilter] = useState('');

  const counts = summary?.telemetry?.table_row_counts || {};

  const analyticalViews: Array<{
    name: string;
    label: string;
    viewId: WorkbenchViewId;
    count: number;
  }> = [
    { name: 'vw_triage_dispatch_queue', label: 'Dispatch Queue', viewId: 'triage', count: triageRows.length },
    { name: 'vw_ap_three_way_reconciliation', label: '3-Way AP Audit', viewId: 'ap', count: apRows.length },
    { name: 'vw_bom_line_starvation_risk', label: 'BOM Starvation Risk', viewId: 'inventory', count: bomRows.length },
    { name: 'vw_inventory_true_atp', label: 'Warehouse True ATP', viewId: 'inventory', count: inventoryRows.length },
    { name: 'vw_exposure_summary', label: 'Exposure & What-If', viewId: 'simulate', count: 1 },
  ];

  const { coreTables, supportingTables } = useMemo(() => {
    const q = tableFilter.trim().toLowerCase();
    const matched = q
      ? tables.filter(
          (t) =>
            t.table_name.toLowerCase().includes(q) ||
            getTableLabel(t.table_name).toLowerCase().includes(q),
        )
      : tables;

    const core = matched
      .filter((t) => CANONICAL_TABLE_META[t.table_name]?.tier === 'core')
      .sort(
        (a, b) =>
          (CANONICAL_TABLE_META[a.table_name]?.step ?? 99) -
          (CANONICAL_TABLE_META[b.table_name]?.step ?? 99),
      );
    const supporting = matched.filter((t) => CANONICAL_TABLE_META[t.table_name]?.tier !== 'core');
    return { coreTables: core, supportingTables: supporting };
  }, [tables, tableFilter]);

  const verdictBreakdown = useMemo(() => {
    const map = new Map<string, number>();
    for (const row of triageRows) {
      const v = String(row.operational_verdict || 'UNKNOWN');
      map.set(v, (map.get(v) || 0) + 1);
    }
    return [...map.entries()].sort((a, b) => b[1] - a[1]).slice(0, 6);
  }, [triageRows]);

  const maxVerdict = Math.max(1, ...verdictBreakdown.map(([, n]) => n));

  return (
    <aside className="hidden md:flex w-60 shrink-0 bg-surface border-r border-border flex-col min-h-0 select-none">
      <div className="h-8 px-2.5 border-b border-border-light bg-surface-muted flex items-center justify-between gap-2 text-xs font-bold uppercase tracking-wide text-moss whitespace-nowrap">
        <span className="inline-flex items-center gap-1.5 text-ink">
          <Database className="h-3.5 w-3.5 text-forest shrink-0" />
          DuckDB Explorer
        </span>
        <span className="font-mono text-[11px] text-moss">{schemaName}</span>
      </div>

      <div className="flex-1 overflow-y-auto wb-scroll divide-y divide-border-light text-xs">
        {/* Analytical Views */}
        <div>
          <button
            type="button"
            onClick={() => setViewsOpen((v) => !v)}
            className="w-full px-2.5 py-1.5 bg-ivory hover:bg-surface-muted flex items-center justify-between text-[11px] font-bold uppercase tracking-wider text-moss"
          >
            <span className="inline-flex items-center gap-1">
              {viewsOpen ? <ChevronDown className="h-3 w-3" /> : <ChevronRight className="h-3 w-3" />}
              Analytical Views
            </span>
            <span className="font-mono text-[10px]">{analyticalViews.length}</span>
          </button>
          {viewsOpen && (
            <div className="py-1">
              {analyticalViews.map((v) => {
                const isActive = activeView === v.viewId && v.name !== 'vw_inventory_true_atp';
                return (
                  <div
                    key={v.name}
                    className={`group px-2.5 py-1 flex items-center justify-between gap-1 cursor-pointer ${
                      isActive ? 'bg-sage-soft text-canopy font-semibold' : 'hover:bg-ivory text-ink'
                    }`}
                    onClick={() => onSelectView(v.viewId)}
                  >
                    <div className="flex items-center gap-1.5 min-w-0">
                      <Eye className="h-3 w-3 shrink-0 text-forest" />
                      <span className="truncate text-[11px]" title={v.name}>
                        {v.label}
                      </span>
                    </div>
                    <div className="flex items-center gap-1">
                      <span className="font-mono text-[10px] text-moss tabular-nums">{v.count}</span>
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation();
                          onInspectSql(`SELECT * FROM ${schemaName}.${v.name} LIMIT 100`);
                        }}
                        title={`Query ${v.name} in SQL Console`}
                        className="opacity-0 group-hover:opacity-100 p-0.5 rounded-xs hover:bg-border-light text-forest"
                      >
                        <Play className="h-2.5 w-2.5" />
                      </button>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>

        {/* 13 Core Input Tables */}
        <div>
          <button
            type="button"
            onClick={() => setTablesOpen((v) => !v)}
            className="w-full px-2.5 py-1.5 bg-ivory hover:bg-surface-muted flex items-center justify-between text-[11px] font-bold uppercase tracking-wider text-moss"
          >
            <span className="inline-flex items-center gap-1">
              {tablesOpen ? <ChevronDown className="h-3 w-3" /> : <ChevronRight className="h-3 w-3" />}
              Core Tables
            </span>
            <span className="font-mono text-[10px]">{tables.length}</span>
          </button>
          {tablesOpen && (
            <div className="p-1.5 space-y-1">
              <input
                type="search"
                value={tableFilter}
                onChange={(e) => setTableFilter(e.target.value)}
                placeholder="Filter tables..."
                className="w-full h-6 px-2 rounded-sm border border-border bg-ivory text-[11px] text-ink placeholder:text-moss focus:outline-none focus:border-forest"
              />
              <div className="space-y-2 pt-0.5">
                {[
                  { groupTitle: 'Core Pipeline', list: coreTables },
                  { groupTitle: 'Reference & BOM', list: supportingTables },
                ]
                  .filter((grp) => grp.list.length > 0)
                  .map((grp) => (
                    <div key={grp.groupTitle} className="space-y-0.5">
                      <div className="px-1.5 text-[9.5px] font-bold uppercase tracking-wider text-moss/80">
                        {grp.groupTitle}
                      </div>
                      {grp.list.map((tbl) => {
                        const rowCnt = counts[tbl.table_name] ?? 0;
                        const label = getTableLabel(tbl.table_name);
                        return (
                          <div
                            key={tbl.table_name}
                            className="group px-1.5 py-1 rounded-xs hover:bg-ivory flex items-center justify-between gap-1"
                          >
                            <button
                              type="button"
                              onClick={() => onInspectSql(`SELECT * FROM ${schemaName}.${tbl.table_name} LIMIT 100`)}
                              className="flex items-center gap-1.5 min-w-0 text-left flex-1"
                              title={`${tbl.table_name} (${rowCnt.toLocaleString()} rows) — Click to query in SQL Console`}
                            >
                              <span
                                className={`h-1.5 w-1.5 rounded-full shrink-0 ${
                                  rowCnt > 0 ? 'bg-forest' : 'bg-border'
                                }`}
                              />
                              <Table2 className="h-3 w-3 shrink-0 text-moss" />
                              <span className="text-[11px] font-medium text-ink truncate">{label}</span>
                            </button>
                            <div className="flex items-center gap-1 shrink-0">
                              <span
                                className={`font-mono text-[10px] tabular-nums ${
                                  rowCnt > 0 ? 'text-ink font-semibold' : 'text-moss'
                                }`}
                              >
                                {rowCnt.toLocaleString()}
                              </span>
                              <button
                                type="button"
                                onClick={() => onImportTable(tbl.table_name)}
                                title={`Import CSV/XLSX into ${tbl.table_name}`}
                                className="opacity-65 group-hover:opacity-100 p-0.5 rounded-xs hover:bg-sage-soft text-forest"
                              >
                                <Upload className="h-2.5 w-2.5" />
                              </button>
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  ))}
              </div>
            </div>
          )}
        </div>

        {/* Live Verdict Diagnostics (DuckDB UI style mini-bars -> Click to filter Queue) */}
        <div>
          <button
            type="button"
            onClick={() => setDiagOpen((v) => !v)}
            className="w-full px-2.5 py-1.5 bg-ivory hover:bg-surface-muted flex items-center justify-between gap-2 text-[10.5px] font-bold uppercase tracking-wider text-moss"
          >
            <span className="inline-flex items-center gap-1 truncate">
              {diagOpen ? <ChevronDown className="h-3 w-3 shrink-0" /> : <ChevronRight className="h-3 w-3 shrink-0" />}
              <span className="truncate">Queue Breakdown</span>
            </span>
            <span className="font-mono text-[10px] shrink-0">{triageRows.length}</span>
          </button>
          {diagOpen && (
            <div className="p-2 space-y-1.5">
              {verdictBreakdown.length === 0 ? (
                <p className="px-0.5 text-[11px] text-moss">No dispatch rows loaded.</p>
              ) : (
                verdictBreakdown.map(([verdict, cnt]) => {
                  const pct = Math.max(4, (cnt / maxVerdict) * 100);
                  const meta = TRIAGE_VERDICT_LABELS[verdict];
                  const isRisk =
                    meta?.isRisk ??
                    (verdict.includes('SHORT') || verdict.includes('UNMATCHED') || verdict.includes('INVALID'));
                  return (
                    <button
                      key={verdict}
                      type="button"
                      onClick={() => {
                        onFilterVerdict?.(verdict);
                        onSelectView('triage');
                      }}
                      title={`${verdict} — Click to filter Dispatch Queue`}
                      className="w-full text-left px-1 py-0.5 rounded-xs hover:bg-ivory space-y-0.5"
                    >
                      <div className="flex items-center justify-between text-[10.5px]">
                        <span className="font-medium text-ink truncate pr-1">{meta?.label || verdict}</span>
                        <span className="font-mono font-semibold text-moss tabular-nums">{cnt}</span>
                      </div>
                      <div className="h-1.5 w-full bg-surface-muted rounded-xs overflow-hidden">
                        <div
                          className={`h-full ${isRisk ? 'bg-danger/75' : 'bg-forest/80'}`}
                          style={{ width: `${pct}%` }}
                        />
                      </div>
                    </button>
                  );
                })
              )}
            </div>
          )}
        </div>
      </div>
    </aside>
  );
}
