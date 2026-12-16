import { useCallback, useEffect, useMemo, useState } from 'react';
import { ActivityRail } from './components/ActivityRail';
import { CommandPalette } from './components/CommandPalette';
import { ExplorerPane } from './components/ExplorerPane';
import { StatusBar } from './components/StatusBar';
import { TopCommandBar, type WorkbenchViewId } from './components/TopCommandBar';
import {
  api,
  type DesktopUpdateCheckDto,
  type SummaryDto,
  type TableSchemaMeta,
  type WorkspaceConfigDto,
} from './lib/api';
import { ApReconciliationTab } from './tabs/ApReconciliationTab';
import { AuditSqlTab } from './tabs/AuditSqlTab';
import { ImportMapperTab } from './tabs/ImportMapperTab';
import { InventoryBomTab } from './tabs/InventoryBomTab';
import { SimulatorTab } from './tabs/SimulatorTab';
import { TriageTab } from './tabs/TriageTab';
import { safeNumber } from './lib/format';

const ACTION_VERDICTS = new Set([
  'UNMATCHED_PO',
  'SKU_REVIEW_REQUIRED',
  'INVALID_OR_MISSING_ETA',
  'CRITICAL_SHORT_SHIPMENT_EXPOSED',
  'SHORT_AGAINST_PO',
]);

