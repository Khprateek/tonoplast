import { useEffect, useRef, useState } from 'react';
import {
  ArrowUpCircle,
  BookOpen,
  Check,
  Copy,
  Download,
  FolderPlus,
  Minus,
  PanelLeft,
  RefreshCw,
  RotateCcw,
  Search,
  Sparkles,
  Square,
  Trash2,
  Upload,
  X,
} from 'lucide-react';
import type { DesktopUpdateCheckDto, SummaryDto, WorkspaceConfigDto } from '../lib/api';

export type WorkbenchViewId = 'triage' | 'ap' | 'inventory' | 'simulate' | 'import' | 'audit';

type TitleMenuId = 'workspace' | 'view' | 'data' | 'help' | null;

interface PywebviewWindowApi {
  minimize?: () => Promise<void> | void;
  toggle_maximize?: () => Promise<boolean> | boolean;
  is_maximized?: () => Promise<boolean> | boolean;
  close?: () => Promise<void> | void;
}

declare global {
  interface Window {
    pywebview?: {
      api?: PywebviewWindowApi;
    };
  }
}

interface TopCommandBarProps {
  config: WorkspaceConfigDto | null;
  summary: SummaryDto | null;
  activeView: WorkbenchViewId;
  explorerOpen: boolean;
  triageCount: number;
  actionRequiredCount: number;
  busy: boolean;
  updateInfo: DesktopUpdateCheckDto | null;
  onSelectView: (view: WorkbenchViewId) => void;
  onToggleExplorer: () => void;
  onOpenPalette: () => void;
  onRefresh: () => Promise<void>;
  onLoadDemo: () => Promise<void>;
  onResetApprovals: () => Promise<void>;
  onClearWorkspace: () => Promise<void>;
  onSwitchWorkspace: (name: string, create: boolean) => Promise<void>;
  onCheckUpdate: () => Promise<void>;
  onApplyUpdate: () => Promise<void>;
  updateMsg: string | null;
}

const VIEW_MENU_ITEMS: Array<{ id: WorkbenchViewId; label: string }> = [
  { id: 'triage', label: 'Dispatch Exception Queue' },
  { id: 'ap', label: '3-Way AP Cash Defense' },
  { id: 'inventory', label: 'Inventory & BOM Tree' },
  { id: 'simulate', label: 'What-If Disruption Planner' },
  { id: 'import', label: 'Import & Column Mapper' },
  { id: 'audit', label: 'DuckDB SQL & Audit Ledger' },
];

