import { useEffect, useState } from 'react';
import { RotateCcw } from 'lucide-react';
import type { WorkspaceConfigDto } from '../lib/api';
import { api } from '../lib/api';
import { formatCurrency, safeNumber } from '../lib/format';

interface WaterfallRow {
  Stage: string;
  Amount: number;
  Type: string;
}

interface SimulatorTabProps {
  config: WorkspaceConfigDto | null;
}

export function SimulatorTab({ config }: SimulatorTabProps) {
  const [delayDays, setDelayDays] = useState(0);
  const [qaHoldPct, setQaHoldPct] = useState(0);
  const [surgeMult, setSurgeMult] = useState(1.0);
  const [simResult, setSimResult] = useState<{
    delta_net_exposure: number;
    delta_total_exposure: number;
    delta_min_hours_to_halt: number;
    min_hours_to_halt: number;
    waterfall: WaterfallRow[];
    exposure_summary: Record<string, unknown>;
  } | null>(null);
  const [loading, setLoading] = useState(false);

  const run = async (d: number, q: number, s: number) => {
    setLoading(true);
    try {
      const res = await api.simulate(d, q / 100.0, s);
      setSimResult(res);
    } catch {
      // keep existing state cleanly on transient error
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    run(delayDays, qaHoldPct, surgeMult);
  }, [delayDays, qaHoldPct, surgeMult]);

  const applyPreset = (d: number, q: number, s: number) => {
    setDelayDays(d);
    setQaHoldPct(q);
    setSurgeMult(s);
  };

  const stages = Array.isArray(simResult?.waterfall) ? simResult.waterfall : [];
  const maxAbs = Math.max(1, ...stages.map((item) => Math.abs(safeNumber(item.Amount))));

  return (
    <div className="flex-1 min-h-0 flex flex-col overflow-hidden">
      {/* Header Bar */}
      <div className="h-10 shrink-0 border-b border-border bg-surface-muted px-3 flex items-center justify-between">
        <div className="flex items-center gap-2">
          <span className="text-xs font-bold text-ink">What-If Disruption Planner</span>
          <span className="text-[11px] font-mono text-moss hidden sm:inline">
            Non-destructive DuckDB sensitivity engine
          </span>
        </div>
        <button
          type="button"
          onClick={() => applyPreset(0, 0, 1.0)}
          className="h-7 px-2.5 rounded-sm border border-border bg-surface hover:border-forest text-[11px] font-semibold text-ink inline-flex items-center gap-1"
        >
          <RotateCcw className="h-3 w-3" />
          Reset Baseline
        </button>
      </div>

      {/* Split Scenario Workbench */}
      <div className="flex-1 min-h-0 flex flex-col md:flex-row overflow-hidden">
        {/* Left Controls Rail */}
        <aside className="w-full md:w-72 shrink-0 border-b md:border-b-0 md:border-r border-border bg-ivory p-3 space-y-4 overflow-y-auto wb-scroll">
          <div>
            <div className="text-[10.5px] font-bold uppercase tracking-wider text-moss mb-2">Disruption Presets</div>
            <div className="grid grid-cols-2 gap-1.5">
              <button
                type="button"
                onClick={() => applyPreset(0, 0, 1.0)}
                className="px-2 py-1.5 rounded-sm border border-border bg-surface text-[11px] font-semibold text-ink hover:border-forest text-left"
              >
                Baseline Schedule
              </button>
              <button
                type="button"
                onClick={() => applyPreset(3, 5, 1.0)}
                className="px-2 py-1.5 rounded-sm border border-border bg-surface text-[11px] font-semibold text-ink hover:border-forest text-left"
              >
                +3d Transit Delay
              </button>
              <button
                type="button"
                onClick={() => applyPreset(1, 35, 1.0)}
                className="px-2 py-1.5 rounded-sm border border-border bg-surface text-[11px] font-semibold text-ink hover:border-forest text-left"
              >
                35% QA Hold
              </button>
              <button
                type="button"
                onClick={() => applyPreset(2, 15, 1.35)}
                className="px-2 py-1.5 rounded-sm border border-border bg-surface text-[11px] font-semibold text-ink hover:border-forest text-left"
              >
                1.35x Surge
              </button>
            </div>
          </div>

          <div className="border-t border-border-light pt-3 space-y-3">
            <div className="text-[10.5px] font-bold uppercase tracking-wider text-moss">Parameters</div>

            <label className="block space-y-1 text-xs">
              <div className="flex justify-between font-medium">
                <span className="text-ink">Inbound Transit Delay</span>
                <span className="font-mono font-bold text-forest">{delayDays} day(s)</span>
              </div>
              <input
                type="range"
                min={0}
                max={14}
                step={1}
                value={delayDays}
                onChange={(e) => setDelayDays(Number(e.target.value))}
                className="w-full accent-[#245D43]"
              />
            </label>

            <label className="block space-y-1 text-xs">
              <div className="flex justify-between font-medium">
                <span className="text-ink">Incoming QA Hold Rate</span>
                <span className="font-mono font-bold text-forest">{qaHoldPct}%</span>
              </div>
              <input
                type="range"
                min={0}
                max={60}
                step={5}
                value={qaHoldPct}
                onChange={(e) => setQaHoldPct(Number(e.target.value))}
                className="w-full accent-[#245D43]"
              />
            </label>

            <label className="block space-y-1 text-xs">
              <div className="flex justify-between font-medium">
                <span className="text-ink">Demand Multiplier</span>
                <span className="font-mono font-bold text-forest">{surgeMult.toFixed(2)}x</span>
              </div>
              <input
                type="range"
                min={0.8}
                max={1.6}
                step={0.05}
                value={surgeMult}
                onChange={(e) => setSurgeMult(Number(e.target.value))}
                className="w-full accent-[#245D43]"
              />
            </label>
          </div>
        </aside>

        {/* Right Waterfall & Impact Grid */}
        <div className="flex-1 min-w-0 flex flex-col overflow-hidden bg-surface">
          {simResult && (
            <>
              <div className="shrink-0 border-b border-border bg-ivory px-4 py-2.5 flex flex-wrap items-center divide-x divide-border text-xs">
                <div className="pr-4">
                  <span className="text-[10px] uppercase tracking-wider text-moss block">Simulated Net Exposure</span>
                  <div className="flex items-baseline gap-2">
                    <span className="text-base font-mono font-bold text-ink tabular-nums">
                      {formatCurrency(simResult.exposure_summary.net_exposure, config || undefined)}
                    </span>
                    <span className={`font-mono text-[11px] ${simResult.delta_net_exposure > 0 ? 'text-danger' : 'text-forest'}`}>
                      ({simResult.delta_net_exposure >= 0 ? '+' : ''}
                      {formatCurrency(simResult.delta_net_exposure, config || undefined)})
                    </span>
                  </div>
                </div>
                <div className="px-4">
                  <span className="text-[10px] uppercase tracking-wider text-moss block">Total Stoppage Risk</span>
                  <div className="flex items-baseline gap-2">
                    <span className="text-base font-mono font-bold text-ink tabular-nums">
                      {formatCurrency(simResult.exposure_summary.total_stoppage_exposure, config || undefined)}
                    </span>
                    <span className={`font-mono text-[11px] ${simResult.delta_total_exposure > 0 ? 'text-danger' : 'text-forest'}`}>
                      ({simResult.delta_total_exposure >= 0 ? '+' : ''}
                      {formatCurrency(simResult.delta_total_exposure, config || undefined)})
                    </span>
                  </div>
                </div>
                <div className="pl-4">
                  <span className="text-[10px] uppercase tracking-wider text-moss block">Min Line Coverage</span>
                  <div className="flex items-baseline gap-2">
                    <span className="text-base font-mono font-bold text-ink tabular-nums">
                      {safeNumber(simResult.min_hours_to_halt, 48).toFixed(1)}h
                    </span>
                    <span className="font-mono text-[11px] text-moss">
                      {loading ? 'Recalculating...' : `Shift ${safeNumber(simResult.delta_min_hours_to_halt).toFixed(1)}h`}
                    </span>
                  </div>
                </div>
              </div>

              <div className="flex-1 overflow-auto wb-scroll">
                <table className="w-full border-collapse text-left text-xs">
                  <thead className="sticky top-0 bg-surface-muted border-b border-border text-[10.5px] uppercase tracking-wider text-moss">
                    <tr>
                      <th className="px-3 py-1.5 border-r border-border-light font-semibold">Attribution Stage</th>
                      <th className="px-3 py-1.5 border-r border-border-light font-semibold">Magnitude</th>
                      <th className="px-3 py-1.5 text-right font-semibold">Exposure Impact</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border-light">
                    {stages.map((item, idx) => {
                      const val = safeNumber(item.Amount);
                      const pct = Math.min(100, (Math.abs(val) / maxAbs) * 100);
                      const isIncrease = val > 0 && idx > 0 && item.Type !== 'total';
                      return (
                        <tr key={`${item.Stage}-${idx}`} className={idx % 2 === 1 ? 'bg-ivory/50' : ''}>
                          <td className="px-3 py-2 border-r border-border-light font-medium text-ink w-64">
                            {item.Stage}
                          </td>
                          <td className="px-3 py-2 border-r border-border-light">
                            <div className="h-3 w-full bg-surface-muted rounded-xs overflow-hidden">
                              <div
                                className={`h-full transition-all ${isIncrease ? 'bg-danger' : 'bg-forest'}`}
                                style={{ width: `${Math.max(2, pct)}%` }}
                              />
                            </div>
                          </td>
                          <td className="px-3 py-2 text-right font-mono font-semibold tabular-nums text-ink w-40">
                            {formatCurrency(val, config || undefined)}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
