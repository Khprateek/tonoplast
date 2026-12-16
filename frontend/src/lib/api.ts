export interface WorkspaceOption {
  slug: string;
  display_name: string;
  raw_dir: string;
  db_path: string;
}

export interface WorkspaceConfigDto {
  facility_name: string;
  planner_role: string;
  currency_code: string;
  currency_symbol: string;
  timezone: string;
  number_format: string;
  planning_horizon_hours: number;
  demo_mode: boolean;
  db_path: string;
  schema: string;
  desktop_mode: boolean;
  app_version?: string;
  active_workspace_slug: string | null;
  workspaces: WorkspaceOption[];
}

export interface DesktopUpdateCheckDto {
  status: 'ok' | 'offline';
  current_version: string;
  latest_version: string;
  update_available: boolean;
  asset_name?: string | null;
  download_url?: string | null;
  release_url?: string;
  message?: string;
}

export interface DesktopUpdateApplyDto {
  status: string;
  current_version: string;
  latest_version: string;
  asset_name?: string;
  sha256_verified: boolean;
}

export interface SummaryDto {
  engine_mode: string;
  compute_source: string;
  query_latency_ms: number;
  exposure_summary: Record<string, unknown>;
  workspace_metrics?: {
    total_production_lines?: number;
    critical_shortage_lines?: number;
    phantom_inventory_units?: number;
    phantom_inventory_value?: number;
  };
  ap_summary: Record<string, unknown>;
  telemetry: {
    connected?: boolean;
    latency_ms?: number;
    table_row_counts?: Record<string, number>;
  };
}

export interface TableSchemaMeta {
  table_name: string;
  description: string;
  required_columns: string[];
  optional_columns: string[];
  all_columns: string[];
}

export interface PreviewIngestResponse {
  table_name: string;
  filename: string;
  sheet_names: string[];
  selected_sheet: string | null;
  row_count: number;
  raw_columns: string[];
  required_columns: string[];
  optional_columns: string[];
  suggested_mapping: Record<string, string>;
  sample_values: Record<string, string>;
  sample_rows: Record<string, unknown>[];
  is_valid: boolean;
  mapped_columns: Record<string, string>;
  missing_required: string[];
  warnings: string[];
  stock_bucket_mode: string;
  date_format: string;
}

async function requestJson<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, init);
  if (!res.ok) {
    let message = `HTTP ${res.status}`;
    try {
      const payload = await res.json();
      if (typeof payload?.detail === 'string') {
        message = payload.detail;
      } else if (payload?.detail?.message) {
        const missing = Array.isArray(payload.detail.missing_required)
          ? ` (${payload.detail.missing_required.join(', ')})`
          : '';
        message = `${payload.detail.message}${missing}`;
      }
    } catch {
      // keep HTTP code fallback
    }
    throw new Error(message);
  }
  return (await res.json()) as T;
}

export const api = {
  getWorkspaceConfig: () => requestJson<WorkspaceConfigDto>('/api/v1/workspace/config'),
  switchWorkspace: (workspace: string, create = false) =>
    requestJson<{ status: string; slug: string }>('/api/v1/workspace/switch', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ workspace, create }),
    }),
  getSummary: () => requestJson<SummaryDto>('/api/v1/summary'),
  getTriage: (limit = 1000) => requestJson<{ count: number; items: Record<string, unknown>[] }>(`/api/v1/triage?limit=${limit}`),
  getInventory: () => requestJson<{ count: number; items: Record<string, unknown>[] }>('/api/v1/inventory'),
  getStarvation: () => requestJson<{ count: number; items: Record<string, unknown>[] }>('/api/v1/starvation'),
  getApDiscrepancies: (limit = 1000) =>
    requestJson<{ count: number; summary: Record<string, unknown>; items: Record<string, unknown>[] }>(
      `/api/v1/ap-discrepancies?limit=${limit}`,
    ),
  getAudit: () => requestJson<{ chain_valid: boolean; count: number; entries: Record<string, unknown>[] }>('/api/v1/audit'),
  getSchemas: () =>
    requestJson<{ schema: string; stock_bucket_modes: Record<string, string>; tables: TableSchemaMeta[]; views: string[] }>(
      '/api/v1/schemas',
    ),
  runSql: (query: string, limit = 250) =>
    requestJson<{ count: number; columns: string[]; rows: Record<string, unknown>[] }>('/api/v1/sql/query', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ query, limit }),
    }),
  simulate: (transit_delay_days: number, quarantine_defect_pct: number, demand_surge_multiplier: number) =>
    requestJson<{
      simulation_parameters: Record<string, number>;
      delta_net_exposure: number;
      delta_total_exposure: number;
      delta_min_hours_to_halt: number;
      min_hours_to_halt: number;
      waterfall: Array<{ Stage: string; Amount: number; Type: string }>;
      exposure_summary: Record<string, unknown>;
    }>('/api/v1/simulate', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ transit_delay_days, quarantine_defect_pct, demand_surge_multiplier }),
    }),
  approveOverride: (payload: {
    asn_line_id: string;
    resolved_part_num: string;
    normalized_qty: number;
    normalized_uom: string;
    normalized_eta_date: string;
    action: string;
    user: string;
  }) =>
    requestJson<{ status: string; latency_ms: number }>('/api/v1/overrides', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  revertOverride: (asnLineId: string) =>
    requestJson<{ status: string; latency_ms: number }>(`/api/v1/overrides/${encodeURIComponent(asnLineId)}`, {
      method: 'DELETE',
    }),
  resetOverrides: () => requestJson<{ status: string }>('/api/v1/overrides/reset', { method: 'POST' }),
  loadDemo: () => requestJson<{ status: string }>('/api/v1/workspace/load-demo', { method: 'POST' }),
  clearWorkspace: () => requestJson<{ status: string }>('/api/v1/workspace/clear', { method: 'POST' }),
  checkDesktopUpdate: () => requestJson<DesktopUpdateCheckDto>('/api/v1/desktop/update-check'),
  applyDesktopUpdate: () => requestJson<DesktopUpdateApplyDto>('/api/v1/desktop/update-apply', { method: 'POST' }),
  previewIngest: (tableName: string, formData: FormData) =>
    requestJson<PreviewIngestResponse>(`/api/v1/ingest/${encodeURIComponent(tableName)}/preview`, {
      method: 'POST',
      body: formData,
    }),
  commitIngest: (tableName: string, formData: FormData) =>
    requestJson<{ status: string; rows_loaded: number; warnings: string[]; table_name: string }>(
      `/api/v1/ingest/${encodeURIComponent(tableName)}`,
      {
        method: 'POST',
        body: formData,
      },
    ),
};