export function TopCommandBar({
  config,
  activeView,
  explorerOpen,
  busy,
  updateInfo,
  onSelectView,
  onToggleExplorer,
  onOpenPalette,
  onRefresh,
  onLoadDemo,
  onResetApprovals,
  onClearWorkspace,
  onSwitchWorkspace,
  onCheckUpdate,
  onApplyUpdate,
  updateMsg,
}: TopCommandBarProps) {
  const [openMenu, setOpenMenu] = useState<TitleMenuId>(null);
  const [newWsOpen, setNewWsOpen] = useState(false);
  const [newWsName, setNewWsName] = useState('');
  const [hasDesktopBridge, setHasDesktopBridge] = useState(false);
  const [isMaximized, setIsMaximized] = useState(false);

  const headerRef = useRef<HTMLElement>(null);

  useEffect(() => {
    const syncBridge = () => {
      const bridge = window.pywebview?.api;
      setHasDesktopBridge(Boolean(bridge && typeof bridge.close === 'function'));
      if (bridge?.is_maximized) {
        Promise.resolve(bridge.is_maximized())
          .then((val) => setIsMaximized(Boolean(val)))
          .catch(() => {});
      }
    };
    syncBridge();
    const t1 = window.setTimeout(syncBridge, 150);
    const t2 = window.setTimeout(syncBridge, 600);
    window.addEventListener('pywebviewready', syncBridge);
    return () => {
      window.clearTimeout(t1);
      window.clearTimeout(t2);
      window.removeEventListener('pywebviewready', syncBridge);
    };
  }, []);

  useEffect(() => {
    const onPointerDown = (e: MouseEvent) => {
      if (headerRef.current && !headerRef.current.contains(e.target as Node)) {
        setOpenMenu(null);
        setNewWsOpen(false);
      }
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setOpenMenu(null);
        setNewWsOpen(false);
      }
    };
    window.addEventListener('mousedown', onPointerDown);
    window.addEventListener('keydown', onKeyDown);
    return () => {
      window.removeEventListener('mousedown', onPointerDown);
      window.removeEventListener('keydown', onKeyDown);
    };
  }, []);

  const handleToggleMaximize = () => {
    const bridge = window.pywebview?.api;
    if (!bridge?.toggle_maximize) return;
    Promise.resolve(bridge.toggle_maximize())
      .then((val) => setIsMaximized(Boolean(val)))
      .catch(() => {});
  };

  const workspaceLabel = config?.facility_name || 'Default Plant Workspace';
  const versionLabel = config?.app_version || '0.3.7';

  return (
    <header
      ref={headerRef}
      className="h-11 w-full shrink-0 bg-canopy-dark text-white border-b border-black/35 flex items-center justify-between gap-2 pl-2.5 pr-1 select-none z-30 relative"
    >
      {/* Left: Brand, Titlebar Menus (Workspace / View / Data / Help), Active Plant Switcher */}
      <div className="flex items-center gap-1.5 min-w-0">
        <div
          className="flex items-center gap-2 pr-2.5 border-r border-white/15 shrink-0 pywebview-drag-region"
          onDoubleClick={handleToggleMaximize}
          title={`Tonoplast v${versionLabel} — ${workspaceLabel}`}
        >
          <img
            src="/images/logo_white.png"
            alt="Tonoplast"
            className="h-5 w-5 rounded-sm pointer-events-none"
          />
          <span className="font-bold text-xs tracking-tight text-white hidden sm:inline pointer-events-none">
            Tonoplast
          </span>
        </div>

        {/* Desktop-style Menu Bar (like VS Code / Antigravity) */}
        <nav aria-label="Application Menu" className="hidden md:flex items-center gap-0.5 text-xs relative shrink-0">
          {/* Workspace Menu */}
          <div className="relative">
            <button
              type="button"
              onClick={() => setOpenMenu((m) => (m === 'workspace' ? null : 'workspace'))}
              className={`h-7 px-2 rounded-sm font-medium transition-colors whitespace-nowrap ${
                openMenu === 'workspace'
                  ? 'bg-white/18 text-white'
                  : 'text-white/80 hover:bg-white/10 hover:text-white'
              }`}
            >
              Workspace
            </button>
            {openMenu === 'workspace' && (
              <div className="absolute left-0 top-8 z-50 w-64 rounded-sm border border-border bg-surface shadow-xl py-1 text-xs text-ink">
                <div className="px-3 py-1 text-[11px] font-semibold uppercase tracking-wider text-moss">
                  Plant: {workspaceLabel}
                </div>
                {config?.desktop_mode && config.workspaces.length > 0 && (
                  <>
                    {config.workspaces.map((ws) => {
                      const current = ws.slug === (config.active_workspace_slug || 'default');
                      return (
                        <button
                          key={ws.slug}
                          type="button"
                          disabled={busy}
                          onClick={async () => {
                            setOpenMenu(null);
                            await onSwitchWorkspace(ws.slug, false);
                          }}
                          className="w-full px-3 py-1.5 text-left hover:bg-surface-muted flex items-center justify-between text-ink"
                        >
                          <span className="truncate">{ws.display_name}</span>
                          {current && <Check className="h-3.5 w-3.5 text-forest shrink-0" />}
                        </button>
                      );
                    })}
                    <button
                      type="button"
                      onClick={() => {
                        setOpenMenu(null);
                        setNewWsOpen(true);
                      }}
                      className="w-full px-3 py-1.5 text-left hover:bg-surface-muted flex items-center gap-2 text-forest font-medium"
                    >
                      <FolderPlus className="h-3.5 w-3.5" />
                      New Plant Workspace...
                    </button>
                    <div className="my-1 border-t border-border-light" />
                  </>
                )}
                <button
                  type="button"
                  disabled={busy}
                  onClick={async () => {
                    setOpenMenu(null);
                    await onLoadDemo();
                  }}
                  className="w-full px-3 py-1.5 text-left hover:bg-surface-muted flex items-center gap-2 text-ink"
                >
                  <Sparkles className="h-3.5 w-3.5 text-forest" />
                  Load Demo Plant Dataset
                </button>
                <button
                  type="button"
                  disabled={busy}
                  onClick={async () => {
                    setOpenMenu(null);
                    await onResetApprovals();
                  }}
                  className="w-full px-3 py-1.5 text-left hover:bg-surface-muted flex items-center gap-2 text-ink"
                >
                  <RotateCcw className="h-3.5 w-3.5 text-moss" />
                  Reset Manual Approvals
                </button>
                <button
                  type="button"
                  disabled={busy}
                  onClick={async () => {
                    setOpenMenu(null);
                    await onClearWorkspace();
                  }}
                  className="w-full px-3 py-1.5 text-left hover:bg-danger-soft flex items-center gap-2 text-danger"
                >
                  <Trash2 className="h-3.5 w-3.5" />
                  Clear Workspace Tables
                </button>
                {config?.desktop_mode && (
                  <>
                    <div className="my-1 border-t border-border-light" />
                    <button
                      type="button"
                      disabled={busy}
                      onClick={async () => {
                        setOpenMenu(null);
                        await onCheckUpdate();
                      }}
                      className="w-full px-3 py-1.5 text-left hover:bg-surface-muted flex items-center gap-2 text-ink"
                    >
                      <ArrowUpCircle className="h-3.5 w-3.5 text-forest" />
                      Check Desktop Updates
                    </button>
                    {updateMsg && (
                      <div className="px-3 py-1 text-[11px] text-moss border-t border-border-light">{updateMsg}</div>
                    )}
                  </>
                )}
              </div>
            )}
          </div>

          {/* View Menu */}
          <div className="relative">
            <button
              type="button"
              onClick={() => setOpenMenu((m) => (m === 'view' ? null : 'view'))}
              className={`h-7 px-2 rounded-sm font-medium transition-colors whitespace-nowrap ${
                openMenu === 'view'
                  ? 'bg-white/18 text-white'
                  : 'text-white/80 hover:bg-white/10 hover:text-white'
              }`}
            >
              View
            </button>
            {openMenu === 'view' && (
              <div className="absolute left-0 top-8 z-50 w-60 rounded-sm border border-border bg-surface shadow-xl py-1 text-xs text-ink">
                {VIEW_MENU_ITEMS.map((item) => (
                  <button
                    key={item.id}
                    type="button"
                    onClick={() => {
                      setOpenMenu(null);
                      onSelectView(item.id);
                    }}
                    className="w-full px-3 py-1.5 text-left hover:bg-surface-muted flex items-center justify-between text-ink"
                  >
                    <span>{item.label}</span>
                    {activeView === item.id && <Check className="h-3.5 w-3.5 text-forest" />}
                  </button>
                ))}
                <div className="my-1 border-t border-border-light" />
                <button
                  type="button"
                  onClick={() => {
                    setOpenMenu(null);
                    onToggleExplorer();
                  }}
                  className="w-full px-3 py-1.5 text-left hover:bg-surface-muted flex items-center justify-between text-ink"
                >
                  <span className="inline-flex items-center gap-2">
                    <PanelLeft className="h-3.5 w-3.5 text-moss" />
                    {explorerOpen ? 'Hide DuckDB Explorer' : 'Show DuckDB Explorer'}
                  </span>
                  <kbd className="font-mono text-[11px] text-moss">Ctrl+B</kbd>
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setOpenMenu(null);
                    onOpenPalette();
                  }}
                  className="w-full px-3 py-1.5 text-left hover:bg-surface-muted flex items-center justify-between text-ink"
                >
                  <span className="inline-flex items-center gap-2">
                    <Search className="h-3.5 w-3.5 text-moss" />
                    Command Palette
                  </span>
                  <kbd className="font-mono text-[11px] text-moss">Ctrl+K</kbd>
                </button>
              </div>
            )}
          </div>

          {/* Data Menu */}
          <div className="relative">
            <button
              type="button"
              onClick={() => setOpenMenu((m) => (m === 'data' ? null : 'data'))}
              className={`h-7 px-2 rounded-sm font-medium transition-colors whitespace-nowrap ${
                openMenu === 'data'
                  ? 'bg-white/18 text-white'
                  : 'text-white/80 hover:bg-white/10 hover:text-white'
              }`}
            >
              Data
            </button>
            {openMenu === 'data' && (
              <div className="absolute left-0 top-8 z-50 w-60 rounded-sm border border-border bg-surface shadow-xl py-1 text-xs text-ink">
                <button
                  type="button"
                  onClick={() => {
                    setOpenMenu(null);
                    onSelectView('import');
                  }}
                  className="w-full px-3 py-1.5 text-left hover:bg-surface-muted flex items-center gap-2 text-ink"
                >
                  <Upload className="h-3.5 w-3.5 text-forest" />
                  Import CSV / Excel / PDF...
                </button>
                <a
                  href="/api/v1/export/reconciliation"
                  download="tonoplast_reconciliation_pack.xlsx"
                  onClick={() => setOpenMenu(null)}
                  className="w-full px-3 py-1.5 text-left hover:bg-surface-muted flex items-center gap-2 text-ink"
                >
                  <Download className="h-3.5 w-3.5 text-forest" />
                  Export 6-Sheet Workbook (.xlsx)
                </a>
                <button
                  type="button"
                  disabled={busy}
                  onClick={async () => {
                    setOpenMenu(null);
                    await onRefresh();
                  }}
                  className="w-full px-3 py-1.5 text-left hover:bg-surface-muted flex items-center gap-2 text-ink"
                >
                  <RefreshCw className="h-3.5 w-3.5 text-moss" />
                  Recompute DuckDB Views
                </button>
              </div>
            )}
          </div>

          {/* Help Menu */}
          <div className="relative">
            <button
              type="button"
              onClick={() => setOpenMenu((m) => (m === 'help' ? null : 'help'))}
              className={`h-7 px-2 rounded-sm font-medium transition-colors whitespace-nowrap ${
                openMenu === 'help'
                  ? 'bg-white/18 text-white'
                  : 'text-white/80 hover:bg-white/10 hover:text-white'
              }`}
            >
              Help
            </button>
            {openMenu === 'help' && (
              <div className="absolute left-0 top-8 z-50 w-64 rounded-sm border border-border bg-surface shadow-xl py-1 text-xs text-ink">
                <a
                  href="/docs"
                  target="_blank"
                  rel="noreferrer"
                  onClick={() => setOpenMenu(null)}
                  className="w-full px-3 py-1.5 text-left hover:bg-surface-muted flex items-center gap-2 text-ink"
                >
                  <BookOpen className="h-3.5 w-3.5 text-forest" />
                  FastAPI OpenAPI / REST Docs
                </a>
                <div className="my-1 border-t border-border-light" />
                <div className="px-3 py-1.5 text-[11px] text-moss space-y-1">
                  <div className="font-semibold text-ink">Keyboard Shortcuts</div>
                  <div>j / k — Navigate queue rows</div>
                  <div>/ — Focus table search</div>
                  <div>Ctrl+K — Command &amp; SQL palette</div>
                  <div>Ctrl+B — Toggle DuckDB Explorer</div>
                </div>
                <div className="my-1 border-t border-border-light" />
                <div className="px-3 py-1 text-[11px] font-mono text-moss">
                  Tonoplast Community v{versionLabel}
                </div>
              </div>
            )}
          </div>
        </nav>

        {/* Active Plant Selector */}
        {config?.desktop_mode && config.workspaces.length > 0 ? (
          <div className="flex items-center gap-1 pl-2 border-l border-white/15 min-w-0">
            <select
              aria-label="Active Plant Workspace"
              value={config.active_workspace_slug || 'default'}
              onChange={(e) => onSwitchWorkspace(e.target.value, false)}
              disabled={busy}
              className="h-7 rounded-sm border border-white/20 bg-white/10 px-2 text-xs font-semibold text-white max-w-[140px] focus:outline-none focus:border-emerald-300"
            >
              {config.workspaces.map((ws) => (
                <option key={ws.slug} value={ws.slug} className="bg-surface text-ink">
                  {ws.display_name}
                </option>
              ))}
            </select>
            <button
              type="button"
              onClick={() => setNewWsOpen((v) => !v)}
              title="Create new plant workspace"
              className="h-7 w-7 shrink-0 inline-flex items-center justify-center rounded-sm border border-white/20 bg-white/10 hover:bg-white/18 text-white/80 hover:text-white"
            >
              <FolderPlus className="h-3.5 w-3.5" />
            </button>
          </div>
        ) : (
          <span
            className="hidden sm:inline-block pl-2 border-l border-white/15 text-xs font-semibold text-white/90 truncate max-w-[155px]"
            title={workspaceLabel}
          >
            {workspaceLabel}
          </span>
        )}

        {newWsOpen && (
          <div className="absolute left-36 top-11 z-50 bg-surface border border-border shadow-xl rounded-sm p-2.5 flex items-center gap-1.5 text-ink">
            <input
              type="text"
              value={newWsName}
              onChange={(e) => setNewWsName(e.target.value)}
              placeholder="New plant workspace..."
              className="h-7 w-44 rounded-sm border border-border bg-ivory px-2 text-xs text-ink focus:outline-none focus:border-forest"
            />
            <button
              type="button"
              disabled={busy || !newWsName.trim()}
              onClick={async () => {
                const val = newWsName.trim();
                if (!val) return;
                await onSwitchWorkspace(val, true);
                setNewWsName('');
                setNewWsOpen(false);
              }}
              className="h-7 px-2.5 rounded-sm bg-forest text-white text-xs font-semibold hover:bg-canopy disabled:opacity-40"
            >
              Create
            </button>
          </div>
        )}
      </div>

      {/* Left-Center Drag Handle */}
      <div
        className="flex-1 min-w-4 h-full pywebview-drag-region"
        onDoubleClick={handleToggleMaximize}
        aria-hidden="true"
      />

      {/* Center: VS Code-style Command Center Pill */}
      <button
        type="button"
        onClick={onOpenPalette}
        className="h-7 w-40 sm:w-52 lg:w-64 shrink-0 px-2.5 rounded-sm border border-white/20 bg-white/10 hover:bg-white/16 hover:border-white/35 text-white/80 hover:text-white inline-flex items-center justify-between gap-2 text-xs transition-colors"
        title="Search SKUs, POs, DuckDB tables, or jump to view (Ctrl+K)"
      >
        <span className="inline-flex items-center gap-1.5 truncate">
          <Search className="h-3.5 w-3.5 text-emerald-300 shrink-0" />
          <span className="truncate">Search / SQL...</span>
        </span>
        <kbd className="hidden sm:inline rounded-xs border border-white/20 bg-black/25 px-1.5 py-0.5 font-mono text-[10px] text-white/80 shrink-0">
          Ctrl+K
        </kbd>
      </button>

      {/* Center-Right Drag Handle */}
      <div
        className="flex-1 min-w-4 h-full pywebview-drag-region"
        onDoubleClick={handleToggleMaximize}
        aria-hidden="true"
      />

      {/* Right: Primary Export + Refresh + Integrated Desktop Window Controls */}
      <div className="flex items-center gap-1.5 shrink-0">
        <button
          type="button"
          disabled={busy}
          onClick={onRefresh}
          className="h-7 w-7 inline-flex items-center justify-center rounded-sm border border-white/20 bg-white/10 hover:bg-white/18 text-white/85 hover:text-white disabled:opacity-50"
          title="Recompute DuckDB reconciliation views"
        >
          <RefreshCw className={`h-3.5 w-3.5 ${busy ? 'animate-spin' : ''}`} />
        </button>

        <a
          href="/api/v1/export/reconciliation"
          download="tonoplast_reconciliation_pack.xlsx"
          className="h-7 px-2.5 rounded-sm bg-forest hover:bg-sage border border-emerald-400/35 text-white text-xs font-semibold inline-flex items-center gap-1.5 whitespace-nowrap transition-colors"
          title="Export 6-sheet Excel reconciliation workbook"
        >
          <Download className="h-3.5 w-3.5" />
          <span className="hidden sm:inline">Export XLSX</span>
        </a>

        {updateInfo?.update_available && (
          <button
            type="button"
            disabled={busy}
            onClick={onApplyUpdate}
            className="h-7 px-2 rounded-sm bg-amber-500/25 border border-amber-300/50 text-amber-200 text-xs font-semibold inline-flex items-center gap-1 whitespace-nowrap hover:bg-amber-500/35"
            title={`Install v${updateInfo.latest_version}`}
          >
            <ArrowUpCircle className="h-3.5 w-3.5" />
            <span>v{updateInfo.latest_version}</span>
          </button>
        )}

        {/* Integrated Desktop Window Caption Controls (shown inside pywebview) */}
        {hasDesktopBridge && (
          <div className="flex items-center ml-0.5 pl-1 border-l border-white/15 h-11 -my-1">
            <button
              type="button"
              aria-label="Minimize window"
              onClick={() => window.pywebview?.api?.minimize?.()}
              className="h-10 w-10 inline-flex items-center justify-center text-white/85 hover:bg-white/14 hover:text-white transition-colors rounded-sm"
              title="Minimize"
            >
              <Minus className="h-3.5 w-3.5" />
            </button>
            <button
              type="button"
              aria-label={isMaximized ? 'Restore window' : 'Maximize window'}
              onClick={handleToggleMaximize}
              className="h-10 w-10 inline-flex items-center justify-center text-white/85 hover:bg-white/14 hover:text-white transition-colors rounded-sm"
              title={isMaximized ? 'Restore' : 'Maximize'}
            >
              {isMaximized ? <Copy className="h-3 w-3" /> : <Square className="h-3 w-3" />}
            </button>
            <button
              type="button"
              aria-label="Close window"
              onClick={() => window.pywebview?.api?.close?.()}
              className="h-10 w-10 inline-flex items-center justify-center text-white/85 hover:bg-[#C42B1C] hover:text-white transition-colors rounded-sm"
              title="Close"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
        )}
      </div>
    </header>
  );
}
