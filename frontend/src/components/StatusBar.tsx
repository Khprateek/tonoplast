import { ShieldCheck, ShieldAlert } from 'lucide-react';
import type { SummaryDto, WorkspaceConfigDto } from '../lib/api';

interface StatusBarProps {
  config: WorkspaceConfigDto | null;
  summary: SummaryDto | null;
  auditCount: number;
  chainValid: boolean;
}

export function StatusBar({ config, summary, auditCount, chainValid }: StatusBarProps) {
  const counts = summary?.telemetry?.table_row_counts || {};
  const totalAsns = counts.ASN_LINES_RAW ?? 0;
  const totalPos = counts.PURCHASE_ORDER_LINES ?? 0;
  const totalInv = counts.SUPPLIER_INVOICES ?? 0;
  const queryMs = summary?.query_latency_ms ?? summary?.telemetry?.latency_ms ?? 0;
  const dbRaw = config ? config.db_path || ':memory:' : null;
  const dbDisplay =
    dbRaw === null ? 'Connecting...' : dbRaw === ':memory:' ? ':memory:' : dbRaw.split(/[/\\]/).pop() || dbRaw;
  const connected = summary?.telemetry?.connected !== false;

  return (
    <footer className="h-7 shrink-0 bg-canopy-dark text-white/85 border-t border-black/30 px-2.5 flex items-center justify-between text-xs font-mono select-none">
      <div className="flex items-center gap-3 min-w-0">
        <span className="inline-flex items-center gap-1.5">
          <span className={`h-2 w-2 rounded-full ${connected ? 'bg-emerald-400' : 'bg-amber-400'}`} />
          <span>{connected ? 'DuckDB Ready' : 'Offline'}</span>
        </span>
        <span className="text-white/40">|</span>
        <span className="truncate max-w-[160px]" title={dbRaw || ''}>
          {dbDisplay}
        </span>
        <span className="hidden sm:inline text-white/40">|</span>
        <span className="hidden sm:inline tabular-nums">{queryMs.toFixed(1)} ms</span>
        <span className="hidden md:inline text-white/40">|</span>
        <span className="hidden md:inline tabular-nums text-white/70">
          {totalAsns.toLocaleString()} ASNs &bull; {totalPos.toLocaleString()} POs &bull; {totalInv.toLocaleString()} Inv
        </span>
      </div>

      <div className="flex items-center gap-3 shrink-0">
        <span className="hidden xl:inline text-white/55">
          j/k Navigate &bull; / Search &bull; Ctrl+B Explorer &bull; Ctrl+K Command
        </span>
        <span className="hidden xl:inline text-white/40">|</span>
        <span className="hidden sm:inline text-white/70">
          {config?.currency_code || 'INR'} ({config?.currency_symbol || 'Rs'}) &bull; {config?.timezone || 'UTC'}
        </span>
        <span className="hidden sm:inline text-white/40">|</span>
        <span className={`inline-flex items-center gap-1 ${chainValid ? 'text-emerald-300' : 'text-rose-300'}`}>
          {chainValid ? <ShieldCheck className="h-3 w-3" /> : <ShieldAlert className="h-3 w-3" />}
          <span>SHA-256 ({auditCount})</span>
        </span>
        <span className="text-white/40">|</span>
        <span className="text-white/80">v{config?.app_version || '0.3.7'}</span>
      </div>
    </footer>
  );
}