export function App() {
  const [activeView, setActiveView] = useState<WorkbenchViewId>('triage');
  const [explorerOpen, setExplorerOpen] = useState(true);
  const [paletteOpen, setPaletteOpen] = useState(false);

  const [config, setConfig] = useState<WorkspaceConfigDto | null>(null);
  const [summary, setSummary] = useState<SummaryDto | null>(null);
  const [tables, setTables] = useState<TableSchemaMeta[]>([]);
  const [schemaName, setSchemaName] = useState('tonoplast');
  const [triageRows, setTriageRows] = useState<Record<string, unknown>[]>([]);
  const [bomRows, setBomRows] = useState<Record<string, unknown>[]>([]);
  const [inventoryRows, setInventoryRows] = useState<Record<string, unknown>[]>([]);
  const [apRows, setApRows] = useState<Record<string, unknown>[]>([]);
  const [apSummary, setApSummary] = useState<Record<string, unknown>>({});
  const [auditMeta, setAuditMeta] = useState<{ chainValid: boolean; count: number }>({
    chainValid: true,
    count: 0,
  });

  const [sqlPresetQuery, setSqlPresetQuery] = useState<string | undefined>(undefined);
  const [importTargetTable, setImportTargetTable] = useState<string | undefined>(undefined);
  const [triageVerdictFilter, setTriageVerdictFilter] = useState<string>('ALL');

  const [updateInfo, setUpdateInfo] = useState<DesktopUpdateCheckDto | null>(null);
  const [updateMsg, setUpdateMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [errorBanner, setErrorBanner] = useState<string | null>(null);

  const refreshAll = useCallback(async () => {
    setErrorBanner(null);
    try {
      const [cfgRes, sumRes, triRes, invRes, bomRes, apRes, schRes, audRes] = await Promise.all([
        api.getWorkspaceConfig(),
        api.getSummary(),
        api.getTriage(),
        api.getInventory(),
        api.getStarvation(),
        api.getApDiscrepancies(),
        api.getSchemas(),
        api.getAudit(),
      ]);
      setConfig(cfgRes);
      setSummary(sumRes);
      setTriageRows(triRes.items);
      setInventoryRows(invRes.items);
      setBomRows(bomRes.items);
      setApRows(apRes.items);
      setApSummary(apRes.summary);
      setTables(schRes.tables);
      setSchemaName(schRes.schema || 'tonoplast');
      setAuditMeta({ chainValid: audRes.chain_valid, count: audRes.count });
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : 'Failed to load workspace analytics.');
    }
  }, []);

  useEffect(() => {
    refreshAll();
  }, [refreshAll]);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        setPaletteOpen((prev) => !prev);
      } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'b') {
        e.preventDefault();
        setExplorerOpen((prev) => !prev);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, []);

  const runAction = async (fn: () => Promise<unknown>) => {
    setBusy(true);
    setErrorBanner(null);
    try {
      await fn();
      await refreshAll();
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : 'Action failed.');
    } finally {
      setBusy(false);
    }
  };

  const handleCheckUpdate = async () => {
    setUpdateMsg('Checking GitHub Releases...');
    try {
      const res = await api.checkDesktopUpdate();
      setUpdateInfo(res);
      if (res.status === 'offline') {
        setUpdateMsg('Offline — update check skipped.');
      } else if (!res.update_available) {
        setUpdateMsg(`Up to date (v${res.current_version}).`);
      } else {
        setUpdateMsg(`Update available: v${res.latest_version}`);
      }
    } catch (err) {
      setUpdateMsg(err instanceof Error ? err.message : 'Update check failed.');
    }
  };

  const handleApplyUpdate = async () => {
    if (!updateInfo?.update_available) return;
    setBusy(true);
    setUpdateMsg(`Downloading & verifying v${updateInfo.latest_version}...`);
    try {
      const res = await api.applyDesktopUpdate();
      setUpdateMsg(
        res.status === 'launching'
          ? `Installing v${res.latest_version} (SHA-256 verified)...`
          : `Already up to date (v${res.current_version}).`,
      );
    } catch (err) {
      setUpdateMsg(err instanceof Error ? err.message : 'Update failed.');
    } finally {
      setBusy(false);
    }
  };

  const actionRequiredCount = useMemo(
    () => triageRows.filter((r) => ACTION_VERDICTS.has(String(r.operational_verdict || ''))).length,
    [triageRows],
  );

  const apFlaggedCount = safeNumber(apSummary.flagged_invoice_count);

  return (
    <div className="h-screen w-screen overflow-hidden flex flex-col bg-chrome text-ink">
      <TopCommandBar
        config={config}
        summary={summary}
        activeView={activeView}
        explorerOpen={explorerOpen}
        triageCount={triageRows.length}
        actionRequiredCount={actionRequiredCount}
        busy={busy}
        updateInfo={updateInfo}
        updateMsg={updateMsg}
        onSelectView={setActiveView}
        onToggleExplorer={() => setExplorerOpen((prev) => !prev)}
        onOpenPalette={() => setPaletteOpen(true)}
        onRefresh={refreshAll}
        onLoadDemo={() => runAction(() => api.loadDemo())}
        onResetApprovals={() => runAction(() => api.resetOverrides())}
        onClearWorkspace={() => runAction(() => api.clearWorkspace())}
        onSwitchWorkspace={(name, create) => runAction(() => api.switchWorkspace(name, create))}
        onCheckUpdate={handleCheckUpdate}
        onApplyUpdate={handleApplyUpdate}
      />

      {errorBanner && (
        <div className="shrink-0 border-b border-danger/35 bg-danger-soft px-3 py-1.5 text-xs font-medium text-danger flex items-center justify-between">
          <span>{errorBanner}</span>
          <button type="button" onClick={() => setErrorBanner(null)} className="underline text-[11px]">
            Dismiss
          </button>
        </div>
      )}

      <div className="flex-1 min-h-0 flex overflow-hidden">
        <ActivityRail
          activeView={activeView}
          explorerOpen={explorerOpen}
          actionRequiredCount={actionRequiredCount}
          apFlaggedCount={apFlaggedCount}
          onSelectView={setActiveView}
          onToggleExplorer={() => setExplorerOpen((prev) => !prev)}
        />

        {explorerOpen && (
          <ExplorerPane
            schemaName={schemaName}
            tables={tables}
            summary={summary}
            triageRows={triageRows}
            apRows={apRows}
            bomRows={bomRows}
            inventoryRows={inventoryRows}
            activeView={activeView}
            onSelectView={setActiveView}
            onInspectSql={(sql) => {
              setSqlPresetQuery(sql);
              setActiveView('audit');
            }}
            onImportTable={(tableName) => {
              setImportTargetTable(tableName);
              setActiveView('import');
            }}
            onFilterVerdict={(verdict) => {
              setTriageVerdictFilter(verdict);
              setActiveView('triage');
            }}
          />
        )}

        <main className="flex-1 min-w-0 min-h-0 bg-surface flex flex-col overflow-hidden">
          {activeView === 'triage' && (
            <TriageTab
              config={config}
              summary={summary}
              triageRows={triageRows}
              externalVerdict={triageVerdictFilter}
              onVerdictChange={setTriageVerdictFilter}
              onGoImport={(tableName) => {
                if (tableName) setImportTargetTable(tableName);
                setActiveView('import');
              }}
              onLoadDemo={() => runAction(() => api.loadDemo())}
              onRefresh={refreshAll}
            />
          )}
          {activeView === 'ap' && (
            <ApReconciliationTab
              config={config}
              apRows={apRows}
              apSummary={apSummary}
              onGoImport={() => {
                setImportTargetTable('SUPPLIER_INVOICES');
                setActiveView('import');
              }}
              onLoadDemo={() => runAction(() => api.loadDemo())}
            />
          )}
          {activeView === 'inventory' && (
            <InventoryBomTab
              config={config}
              bomRows={bomRows}
              inventoryRows={inventoryRows}
              onGoImport={() => setActiveView('import')}
            />
          )}
          {activeView === 'simulate' && <SimulatorTab config={config} />}
          {activeView === 'import' && (
            <ImportMapperTab
              onRefresh={refreshAll}
              initialTable={importTargetTable}
              tableRowCounts={summary?.telemetry?.table_row_counts}
            />
          )}
          {activeView === 'audit' && (
            <AuditSqlTab summary={summary} externalSql={sqlPresetQuery} />
          )}
        </main>
      </div>

      <StatusBar
        config={config}
        summary={summary}
        auditCount={auditMeta.count}
        chainValid={auditMeta.chainValid}
      />

      <CommandPalette
        open={paletteOpen}
        schemaName={schemaName}
        tables={tables}
        onClose={() => setPaletteOpen(false)}
        onSelectView={setActiveView}
        onInspectSql={(sql) => {
          setSqlPresetQuery(sql);
          setActiveView('audit');
        }}
        onImportTable={(tableName) => {
          setImportTargetTable(tableName);
          setActiveView('import');
        }}
        onLoadDemo={() => runAction(() => api.loadDemo())}
        onResetApprovals={() => runAction(() => api.resetOverrides())}
        onToggleExplorer={() => setExplorerOpen((prev) => !prev)}
      />
    </div>
  );
}

export default App;
