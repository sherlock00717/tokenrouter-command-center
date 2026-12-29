import type { CSSProperties } from "react";
import type { RangeMinutes } from "./types";
import { compactNumber, formatMs } from "./utils";

/** Shared chart palette — mirrors the CSS variables in src/index.css. */
export const CHART_COLORS = {
  cyan: "#22d3ee",
  cyanSoft: "#67e8f9",
  emerald: "#34d399",
  emeraldDeep: "#10b981",
  amber: "#fbbf24",
  rose: "#fb7185",
  roseDeep: "#f43f5e",
  violet: "#a78bfa",
  violetDeep: "#8b5cf6",
  sky: "#38bdf8",
  slate: "#64748b",
  axis: "#7f8ea6",
  grid: "rgba(148, 163, 184, 0.09)",
  cursor: "rgba(34, 211, 238, 0.35)",
  tooltipBg: "rgba(7, 11, 20, 0.96)",
  tooltipBorder: "rgba(148, 163, 184, 0.2)",
} as const;

/** Ordered palette for multi-series charts. */
export const SERIES_COLORS = [
  CHART_COLORS.cyan,
  CHART_COLORS.violet,
  CHART_COLORS.emerald,
  CHART_COLORS.amber,
  CHART_COLORS.rose,
  CHART_COLORS.sky,
] as const;

export type TimeRangeValue = RangeMinutes;

export interface TimeRangeOption {
  value: TimeRangeValue;
  /** Compact label for segmented controls, e.g. "5m". */
  label: string;
  /** Human name, e.g. "Last 5 minutes". */
  name: string;
}

export const TIME_RANGES: readonly TimeRangeOption[] = [
  { value: 5, label: "5m", name: "Last 5 minutes" },
  { value: 15, label: "15m", name: "Last 15 minutes" },
  { value: 60, label: "1h", name: "Last hour" },
  { value: 1440, label: "24h", name: "Last 24 hours" },
  { value: 10080, label: "7d", name: "Last 7 days" },
  { value: 43200, label: "30d", name: "Last 30 days" },
] as const;

export const RANGE_LABELS: Record<number, string> = {
  5: "Last 5 minutes",
  15: "Last 15 minutes",
  60: "Last hour",
  1440: "Last 24 hours",
  10080: "Last 7 days",
  43200: "Last 30 days",
};

export const RANGE_SHORT_LABELS: Record<number, string> = {
  5: "5m",
  15: "15m",
  60: "1h",
  1440: "24h",
  10080: "7d",
  43200: "30d",
};

/** Expected SERVER bucket width (seconds) per range; prefer `bucket_seconds` from the API when available. */
export const BUCKET_SECONDS_BY_RANGE: Record<number, number> = {
  5: 5,
  15: 15,
  60: 60,
  1440: 900,
  10080: 7200,
  43200: 21600,
};

export function rangeLabel(minutes: number): string {
  return RANGE_LABELS[minutes] ?? `Last ${minutes} minutes`;
}

export function rangeShortLabel(minutes: number): string {
  return RANGE_SHORT_LABELS[minutes] ?? `${minutes}m`;
}

export function bucketSecondsForRange(minutes: number): number {
  return BUCKET_SECONDS_BY_RANGE[minutes] ?? Math.max(1, Math.round((minutes * 60) / 90));
}

export function bucketLabel(seconds: number): string {
  if (seconds < 60) return `${seconds}s`;
  if (seconds < 3600) return `${Math.round(seconds / 60)}m`;
  if (seconds < 86400) return `${Math.round(seconds / 3600)}h`;
  return `${Math.round(seconds / 86400)}d`;
}

/** Convert a hex color + alpha to an rgba() string for gradients and fills. */
export function withAlpha(hex: string, alpha: number): string {
  const normalized = hex.replace("#", "");
  const full =
    normalized.length === 3
      ? normalized
          .split("")
          .map((c) => c + c)
          .join("")
      : normalized;
  const value = Number.parseInt(full, 16);
  if (Number.isNaN(value) || full.length !== 6) return hex;
  const r = (value >> 16) & 255;
  const g = (value >> 8) & 255;
  const b = value & 255;
  return `rgba(${r}, ${g}, ${b}, ${alpha})`;
}

const pad = (n: number) => String(n).padStart(2, "0");

function toDate(tsSeconds: number): Date {
  return new Date(tsSeconds * 1000);
}

