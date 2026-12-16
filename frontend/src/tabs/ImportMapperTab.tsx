import { useEffect, useMemo, useState } from 'react';
import { CheckCircle2, Download, FileSpreadsheet, Upload } from 'lucide-react';
import { api, type PreviewIngestResponse, type TableSchemaMeta } from '../lib/api';
import { CANONICAL_TABLE_META, getTableLabel } from '../lib/tableMeta';

const UNMAPPED = '__UNMAPPED__';

interface ImportMapperTabProps {
  onRefresh: () => Promise<void>;
  initialTable?: string;
  tableRowCounts?: Record<string, number>;
}

export function ImportMapperTab({ onRefresh, initialTable, tableRowCounts }: ImportMapperTabProps) {
  const [tables, setTables] = useState<TableSchemaMeta[]>([]);
  const [selectedTable, setSelectedTable] = useState(initialTable || 'PURCHASE_ORDER_LINES');
  const [file, setFile] = useState<File | null>(null);
  const [dragOver, setDragOver] = useState(false);
  const [requiredOnly, setRequiredOnly] = useState(false);
  const [selectedSheet, setSelectedSheet] = useState<string>('');
  const [bucketMode, setBucketMode] = useState<'gross_physical' | 'unrestricted_only'>('gross_physical');
  const [dateFormat, setDateFormat] = useState<'DD/MM/YYYY' | 'MM/DD/YYYY'>('DD/MM/YYYY');
  const [preview, setPreview] = useState<PreviewIngestResponse | null>(null);
  const [mapping, setMapping] = useState<Record<string, string>>({});
  const [profileJson, setProfileJson] = useState('');
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<{ kind: 'ok' | 'err'; text: string } | null>(null);

  useEffect(() => {
    api
      .getSchemas()
      .then((res) => {
        setTables(res.tables);
        if (!initialTable && res.tables.length && !res.tables.some((t) => t.table_name === selectedTable)) {
          setSelectedTable(res.tables[0].table_name);
        }
      })
      .catch(() => {});
  }, []);

  useEffect(() => {
    if (initialTable && initialTable !== selectedTable) {
      setSelectedTable(initialTable);
      setSelectedSheet('');
      if (file) void runPreview(file, initialTable);
    }
  }, [initialTable]);

  const runPreview = async (
    targetFile: File,
    table: string,
    opts?: { sheet?: string; mappingJson?: string; bucket?: string; dateFmt?: string },
  ) => {
    setBusy(true);
    setNotice(null);
    try {
      const fd = new FormData();
      fd.append('file', targetFile);
      if (opts?.sheet) fd.append('sheet_name', opts.sheet);
      if (opts?.mappingJson) fd.append('explicit_mapping', opts.mappingJson);
      fd.append('stock_bucket_mode', opts?.bucket || bucketMode);
      fd.append('date_format', opts?.dateFmt || dateFormat);

      const res = await api.previewIngest(table, fd);
      setPreview(res);
      if (res.selected_sheet) setSelectedSheet(res.selected_sheet);

      const allCanon = new Set([...res.required_columns, ...res.optional_columns]);
      const canonToSrc: Record<string, string> = {};
      for (const [k, v] of Object.entries(res.suggested_mapping)) {
        if (!v) continue;
        if (allCanon.has(k) && !(k in canonToSrc)) {
          canonToSrc[k] = v;
        } else if (allCanon.has(v) && !(v in canonToSrc)) {
          canonToSrc[v] = k;
        }
      }
      setMapping(canonToSrc);
    } catch (err) {
      setPreview(null);
      setNotice({ kind: 'err', text: err instanceof Error ? err.message : 'Preview failed' });
    } finally {
      setBusy(false);
    }
  };

  const duplicateErrors = useMemo(() => {
    const used: Record<string, string[]> = {};
    for (const [canon, src] of Object.entries(mapping)) {
      if (!src || src === UNMAPPED) continue;
      used[src] = used[src] || [];
      used[src].push(canon);
    }
    return Object.entries(used)
      .filter(([, targets]) => targets.length > 1)
      .map(([src, targets]) => `Source column '${src}' is mapped multiple times (${targets.join(', ')}).`);
  }, [mapping]);

  const missingRequired = useMemo(() => {
    if (!preview) return [];
    return preview.required_columns.filter((req) => !mapping[req] || mapping[req] === UNMAPPED);
  }, [preview, mapping]);

  const buildExplicitMappingJson = () => {
    if (!preview) return '{}';
    const srcToCanon: Record<string, string> = {};
    for (const [canon, src] of Object.entries(mapping)) {
      if (src && src !== UNMAPPED) {
        srcToCanon[src] = canon;
      }
    }
    for (const raw of preview.raw_columns) {
      if (!(raw in srcToCanon)) {
        srcToCanon[raw] = '';
      }
    }
    return JSON.stringify({
      version: 1,
      target_table: selectedTable,
      stock_bucket_mode: bucketMode,
      date_format: dateFormat,
      explicit_mapping: srcToCanon,
    });
  };

  const handleCommit = async () => {
    if (!file || !preview || duplicateErrors.length || missingRequired.length) return;
    setBusy(true);
    setNotice(null);
    try {
      const fd = new FormData();
      fd.append('file', file);
      if (selectedSheet) fd.append('sheet_name', selectedSheet);
      fd.append('explicit_mapping', buildExplicitMappingJson());
      fd.append('stock_bucket_mode', bucketMode);
      fd.append('date_format', dateFormat);
      const res = await api.commitIngest(selectedTable, fd);
      await onRefresh();
      setNotice({
        kind: 'ok',
        text: `Ingested ${res.rows_loaded.toLocaleString()} row(s) into ${res.table_name}.${
          res.warnings.length ? ` Warnings: ${res.warnings.join(' | ')}` : ''
        }`,
      });
    } catch (err) {
      setNotice({ kind: 'err', text: err instanceof Error ? err.message : 'Ingest failed' });
    } finally {
      setBusy(false);
    }
  };

  const downloadProfile = () => {
    const content = buildExplicitMappingJson();
    const blob = new Blob([JSON.stringify(JSON.parse(content), null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `tonoplast_mapping_${selectedTable.toLowerCase()}.json`;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);
  };

  const activeMeta = tables.find((t) => t.table_name === selectedTable);

  const groupedTables = useMemo(() => {
    const core = tables
      .filter((t) => CANONICAL_TABLE_META[t.table_name]?.tier === 'core')
      .sort(
        (a, b) =>
          (CANONICAL_TABLE_META[a.table_name]?.step ?? 99) -
          (CANONICAL_TABLE_META[b.table_name]?.step ?? 99),
      );
    const supporting = tables.filter((t) => CANONICAL_TABLE_META[t.table_name]?.tier !== 'core');
    return [
      { title: 'Core Pipeline (Start Here)', list: core },
      { title: 'BOM & Reference Tables', list: supporting },
    ].filter((g) => g.list.length > 0);
  }, [tables]);

  return (
    <div className="flex-1 min-h-0 flex flex-col overflow-hidden">
      {/* Top Toolbar */}
      <div className="h-10 shrink-0 border-b border-border bg-surface-muted px-3 flex items-center justify-between gap-2">
        <div className="flex items-center gap-2 min-w-0">
          <span className="text-xs font-bold text-ink">ETL Import &amp; Column Mapper</span>
          <span className="text-[11px] text-moss hidden sm:inline">&rarr;</span>
          <span className="text-xs font-semibold text-forest truncate">{getTableLabel(selectedTable)}</span>
          <span className="font-mono text-[10.5px] text-moss hidden md:inline">({selectedTable})</span>
        </div>
        <div className="flex items-center gap-1.5 shrink-0">
          <a
            href={`/api/v1/templates/${encodeURIComponent(selectedTable)}?format=csv`}
            download={`${selectedTable.toLowerCase()}_template.csv`}
            className="h-7 px-2.5 rounded-sm border border-border bg-surface hover:border-forest text-[11px] font-semibold text-ink inline-flex items-center gap-1"
          >
            <Download className="h-3 w-3" />
            CSV Template
          </a>
          <a
            href="/api/v1/templates"
            download="tonoplast_starter_templates.xlsx"
            className="h-7 px-2.5 rounded-sm border border-border bg-surface hover:border-forest text-[11px] font-semibold text-ink inline-flex items-center gap-1"
          >
            <FileSpreadsheet className="h-3 w-3" />
            All Templates (.xlsx)
          </a>
        </div>
      </div>

      {/* Main Split Workbench */}
      <div className="flex-1 min-h-0 flex flex-col md:flex-row overflow-hidden">
        {/* Left Target Schema List */}
        <aside className="w-full md:w-64 shrink-0 border-b md:border-b-0 md:border-r border-border bg-ivory flex flex-col overflow-hidden">
          <div className="px-3 py-1.5 border-b border-border-light bg-surface text-[10.5px] font-bold uppercase tracking-wider text-moss">
            Target DuckDB Table
          </div>
          <div className="flex-1 overflow-y-auto wb-scroll divide-y divide-border-light">
            {groupedTables.map((grp) => (
              <div key={grp.title}>
                <div className="px-3 py-1 bg-surface-muted/70 text-[9.5px] font-bold uppercase tracking-wider text-moss">
                  {grp.title}
                </div>
                <div className="divide-y divide-border-light">
                  {grp.list.map((t) => {
                    const active = t.table_name === selectedTable;
                    const rowCnt = tableRowCounts?.[t.table_name] ?? 0;
                    const meta = CANONICAL_TABLE_META[t.table_name];
                    return (
                      <button
                        key={t.table_name}
                        type="button"
                        onClick={() => {
                          setSelectedTable(t.table_name);
                          setSelectedSheet('');
                          if (file) void runPreview(file, t.table_name);
                        }}
                        className={`w-full px-3 py-2 text-left transition-colors ${
                          active ? 'bg-sage-soft border-l-2 border-l-forest' : 'hover:bg-surface'
                        }`}
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="text-[11.5px] font-semibold text-ink truncate">
                            {meta?.step ? `${meta.step}. ` : ''}
                            {meta?.label || t.table_name}
                          </span>
                          <span
                            className={`font-mono text-[10px] tabular-nums shrink-0 ${
                              rowCnt > 0 ? 'text-forest font-semibold' : 'text-moss'
                            }`}
                          >
                            {rowCnt.toLocaleString()}
                          </span>
                        </div>
                        <div className="font-mono text-[10px] text-moss truncate">{t.table_name}</div>
                      </button>
                    );
                  })}
                </div>
              </div>
            ))}
          </div>
        </aside>

        {/* Right File Options + Mapping Grid */}
        <div className="flex-1 min-w-0 flex flex-col overflow-hidden bg-surface">
          {/* Ingestion Config Strip */}
          <div className="shrink-0 border-b border-border bg-ivory p-3 space-y-2.5">
            {activeMeta && (
              <div className="text-[11px] text-moss">
                <strong className="text-ink font-mono">{activeMeta.table_name}</strong>: {activeMeta.description}
              </div>
            )}

            <div className="grid grid-cols-1 lg:grid-cols-3 gap-2.5 items-end">
              <label className="block space-y-1 text-[11px]">
                <span className="font-semibold text-moss uppercase">Source File (CSV / XLSX / PDF)</span>
                <input
                  type="file"
                  accept=".csv,.xlsx,.xlsm,.xls,.pdf"
                  onChange={(e) => {
                    const f = e.target.files?.[0];
                    if (!f) return;
                    setFile(f);
                    setSelectedSheet('');
                    void runPreview(f, selectedTable, { mappingJson: profileJson || undefined });
                  }}
                  className="block w-full text-[11px] text-ink file:mr-2 file:rounded-sm file:border-0 file:bg-forest file:px-3 file:py-1 file:text-[11px] file:font-semibold file:text-white hover:file:bg-canopy cursor-pointer"
                />
              </label>

              <label className="block space-y-1 text-[11px]">
                <span className="font-semibold text-moss uppercase">Regional Date Format</span>
                <select
                  value={dateFormat}
                  onChange={(e) => setDateFormat(e.target.value as 'DD/MM/YYYY' | 'MM/DD/YYYY')}
                  className="w-full h-7 rounded-sm border border-border bg-surface px-2 text-xs text-ink"
                >
                  <option value="DD/MM/YYYY">DD/MM/YYYY (India / EU / ISO)</option>
                  <option value="MM/DD/YYYY">MM/DD/YYYY (US Standard)</option>
                </select>
              </label>

              {selectedTable === 'WAREHOUSE_INVENTORY_LEDGER' ? (
                <label className="block space-y-1 text-[11px]">
                  <span className="font-semibold text-moss uppercase">Stock Bucket Mode</span>
                  <select
                    value={bucketMode}
                    onChange={(e) => setBucketMode(e.target.value as 'gross_physical' | 'unrestricted_only')}
                    className="w-full h-7 rounded-sm border border-border bg-surface px-2 text-xs text-ink"
                  >
                    <option value="gross_physical">gross_physical (Unrestricted + Blocked)</option>
                    <option value="unrestricted_only">unrestricted_only</option>
                  </select>
                </label>
              ) : (
                <label className="block space-y-1 text-[11px]">
                  <span className="font-semibold text-moss uppercase">Load Saved Mapping Profile (.json)</span>
                  <input
                    type="file"
                    accept=".json"
                    onChange={async (e) => {
                      const jf = e.target.files?.[0];
                      if (!jf) return;
                      const txt = await jf.text();
                      setProfileJson(txt);
                      if (file) void runPreview(file, selectedTable, { sheet: selectedSheet, mappingJson: txt });
                    }}
                    className="block w-full text-[11px] text-moss file:mr-2 file:rounded-sm file:border file:border-border file:bg-surface file:px-2 file:py-0.5 file:text-[11px] file:font-semibold file:text-ink"
                  />
                </label>
              )}
            </div>

            {preview && preview.sheet_names.length > 1 && (
              <label className="inline-flex items-center gap-2 text-xs">
                <span className="font-semibold text-moss">Excel Sheet:</span>
                <select
                  value={selectedSheet}
                  onChange={(e) => {
                    const s = e.target.value;
                    setSelectedSheet(s);
                    if (file) void runPreview(file, selectedTable, { sheet: s });
                  }}
                  className="h-7 rounded-sm border border-border bg-surface px-2 text-xs text-ink"
                >
                  {preview.sheet_names.map((name) => (
                    <option key={name} value={name}>
                      {name}
                    </option>
                  ))}
                </select>
              </label>
            )}

            {notice && (
              <div
                className={`rounded-sm border px-3 py-1.5 text-xs font-medium ${
                  notice.kind === 'ok'
                    ? 'border-forest/30 bg-sage-soft text-canopy'
                    : 'border-danger/30 bg-danger-soft text-danger'
                }`}
              >
                {notice.text}
              </div>
            )}
          </div>

          {/* Interactive Column Mapper Table + Drag & Drop Zone */}
          {!preview ? (
            <div
              onDragOver={(e) => {
                e.preventDefault();
                setDragOver(true);
              }}
              onDragLeave={() => setDragOver(false)}
              onDrop={(e) => {
                e.preventDefault();
                setDragOver(false);
                const dropped = e.dataTransfer.files?.[0];
                if (!dropped) return;
                setFile(dropped);
                setSelectedSheet('');
                void runPreview(dropped, selectedTable, { mappingJson: profileJson || undefined });
              }}
              className="flex-1 flex flex-col items-center justify-center p-8 text-center text-xs text-moss"
            >
              <label
                className={`max-w-md w-full border-2 border-dashed rounded-sm p-8 flex flex-col items-center gap-2.5 cursor-pointer transition-colors ${
                  dragOver ? 'border-forest bg-sage-soft/50 text-ink' : 'border-border bg-ivory/60 hover:border-forest/70'
                }`}
              >
                <Upload className="h-7 w-7 text-forest" />
                <div className="text-xs font-semibold text-ink">
                  Drop a CSV, Excel (.xlsx), or PDF export here
                </div>
                <div className="text-[11px] text-moss">
                  or click to browse and auto-map into{' '}
                  <strong className="font-mono text-ink">{selectedTable}</strong>
                </div>
                <input
                  type="file"
                  accept=".csv,.xlsx,.xlsm,.xls,.pdf"
                  className="hidden"
                  onChange={(e) => {
                    const f = e.target.files?.[0];
                    if (!f) return;
                    setFile(f);
                    setSelectedSheet('');
                    void runPreview(f, selectedTable, { mappingJson: profileJson || undefined });
                  }}
                />
              </label>
            </div>
          ) : (
            <div className="flex-1 min-h-0 flex flex-col overflow-hidden">
              <div className="h-9 shrink-0 border-b border-border bg-surface-muted px-3 flex items-center justify-between gap-2">
                <div className="text-xs font-semibold text-ink truncate">
                  {preview.filename} &bull; {preview.row_count.toLocaleString()} row(s) detected
                </div>
                <div className="flex items-center gap-1.5">
                  <button
                    type="button"
                    onClick={() => setRequiredOnly((v) => !v)}
                    className={`h-7 px-2.5 rounded-sm border text-[11px] font-semibold ${
                      requiredOnly
                        ? 'border-forest bg-sage-soft text-canopy'
                        : 'border-border bg-surface text-moss hover:text-ink'
                    }`}
                  >
                    {requiredOnly ? 'Required Only' : 'All Fields'}
                  </button>
                  <button
                    type="button"
                    onClick={downloadProfile}
                    className="h-7 px-2.5 rounded-sm border border-border bg-surface text-[11px] font-semibold text-ink hover:border-forest"
                  >
                    Save Profile (.json)
                  </button>
                  <button
                    type="button"
                    disabled={busy || duplicateErrors.length > 0 || missingRequired.length > 0}
                    onClick={handleCommit}
                    className="h-7 px-3 rounded-sm bg-forest hover:bg-canopy text-white text-[11px] font-semibold inline-flex items-center gap-1 disabled:opacity-45"
                  >
                    <CheckCircle2 className="h-3.5 w-3.5" />
                    {busy ? 'Importing...' : `Commit ${preview.row_count.toLocaleString()} Rows`}
                  </button>
                </div>
              </div>

              {(duplicateErrors.length > 0 || missingRequired.length > 0) && (
                <div className="shrink-0 border-b border-warning/30 bg-warning-soft px-3 py-1.5 text-[11px] text-warning space-y-0.5">
                  {duplicateErrors.map((msg) => (
                    <div key={msg} className="text-danger font-medium">
                      {msg}
                    </div>
                  ))}
                  {missingRequired.length > 0 && (
                    <div>
                      Map required column(s): <strong className="font-mono">{missingRequired.join(', ')}</strong>
                    </div>
                  )}
                </div>
              )}

              <div className="flex-1 overflow-auto wb-scroll">
                <table className="w-full border-collapse text-left text-[11.5px]">
                  <thead className="sticky top-0 z-10 bg-surface-muted border-b border-border text-[10.5px] uppercase tracking-wider text-moss">
                    <tr>
                      <th className="px-3 py-1.5 border-r border-border-light font-semibold">Canonical Field</th>
                      <th className="px-3 py-1.5 border-r border-border-light font-semibold w-24">Rule</th>
                      <th className="px-3 py-1.5 border-r border-border-light font-semibold">Sample Value</th>
                      <th className="px-3 py-1.5 font-semibold w-64">Mapped Source Column</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border-light">
                    {(requiredOnly
                      ? preview.required_columns
                      : [...preview.required_columns, ...preview.optional_columns]
                    ).map((canon) => {
                      const isReq = preview.required_columns.includes(canon);
                      const selectedSrc = mapping[canon] || UNMAPPED;
                      return (
                        <tr key={canon} className="hover:bg-ivory">
                          <td className="px-3 py-1.5 border-r border-border-light font-mono font-semibold text-ink">
                            {canon}
                          </td>
                          <td className="px-3 py-1.5 border-r border-border-light">
                            {isReq ? (
                              <span className="inline-block rounded-xs border border-danger/30 bg-danger-soft px-1.5 py-0.5 text-[10px] font-semibold text-danger">
                                Required
                              </span>
                            ) : (
                              <span className="text-[10.5px] text-moss">Optional</span>
                            )}
                          </td>
                          <td className="px-3 py-1.5 border-r border-border-light font-mono text-moss max-w-xs truncate">
                            {selectedSrc !== UNMAPPED ? preview.sample_values[selectedSrc] : '—'}
                          </td>
                          <td className="px-3 py-1">
                            <select
                              value={selectedSrc}
                              onChange={(e) => setMapping((prev) => ({ ...prev, [canon]: e.target.value }))}
                              className="w-full h-7 rounded-sm border border-border bg-surface px-2 font-mono text-[11px] text-ink focus:outline-none focus:border-forest"
                            >
                              <option value={UNMAPPED}>&mdash; Not mapped &mdash;</option>
                              {preview.raw_columns.map((raw) => (
                                <option key={raw} value={raw}>
                                  {raw}
                                </option>
                              ))}
                            </select>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
