import { useEffect, useState } from 'react';
import { Download, Play, ShieldAlert, ShieldCheck } from 'lucide-react';
import { api, type SummaryDto, type TableSchemaMeta } from '../lib/api';
import { downloadCsv } from '../lib/format';

interface AuditSqlTabProps {
  summary: SummaryDto | null;
  externalSql?: string;
}

export function AuditSqlTab({ summary, externalSql }: AuditSqlTabProps) {
  const [subTab, setSubTab] = useState<'sql' | 'ledger' | 'schema'>('sql');
  const [chainValid, setChainValid] = useState(true);
  const [auditEntries, setAuditEntries] = useState<Record<string, unknown>[]>([]);
  const [schemas, setSchemas] = useState<{ schema: string; tables: TableSchemaMeta[]; views: string[] } | null>(null);
  const [sqlText, setSqlText] = useState('');
  const [sqlResult, setSqlResult] = useState<{ columns: string[]; rows: Record<string, unknown>[]; count: number } | null>(null);
  const [sqlError, setSqlError] = useState<string | null>(null);
  const [running, setRunning] = useState(false);

  const schemaName = schemas?.schema || 'tonoplast';
  const presets: Record<string, string> = {
    'Dispatch Queue': `SELECT asn_line_id, po_number_ref, raw_supplier_sku, resolved_part_num, operational_verdict, revenue_at_risk_net FROM ${schemaName}.vw_triage_dispatch_queue LIMIT 50`,
    '3-Way AP Audit': `SELECT invoice_number, po_number_ref, internal_part_num, harmonized_billed_qty, effective_grn_received_qty, po_unit_price, effective_billed_unit_price, disputed_cash_amount, ap_verdict FROM ${schemaName}.vw_ap_three_way_reconciliation ORDER BY disputed_cash_amount DESC LIMIT 50`,
    'Warehouse True ATP': `SELECT storage_bin_id, internal_part_num, erp_system_on_hand_qty, wms_physical_counted_qty, phantom_inventory_qty, true_pickable_atp_qty FROM ${schemaName}.vw_inventory_true_atp ORDER BY phantom_inventory_qty DESC LIMIT 50`,
    'BOM Shortages': `SELECT assembly_line_id, component_part_num, gross_required_qty, harmonized_total_available_qty, true_net_deficit_qty, hours_to_starvation_harmonized FROM ${schemaName}.vw_bom_line_starvation_risk ORDER BY true_net_deficit_qty DESC LIMIT 50`,
  };

  useEffect(() => {
    api
      .getAudit()
      .then((res) => {
        setChainValid(res.chain_valid);
        setAuditEntries(res.entries);
      })
      .catch(() => {});
    api
      .getSchemas()
      .then((res) => {
        setSchemas(res);
        setSqlText(
          (prev) =>
            prev ||
            `SELECT asn_line_id, po_number_ref, raw_supplier_sku, resolved_part_num, operational_verdict, revenue_at_risk_net FROM ${res.schema}.vw_triage_dispatch_queue LIMIT 50`,
        );
      })
      .catch(() => {});
  }, [summary?.telemetry]);

  const executeQuery = async (queryOverride?: string) => {
    const q = queryOverride ?? sqlText;
    if (!q.trim()) return;
    setRunning(true);
    setSqlError(null);
    try {
      const res = await api.runSql(q);
      setSqlResult(res);
    } catch (err) {
      setSqlResult(null);
      setSqlError(err instanceof Error ? err.message : 'Query failed');
    } finally {
      setRunning(false);
    }
  };

  useEffect(() => {
    if (externalSql) {
      setSubTab('sql');
      setSqlText(externalSql);
      void executeQuery(externalSql);
    }
  }, [externalSql]);

  return (
    <div className="flex-1 min-h-0 flex flex-col overflow-hidden">
      {/* Toolbar */}
      <div className="h-10 shrink-0 border-b border-border bg-surface-muted px-3 flex items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <div className="inline-flex border border-border bg-surface rounded-sm p-0.5 text-[11px]">
            <button
              type="button"
              onClick={() => setSubTab('sql')}
              className={`px-2.5 py-0.5 font-semibold rounded-xs ${subTab === 'sql' ? 'bg-forest text-white' : 'text-moss hover:text-ink'}`}
            >
              DuckDB SQL Console
            </button>
            <button
              type="button"
              onClick={() => setSubTab('ledger')}
              className={`px-2.5 py-0.5 font-semibold rounded-xs ${subTab === 'ledger' ? 'bg-forest text-white' : 'text-moss hover:text-ink'}`}
            >
              SHA-256 Ledger ({auditEntries.length})
            </button>
            <button
              type="button"
              onClick={() => setSubTab('schema')}
              className={`px-2.5 py-0.5 font-semibold rounded-xs ${subTab === 'schema' ? 'bg-forest text-white' : 'text-moss hover:text-ink'}`}
            >
              Schema ({schemas?.tables.length ?? 13})
            </button>
          </div>
        </div>

        {subTab === 'sql' && (
          <div className="flex items-center gap-1.5">
            <select
              onChange={(e) => {
                const chosen = presets[e.target.value];
                if (chosen) {
                  setSqlText(chosen);
                  void executeQuery(chosen);
                }
              }}
              className="h-7 rounded-sm border border-border bg-surface px-2 text-[11px] text-ink"
            >
              {Object.keys(presets).map((label) => (
                <option key={label} value={label}>
                  Preset: {label}
                </option>
              ))}
            </select>
            <button
              type="button"
              disabled={running}
              onClick={() => void executeQuery()}
              className="h-7 px-3 rounded-sm bg-forest hover:bg-canopy text-white text-[11px] font-semibold inline-flex items-center gap-1 disabled:opacity-50"
              title="Run Query (Ctrl+Enter)"
            >
              <Play className="h-3 w-3" />
              {running ? 'Running...' : 'Run'}
            </button>
            {sqlResult && sqlResult.rows.length > 0 && (
              <button
                type="button"
                onClick={() => downloadCsv('tonoplast_sql_result.csv', sqlResult.rows)}
                className="h-7 px-2.5 rounded-sm border border-border bg-surface hover:border-forest text-[11px] font-semibold text-ink inline-flex items-center gap-1"
              >
                <Download className="h-3 w-3" />
                CSV
              </button>
            )}
          </div>
        )}
      </div>

      {subTab === 'sql' && (
        <div className="flex-1 min-h-0 flex flex-col overflow-hidden">
          {/* Top SQL Editor Pane (DuckDB UI notebook style) */}
          <div className="shrink-0 border-b border-border bg-ivory p-2.5 space-y-1.5">
            <textarea
              value={sqlText}
              onChange={(e) => setSqlText(e.target.value)}
              onKeyDown={(e) => {
                if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') {
                  e.preventDefault();
                  void executeQuery();
                }
              }}
              rows={4}
              spellCheck={false}
              className="w-full rounded-sm border border-border bg-surface p-2 font-mono text-xs text-ink focus:outline-none focus:border-forest"
            />
            <div className="flex items-center justify-between text-[10.5px] font-mono text-moss">
              <span>Read-only SQL: SELECT, WITH, DESCRIBE, SHOW, or EXPLAIN</span>
              <span>Ctrl+Enter to execute</span>
            </div>
          </div>

          {sqlError && (
            <div className="shrink-0 border-b border-danger/30 bg-danger-soft px-3 py-2 text-xs font-mono text-danger">
              {sqlError}
            </div>
          )}

          {/* Bottom Sticky-Header Result Grid */}
          <div className="flex-1 min-h-0 flex flex-col overflow-hidden bg-surface">
            {!sqlResult ? (
              <div className="flex-1 flex items-center justify-center text-xs text-moss">
                Run a DuckDB query or click any table in the left Explorer to inspect raw records.
              </div>
            ) : (
              <>
                <div className="flex-1 overflow-auto wb-scroll">
                  <table className="w-full border-collapse text-left text-[11.5px]">
                    <thead className="sticky top-0 z-10 bg-surface-muted border-b border-border text-[10.5px] uppercase tracking-wider text-moss">
                      <tr>
                        {sqlResult.columns.map((col) => (
                          <th key={col} className="px-2.5 py-1.5 border-r border-border-light font-semibold whitespace-nowrap">
                            {col}
                          </th>
                        ))}
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-border-light font-mono">
                      {sqlResult.rows.map((row, idx) => (
                        <tr key={idx} className={idx % 2 === 1 ? 'bg-ivory/50 hover:bg-sage-soft/30' : 'hover:bg-sage-soft/30'}>
                          {sqlResult.columns.map((col) => (
                            <td key={col} className="px-2.5 py-1.5 border-r border-border-light text-ink whitespace-nowrap">
                              {row[col] === null || row[col] === undefined ? '' : String(row[col])}
                            </td>
                          ))}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                <div className="h-7 shrink-0 border-t border-border bg-surface-muted px-3 flex items-center justify-between text-[11px] font-mono text-moss">
                  <span>{sqlResult.count.toLocaleString()} Row(s)</span>
                  <span>{sqlResult.columns.length} Column(s)</span>
                </div>
              </>
            )}
          </div>
        </div>
      )}

      {subTab === 'ledger' && (
        <div className="flex-1 min-h-0 flex flex-col overflow-hidden">
          <div
            className={`shrink-0 border-b px-3 py-2 text-xs font-medium flex items-center gap-2 ${
              chainValid ? 'border-forest/25 bg-sage-soft text-canopy' : 'border-danger/30 bg-danger-soft text-danger'
            }`}
          >
            {chainValid ? <ShieldCheck className="h-4 w-4" /> : <ShieldAlert className="h-4 w-4" />}
            <span>
              {auditEntries.length === 0
                ? 'No manual overrides logged yet. Approve or revert a dispatch in Queue to append SHA-256 ledger hashes.'
                : chainValid
                  ? `SHA-256 hash chain verified across ${auditEntries.length} sequential override event(s).`
                  : 'Audit ledger hash mismatch detected between sequential entries.'}
            </span>
          </div>

          <div className="flex-1 overflow-auto wb-scroll">
            {auditEntries.length > 0 && (
              <table className="w-full border-collapse text-left text-[11.5px]">
                <thead className="sticky top-0 bg-surface-muted border-b border-border text-[10.5px] uppercase tracking-wider text-moss">
                  <tr>
                    <th className="px-3 py-1.5 border-r border-border-light font-semibold">Timestamp</th>
                    <th className="px-3 py-1.5 border-r border-border-light font-semibold">Action</th>
                    <th className="px-3 py-1.5 border-r border-border-light font-semibold">ASN Line</th>
                    <th className="px-3 py-1.5 border-r border-border-light font-semibold">Resolved SKU</th>
                    <th className="px-3 py-1.5 border-r border-border-light font-semibold">Operator</th>
                    <th className="px-3 py-1.5 font-semibold">SHA-256 Hash</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border-light">
                  {auditEntries.map((entry, idx) => (
                    <tr key={idx} className={idx % 2 === 1 ? 'bg-ivory/50' : ''}>
                      <td className="px-3 py-1.5 border-r border-border-light font-mono text-moss whitespace-nowrap">
                        {String(entry.timestamp || '')}
                      </td>
                      <td className="px-3 py-1.5 border-r border-border-light font-semibold text-ink whitespace-nowrap">
                        {String(entry.action || entry.event_type || '')}
                      </td>
                      <td className="px-3 py-1.5 border-r border-border-light font-mono text-ink whitespace-nowrap">
                        {String(entry.asn_line_id || '')}
                      </td>
                      <td className="px-3 py-1.5 border-r border-border-light font-mono text-forest whitespace-nowrap">
                        {String(entry.resolved_part_num || '')}
                      </td>
                      <td className="px-3 py-1.5 border-r border-border-light text-moss whitespace-nowrap">
                        {String(entry.operator_id || '')}
                      </td>
                      <td className="px-3 py-1.5 font-mono text-[11px] text-moss">
                        {String(entry.sha256_hash || '').slice(0, 24)}&hellip;
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        </div>
      )}

      {subTab === 'schema' && schemas && (
        <div className="flex-1 overflow-auto wb-scroll">
          <table className="w-full border-collapse text-left text-[11.5px]">
            <thead className="sticky top-0 bg-surface-muted border-b border-border text-[10.5px] uppercase tracking-wider text-moss">
              <tr>
                <th className="px-3 py-1.5 border-r border-border-light font-semibold">Table</th>
                <th className="px-3 py-1.5 border-r border-border-light font-semibold">Purpose</th>
                <th className="px-3 py-1.5 border-r border-border-light font-semibold">Required Columns</th>
                <th className="px-3 py-1.5 font-semibold w-24">Query</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border-light">
              {schemas.tables.map((tbl, idx) => (
                <tr key={tbl.table_name} className={idx % 2 === 1 ? 'bg-ivory/50' : ''}>
                  <td className="px-3 py-1.5 border-r border-border-light font-mono font-bold text-canopy whitespace-nowrap">
                    {schemas.schema}.{tbl.table_name}
                  </td>
                  <td className="px-3 py-1.5 border-r border-border-light text-moss">{tbl.description}</td>
                  <td className="px-3 py-1.5 border-r border-border-light font-mono text-[11px] text-forest">
                    {tbl.required_columns.join(', ')}
                  </td>
                  <td className="px-3 py-1.5">
                    <button
                      type="button"
                      onClick={() => {
                        const q = `SELECT * FROM ${schemas.schema}.${tbl.table_name} LIMIT 100`;
                        setSubTab('sql');
                        setSqlText(q);
                        void executeQuery(q);
                      }}
                      className="h-6 px-2 rounded-xs border border-border bg-surface hover:border-forest text-[11px] font-semibold text-ink inline-flex items-center gap-1"
                    >
                      <Play className="h-2.5 w-2.5 text-forest" />
                      Select
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
