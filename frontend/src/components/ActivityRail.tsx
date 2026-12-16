import {
  AlertTriangle,
  BookOpen,
  FileCheck2,
  GitBranch,
  PanelLeftClose,
  PanelLeftOpen,
  SlidersHorizontal,
  Terminal,
  Upload,
} from 'lucide-react';
import type { WorkbenchViewId } from './TopCommandBar';

interface ActivityRailProps {
  activeView: WorkbenchViewId;
  explorerOpen: boolean;
  actionRequiredCount: number;
  apFlaggedCount: number;
  onSelectView: (view: WorkbenchViewId) => void;
  onToggleExplorer: () => void;
}

const RAIL_ITEMS: Array<{
  id: WorkbenchViewId;
  label: string;
  shortLabel: string;
  icon: typeof AlertTriangle;
}> = [
  { id: 'triage', label: 'Dispatch Exception Queue', shortLabel: 'Queue', icon: AlertTriangle },
  { id: 'ap', label: '3-Way AP Cash Defense', shortLabel: '3-Way AP', icon: FileCheck2 },
  { id: 'inventory', label: 'Inventory & BOM Tree', shortLabel: 'BOM/ATP', icon: GitBranch },
  { id: 'simulate', label: 'What-If Disruption Planner', shortLabel: 'What-If', icon: SlidersHorizontal },
  { id: 'import', label: 'Import & Column Mapper', shortLabel: 'Import', icon: Upload },
  { id: 'audit', label: 'DuckDB SQL & Audit Ledger', shortLabel: 'SQL/Audit', icon: Terminal },
];

export function ActivityRail({
  activeView,
  explorerOpen,
  actionRequiredCount,
  apFlaggedCount,
  onSelectView,
  onToggleExplorer,
}: ActivityRailProps) {
  return (
    <nav
      aria-label="Workbench Modules"
      className="w-15 shrink-0 bg-canopy text-white flex flex-col justify-between border-r border-canopy-dark select-none"
    >
      <div className="flex flex-col items-center py-1.5 gap-1">
        {RAIL_ITEMS.map((item) => {
          const Icon = item.icon;
          const active = activeView === item.id;
          const badge =
            item.id === 'triage' && actionRequiredCount > 0
              ? actionRequiredCount
              : item.id === 'ap' && apFlaggedCount > 0
                ? apFlaggedCount
                : 0;

          return (
            <button
              key={item.id}
              type="button"
              onClick={() => onSelectView(item.id)}
              title={item.label}
              className={`relative w-13 py-1.5 rounded-sm flex flex-col items-center justify-center gap-0.5 transition-colors ${
                active
                  ? 'bg-white/12 text-white before:absolute before:left-0 before:top-1 before:bottom-1 before:w-0.5 before:bg-sage-soft'
                  : 'text-white/65 hover:text-white hover:bg-white/6'
              }`}
            >
              <Icon className="h-4 w-4" />
              <span className="text-[10px] font-medium tracking-tight leading-none px-0.5">{item.shortLabel}</span>
              {badge > 0 && (
                <span className="absolute top-0.5 right-0.5 min-w-[15px] h-[15px] px-0.5 rounded-full bg-danger text-[10px] font-bold text-white flex items-center justify-center tabular-nums">
                  {badge > 99 ? '99+' : badge}
                </span>
              )}
            </button>
          );
        })}
      </div>

      <div className="flex flex-col items-center py-2 gap-1 border-t border-white/10">
        <button
          type="button"
          onClick={onToggleExplorer}
          title={explorerOpen ? 'Collapse Schema Explorer' : 'Expand Schema Explorer'}
          className="w-9 h-8 rounded-sm inline-flex items-center justify-center text-white/70 hover:text-white hover:bg-white/10"
        >
          {explorerOpen ? <PanelLeftClose className="h-4 w-4" /> : <PanelLeftOpen className="h-4 w-4" />}
        </button>
        <a
          href="/docs"
          target="_blank"
          rel="noreferrer"
          title="Open FastAPI OpenAPI / REST Docs"
          className="w-9 h-8 rounded-sm inline-flex items-center justify-center text-white/70 hover:text-white hover:bg-white/10"
        >
          <BookOpen className="h-4 w-4" />
        </a>
      </div>
    </nav>
  );
}