/** Axis tick label for a bucket timestamp (epoch seconds). */
export function formatChartTime(tsSeconds: number, rangeMinutes: number): string {
  if (!Number.isFinite(tsSeconds)) return "";
  const date = toDate(tsSeconds);
  const month = date.toLocaleString("en-US", { month: "short" });
  if (rangeMinutes <= 5) {
    return `${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`;
  }
  if (rangeMinutes <= 60) {
    return `${pad(date.getHours())}:${pad(date.getMinutes())}`;
  }
  if (rangeMinutes <= 1440) {
    return `${pad(date.getHours())}:${pad(date.getMinutes())}`;
  }
  if (rangeMinutes <= 10080) {
    return `${month} ${date.getDate()}`;
  }
  return `${month} ${date.getDate()}`;
}

/** Richer timestamp for tooltip headers. */
export function formatChartTooltipTime(
  tsSeconds: number,
  rangeMinutes: number,
): string {
  if (!Number.isFinite(tsSeconds)) return "";
  const date = toDate(tsSeconds);
  const month = date.toLocaleString("en-US", { month: "short" });
  const day = date.getDate();
  const year = date.getFullYear();
  const time = `${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`;
  if (rangeMinutes <= 60) return `${time}`;
  if (rangeMinutes <= 1440) return `${month} ${day}, ${time}`;
  return `${month} ${day}, ${year} ${time}`;
}

/**
 * Evenly-spaced tick timestamps for an XAxis. Recharts' auto ticks can crowd
 * on 60–120 bucket series; pass these to `ticks` and use `formatChartTime`.
 */
export function timeAxisTicks(
  points: ReadonlyArray<{ ts: number }>,
  maxTicks = 6,
): number[] {
  if (points.length === 0) return [];
  if (points.length <= maxTicks) return points.map((p) => p.ts);
  const ticks: number[] = [];
  const step = (points.length - 1) / (maxTicks - 1);
  for (let i = 0; i < maxTicks; i += 1) {
    ticks.push(points[Math.round(i * step)].ts);
  }
  return Array.from(new Set(ticks));
}

/** Compact Y-axis tick formatter for counts. */
export function formatCountTick(value: number): string {
  return compactNumber(value, 1);
}

/** Compact Y-axis tick formatter for tokens. */
export function formatTokenTick(value: number): string {
  return compactNumber(value, 1);
}

/** Y-axis tick formatter for latency in milliseconds. */
export function formatLatencyTick(value: number): string {
  return formatMs(value, 1);
}

/** Y-axis tick formatter for rates (req/min, tok/min). */
export function formatRateTick(value: number): string {
  return compactNumber(value, 1);
}

/** Shared Recharts axis styling (spread onto XAxis / YAxis). */
export const chartAxisProps = {
  stroke: "transparent",
  tickLine: false,
  axisLine: false,
  tick: { fill: CHART_COLORS.axis, fontSize: 10.5 },
  tickMargin: 10,
} as const;

/** Shared Recharts grid styling. */
export const chartGridProps = {
  stroke: CHART_COLORS.grid,
  strokeDasharray: "3 6",
  vertical: false,
} as const;

/** Recommended margins for the standard 260px chart cards. */
export const chartMargin = { top: 8, right: 10, left: -6, bottom: 0 } as const;

/** Recharts `contentStyle` for dark tooltips. */
export const tooltipContentStyle: CSSProperties = {
  background: CHART_COLORS.tooltipBg,
  border: `1px solid ${CHART_COLORS.tooltipBorder}`,
  borderRadius: "0.75rem",
  boxShadow: "0 18px 40px -12px rgba(0, 0, 0, 0.8)",
  padding: "0.6rem 0.75rem",
  backdropFilter: "blur(12px)",
  color: "hsl(213 31% 93%)",
  fontSize: "12px",
};

/** Recharts `wrapperStyle` so tooltips sit above chart cards. */
export const tooltipWrapperStyle: CSSProperties = {
  outline: "none",
  zIndex: 30,
};

/** Recharts `labelStyle` for dark tooltips. */
export const tooltipLabelStyle: CSSProperties = {
  color: "hsl(217 16% 68%)",
  fontSize: "10.5px",
  fontFamily: '"JetBrains Mono Variable", ui-monospace, monospace',
  marginBottom: "4px",
};

/** Recharts `itemStyle` for dark tooltips. */
export const tooltipItemStyle: CSSProperties = {
  fontSize: "12px",
  padding: "1px 0",
};

/** Common CartesianGrid props used by Overview charts. */
export const chartAnimationProps = { isAnimationActive: false } as const;

/** Build an SVG gradient id that is safe across multiple charts. */
export function areaGradientId(name: string): string {
  return `chart-gradient-${name.replace(/[^a-zA-Z0-9-_]/g, "")}`;
}
