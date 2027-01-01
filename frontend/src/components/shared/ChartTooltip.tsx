import { formatChartTooltipTime } from "@/lib/chart";
import { cn, formatNumber } from "@/lib/utils";

/** Shape of a Recharts tooltip payload entry (loosely typed for v2 compatibility). */
export interface ChartTooltipPayloadItem {
  name?: string | number;
  value?: number | string | Array<number | string> | null;
  dataKey?: string | number;
  color?: string;
  fill?: string;
  stroke?: string;
  payload?: Record<string, unknown>;
}

export interface ChartTooltipSeriesConfig {
  /** dataKey used in the chart (e.g. "requests", "successful"). */
  key: string;
  /** Display name, e.g. "Requests". */
  name: string;
  /** Marker color; usually CHART_COLORS.*. */
  color: string;
  /** Custom value formatter; defaults to `valueFormatter` then formatNumber. */
  format?: (value: number) => string;
}

export interface ChartTooltipProps {
  /* Injected by Recharts when passed as `content={<ChartTooltip ... />}`. */
  active?: boolean;
  payload?: ReadonlyArray<ChartTooltipPayloadItem>;
  label?: string | number | null;
  /** Range in minutes; numeric labels are formatted as friendly timestamps. */
  rangeMinutes?: number;
  /** Explicit series order/names/colors/formatters. */
  series?: ReadonlyArray<ChartTooltipSeriesConfig>;
  /** Fallback value formatter `(value, name, dataKey)` when series has no `format`. */
  valueFormatter?: (value: number, name: string, key: string) => string;
  /** Override the header text entirely. */
  labelFormatter?: (label: number | string) => string;
  /** Append a sum row across numeric series. */
  showTotal?: boolean;
  totalLabel?: string;
  className?: string;
}

function toNumber(value: ChartTooltipPayloadItem["value"]): number | null {
  if (typeof value === "number" && Number.isFinite(value)) return value;
  if (typeof value === "string" && value.trim() !== "" && Number.isFinite(Number(value))) {
    return Number(value);
  }
  return null;
}

/**
 * Dark glass tooltip for Recharts. Pass as `content`:
 *
 * ```tsx
 * <Tooltip
 *   cursor={{ stroke: CHART_COLORS.cursor, strokeDasharray: "3 4" }}
 *   wrapperStyle={tooltipWrapperStyle}
 *   content={
 *     <ChartTooltip
 *       rangeMinutes={range}
 *       series={[
 *         { key: "requests", name: "Requests", color: CHART_COLORS.cyan },
 *         { key: "failed", name: "Failed", color: CHART_COLORS.rose },
 *       ]}
 *     />
 *   }
 * />
 * ```
 */
export function ChartTooltip({
  active,
  payload,
  label,
  rangeMinutes,
  series,
  valueFormatter,
  labelFormatter,
  showTotal = false,
  totalLabel = "Total",
  className,
}: ChartTooltipProps) {
  if (!active || !payload || payload.length === 0) return null;

  interface Row {
    key: string;
    name: string;
    color: string;
    value: number;
    text: string;
  }

  const rows: Row[] = [];
  if (series && series.length > 0) {
    for (const config of series) {
      const item = payload.find(
        (entry) => String(entry.dataKey ?? entry.name ?? "") === config.key,
      );
      if (!item) continue;
      const numeric = toNumber(item.value);
      if (numeric === null) continue;
      const text =
        config.format?.(numeric) ??
        valueFormatter?.(numeric, config.name, config.key) ??
        formatNumber(numeric);
      rows.push({ key: config.key, name: config.name, color: config.color, value: numeric, text });
    }
  } else {
    for (const item of payload) {
      const numeric = toNumber(item.value);
      if (numeric === null) continue;
      const key = String(item.dataKey ?? item.name ?? rows.length);
      const name = String(item.name ?? key);
      const color =
        (typeof item.color === "string" && item.color) ||
        (typeof item.stroke === "string" && item.stroke) ||
        (typeof item.fill === "string" && item.fill) ||
        "#ec4899";
      const text = valueFormatter?.(numeric, name, key) ?? formatNumber(numeric);
      rows.push({ key, name, color, value: numeric, text });
    }
  }

  if (rows.length === 0) return null;

  let header: string | null = null;
  if (labelFormatter && label !== undefined && label !== null) {
    header = labelFormatter(label);
  } else if (typeof label === "number") {
    header =
      rangeMinutes !== undefined
        ? formatChartTooltipTime(label, rangeMinutes)
        : formatNumber(label, { maximumFractionDigits: 0 });
  } else if (typeof label === "string" && label.trim() !== "") {
    header = label;
  }

  const total = showTotal ? rows.reduce((sum, row) => sum + row.value, 0) : null;

  return (
    <div
      className={cn(
        "pointer-events-none min-w-[168px] rounded-xl border border-white/[0.1] bg-[#0a0c12]/95 px-3 py-2.5 text-xs shadow-[0_20px_50px_-12px_rgba(0,0,0,0.95)] backdrop-blur-xl",
        className,
      )}
    >
      {header ? (
        <div className="mb-1.5 font-mono text-[10.5px] font-medium uppercase tracking-[0.08em] text-muted-foreground">
          {header}
        </div>
      ) : null}
      <div className="space-y-1">
        {rows.map((row) => (
          <div key={row.key} className="flex items-center justify-between gap-5">
            <span className="flex items-center gap-2 text-slate-300">
              <span
                aria-hidden="true"
                className="h-1.5 w-1.5 shrink-0 rounded-full"
                style={{ backgroundColor: row.color, boxShadow: `0 0 8px ${row.color}` }}
              />
              {row.name}
            </span>
            <span className="mono-nums text-[12px] font-medium text-slate-50">{row.text}</span>
          </div>
        ))}
        {total !== null ? (
          <div className="mt-1.5 flex items-center justify-between gap-5 border-t border-white/[0.07] pt-1.5">
            <span className="text-muted-foreground">{totalLabel}</span>
            <span className="mono-nums text-[12px] font-semibold text-slate-50">
              {formatNumber(total)}
            </span>
          </div>
        ) : null}
      </div>
    </div>
  );
}

export default ChartTooltip;
