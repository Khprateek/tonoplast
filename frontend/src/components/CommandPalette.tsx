import { useEffect, useMemo, useState } from 'react';
import { Command, Download, PanelLeft, Play, RotateCcw, Search, Table2, Upload } from 'lucide-react';
import type { TableSchemaMeta } from '../lib/api';
import { getTableLabel } from '../lib/tableMeta';
import type { WorkbenchViewId } from './TopCommandBar';

interface CommandPaletteProps {
  open: boolean;
  schemaName: string;
  tables: TableSchemaMeta[];
  onClose: () => void;
  onSelectView: (view: WorkbenchViewId) => void;
  onInspectSql: (sql: string) => void;
  onImportTable: (tableName: string) => void;
  onLoadDemo: () => Promise<void>;
  onResetApprovals: () => Promise<void>;
  onToggleExplorer: () => void;
}

export function CommandPalette({
  open,
  schemaName,
  tables,
  onClose,
  onSelectView,
  onInspectSql,
  onImportTable,
  onLoadDemo,
  onResetApprovals,
  onToggleExplorer,
}: CommandPaletteProps) {
  const [query, setQuery] = useState('');
  const [activeIdx, setActiveIdx] = useState(0);

  useEffect(() => {
    if (open) {
      setQuery('');
      setActiveIdx(0);
    }
  }, [open]);

  const items = useMemo(() => {
    const base: Array<{
      id: string;
      group: string;
      label: string;
      hint: string;
      kind: 'view' | 'sql' | 'import' | 'action';
      run: () => void;
    }> = [
      {
        id: 'v-triage',
        group: 'Workbenches',
        label: 'Dispatch Exception Queue',
        hint: 'Resolve ASN mismatches, UOM packs & short shipments',
        kind: 'view',
        run: () => onSelectView('triage'),
      },
      {
        id: 'v-ap',
        group: 'Workbenches',
        label: '3-Way AP Audit (PO <-> GRN <-> Invoice)',
        hint: 'Review duplicate invoices, rate overcharges & blocked cash',
        kind: 'view',
        run: () => onSelectView('ap'),
      },
      {
        id: 'v-inv',
        group: 'Workbenches',
        label: 'Inventory True ATP & BOM Starvation Tree',
        hint: 'Assembly-line coverage hours & phantom bin stock',
        kind: 'view',
        run: () => onSelectView('inventory'),
      },
      {
        id: 'v-sim',
        group: 'Workbenches',
        label: 'What-If Disruption Simulator',
        hint: 'Test transit delays, QA holds & surge multipliers',
        kind: 'view',
        run: () => onSelectView('simulate'),
      },
      {
        id: 'v-import',
        group: 'Workbenches',
        label: 'CSV / XLSX / PDF Import & Column Mapper',
        hint: 'Ingest ERP files & map headers to canonical DuckDB schema',
        kind: 'view',
        run: () => onSelectView('import'),
      },
      {
        id: 'v-audit',
        group: 'Workbenches',
        label: 'DuckDB SQL Console & SHA-256 Audit Ledger',
        hint: 'Run SELECT queries & verify local override hashes',
        kind: 'view',
        run: () => onSelectView('audit'),
      },
      {
        id: 'act-demo',
        group: 'Actions',
        label: 'Load Sample Plant & AP Dataset',
        hint: 'Populate deterministic demo records into DuckDB',
        kind: 'action',
        run: () => {
          void onLoadDemo();
        },
      },
      {
        id: 'act-export',
        group: 'Actions',
        label: 'Export 6-Sheet Excel Reconciliation Pack (.xlsx)',
        hint: 'Download reconciled Dispatch, BOM, AP Audit & Audit sheets',
        kind: 'action',
        run: () => {
          window.location.assign('/api/v1/export/reconciliation');
        },
      },
      {
        id: 'act-explorer',
        group: 'Actions',
        label: 'Toggle DuckDB Schema Explorer (Ctrl+B)',
        hint: 'Show or hide the left database explorer sidebar',
        kind: 'action',
        run: onToggleExplorer,
      },
      {
        id: 'act-reset-overrides',
        group: 'Actions',
        label: 'Reset Manual Planner Approvals',
        hint: 'Clear manual overrides and log rollback event',
        kind: 'action',
        run: () => {
          void onResetApprovals();
        },
      },
      ...tables.flatMap((t) => [
        {
          id: `sql-${t.table_name}`,
          group: 'Query DuckDB Table',
          label: `Query ${getTableLabel(t.table_name)} (${t.table_name})`,
          hint: `SELECT * FROM ${schemaName}.${t.table_name} LIMIT 100`,
          kind: 'sql' as const,
          run: () => onInspectSql(`SELECT * FROM ${schemaName}.${t.table_name} LIMIT 100`),
        },
        {
          id: `imp-${t.table_name}`,
          group: 'Import Into Table',
          label: `Import CSV/XLSX -> ${getTableLabel(t.table_name)}`,
          hint: `${t.table_name} • Required: ${t.required_columns.slice(0, 4).join(', ')}`,
          kind: 'import' as const,
          run: () => onImportTable(t.table_name),
        },
      ]),
    ];

    const q = query.trim().toLowerCase();
    if (!q) return base.slice(0, 14);
    return base
      .filter(
        (it) =>
          it.label.toLowerCase().includes(q) ||
          it.group.toLowerCase().includes(q) ||
          it.hint.toLowerCase().includes(q),
      )
      .slice(0, 18);
  }, [query, tables, schemaName, onSelectView, onInspectSql, onImportTable, onLoadDemo, onResetApprovals, onToggleExplorer]);

  useEffect(() => {
    setActiveIdx(0);
  }, [query]);

  if (!open) return null;

  const clampedIdx = Math.min(activeIdx, Math.max(0, items.length - 1));

  return (
    <div
      className="fixed inset-0 z-50 bg-black/35 flex items-start justify-center pt-16 px-4"
      onClick={onClose}
    >
      <div
        className="w-full max-w-xl bg-surface border border-border shadow-xl rounded-sm overflow-hidden"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="h-10 px-3 border-b border-border flex items-center gap-2 bg-ivory">
          <Search className="h-4 w-4 text-moss" />
          <input
            autoFocus
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Escape') {
                onClose();
              } else if (e.key === 'ArrowDown') {
                e.preventDefault();
                setActiveIdx((prev) => (items.length ? (prev + 1) % items.length : 0));
              } else if (e.key === 'ArrowUp') {
                e.preventDefault();
                setActiveIdx((prev) => (items.length ? (prev - 1 + items.length) % items.length : 0));
              } else if (e.key === 'Enter' && items.length > 0) {
                e.preventDefault();
                items[clampedIdx].run();
                onClose();
              }
            }}
            placeholder="Jump to view, import ERP table, run SQL, or trigger action..."
            className="flex-1 bg-transparent text-xs text-ink placeholder:text-moss focus:outline-none"
          />
          <kbd className="rounded-xs border border-border bg-surface px-1.5 py-0.5 font-mono text-[10px] text-moss">
            ESC
          </kbd>
        </div>

        <div className="max-h-80 overflow-y-auto wb-scroll divide-y divide-border-light">
          {items.length === 0 ? (
            <div className="p-4 text-xs text-moss">No matching command or table.</div>
          ) : (
            items.map((item, idx) => {
              const isHighlighted = idx === clampedIdx;
              return (
                <button
                  key={item.id}
                  type="button"
                  onMouseEnter={() => setActiveIdx(idx)}
                  onClick={() => {
                    item.run();
                    onClose();
                  }}
                  className={`w-full px-3 py-2 text-left flex items-center justify-between gap-3 ${
                    isHighlighted ? 'bg-sage-soft/75' : 'hover:bg-sage-soft/40'
                  }`}
                >
                  <div className="flex items-center gap-2 min-w-0">
                    {item.kind === 'sql' ? (
                      <Play className="h-3.5 w-3.5 text-forest shrink-0" />
                    ) : item.kind === 'import' ? (
                      <Upload className="h-3.5 w-3.5 text-moss shrink-0" />
                    ) : item.kind === 'view' ? (
                      <Table2 className="h-3.5 w-3.5 text-canopy shrink-0" />
                    ) : item.id === 'act-export' ? (
                      <Download className="h-3.5 w-3.5 text-forest shrink-0" />
                    ) : item.id === 'act-explorer' ? (
                      <PanelLeft className="h-3.5 w-3.5 text-moss shrink-0" />
                    ) : item.id === 'act-reset-overrides' ? (
                      <RotateCcw className="h-3.5 w-3.5 text-moss shrink-0" />
                    ) : (
                      <Command className="h-3.5 w-3.5 text-forest shrink-0" />
                    )}
                    <div className="min-w-0">
                      <div className="text-xs font-medium text-ink truncate">{item.label}</div>
                      <div className="text-[11px] text-moss truncate">{item.hint}</div>
                    </div>
                  </div>
                  <span className="shrink-0 text-[10px] font-mono uppercase tracking-wider text-moss">
                    {item.group}
                  </span>
                </button>
              );
            })
          )}
        </div>

        <div className="h-7 px-3 border-t border-border-light bg-ivory flex items-center justify-between text-[10px] font-mono text-moss">
          <span>&uarr;&darr; Navigate &bull; Enter Run &bull; Esc Close</span>
          <span>{items.length} command(s)</span>
        </div>
      </div>
    </div>
  );
}
