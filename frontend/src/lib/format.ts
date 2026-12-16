export interface CurrencyConfig {
  currency_code?: string;
  currency_symbol?: string;
  number_format?: string;
}

export function safeNumber(value: unknown, fallback = 0): number {
  if (typeof value === 'number' && Number.isFinite(value)) return value;
  if (typeof value === 'string') {
    const parsed = Number(value.replace(/,/g, '').trim());
    return Number.isFinite(parsed) ? parsed : fallback;
  }
  return fallback;
}

export function formatCurrency(amount: unknown, ws?: CurrencyConfig): string {
  const num = safeNumber(amount, 0);
  const symbol = (ws?.currency_symbol || 'Rs').trim() || 'Rs';
  const code = (ws?.currency_code || 'INR').trim().toUpperCase();
  const fmt = (ws?.number_format || 'auto').trim().toLowerCase();
  const space = symbol.length > 1 ? ' ' : '';
  const sign = num < 0 ? '-' : '';
  const abs = Math.abs(num);

  const useIndian = fmt === 'indian' || (fmt === 'auto' && code === 'INR');
  if (useIndian) {
    if (abs >= 1e7) return `${sign}${symbol}${space}${(abs / 1e7).toFixed(2)} Cr`;
    if (abs >= 1e5) return `${sign}${symbol}${space}${(abs / 1e5).toFixed(2)} L`;
    return `${sign}${symbol}${space}${Math.round(abs).toLocaleString('en-IN')}`;
  }

  if (abs >= 1e9) return `${sign}${symbol}${space}${(abs / 1e9).toFixed(2)} B`;
  if (abs >= 1e6) return `${sign}${symbol}${space}${(abs / 1e6).toFixed(2)} M`;
  return `${sign}${symbol}${space}${Math.round(abs).toLocaleString('en-US')}`;
}

export function downloadCsv(filename: string, rows: Record<string, unknown>[]): void {
  if (!rows.length) return;
  const headers = Object.keys(rows[0]);
  const escape = (val: unknown) => {
    const str = val === null || val === undefined ? '' : String(val);
    return /[",\n\r]/.test(str) ? `"${str.replace(/"/g, '""')}"` : str;
  };
  const lines = [headers.join(','), ...rows.map((r) => headers.map((h) => escape(r[h])).join(','))];
  const blob = new Blob([lines.join('\n')], { type: 'text/csv;charset=utf-8;' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(url);
}
