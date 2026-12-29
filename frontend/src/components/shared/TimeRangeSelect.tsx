import * as React from "react";
import { TIME_RANGES, type TimeRangeOption } from "@/lib/chart";
import type { RangeMinutes } from "@/lib/types";
import { cn } from "@/lib/utils";

export interface TimeRangeSelectProps {
  value: RangeMinutes;
  onChange: (value: RangeMinutes) => void;
  /** Override the available ranges (defaults to 5m / 15m / 1h / 24h / 7d / 30d). */
  ranges?: readonly TimeRangeOption[];
  disabled?: boolean;
  className?: string;
  "aria-label"?: string;
}

/**
 * Segmented time-range control with roving focus (arrow keys / Home / End).
 * Backed by plain buttons with a radiogroup role so it works inside dialogs
 * and headers without portals.
 */
export function TimeRangeSelect({
  value,
  onChange,
  ranges = TIME_RANGES,
  disabled = false,
  className,
  "aria-label": ariaLabel = "Time range",
}: TimeRangeSelectProps) {
  const buttonsRef = React.useRef<Array<HTMLButtonElement | null>>([]);
  const activeIndex = Math.max(
    0,
    ranges.findIndex((range) => range.value === value),
  );

  const handleKeyDown = (event: React.KeyboardEvent<HTMLButtonElement>, index: number) => {
    if (disabled || ranges.length === 0) return;
    let next = index;
    if (event.key === "ArrowRight" || event.key === "ArrowDown") {
      next = (index + 1) % ranges.length;
    } else if (event.key === "ArrowLeft" || event.key === "ArrowUp") {
      next = (index - 1 + ranges.length) % ranges.length;
    } else if (event.key === "Home") {
      next = 0;
    } else if (event.key === "End") {
      next = ranges.length - 1;
    } else {
      return;
    }
    event.preventDefault();
    onChange(ranges[next].value);
    buttonsRef.current[next]?.focus();
  };

  return (
    <div
      role="radiogroup"
      aria-label={ariaLabel}
      aria-disabled={disabled || undefined}
      className={cn(
        "inline-flex shrink-0 items-center gap-0.5 rounded-lg border border-white/[0.08] bg-[#070c16]/70 p-0.5 shadow-inner-line",
        disabled && "pointer-events-none opacity-50",
        className,
      )}
    >
      {ranges.map((range, index) => {
        const active = range.value === value;
        return (
          <button
            key={range.value}
            ref={(node) => {
              buttonsRef.current[index] = node;
            }}
            type="button"
            role="radio"
            aria-checked={active}
            aria-label={range.name}
            title={range.name}
            tabIndex={active ? 0 : -1}
            disabled={disabled}
            onClick={() => {
              if (!active) onChange(range.value as RangeMinutes);
            }}
            onKeyDown={(event) => handleKeyDown(event, index)}
            className={cn(
              "relative inline-flex h-[30px] min-w-[38px] items-center justify-center rounded-md border px-2.5 text-[11.5px] font-medium transition-all duration-200 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-cyan-400/40",
              active
                ? "border-cyan-400/30 bg-cyan-400/[0.13] text-cyan-100 shadow-[inset_0_1px_0_0_rgba(103,232,249,0.16),0_0_18px_-8px_rgba(34,211,238,0.7)]"
                : "border-transparent text-muted-foreground hover:bg-white/[0.045] hover:text-foreground",
            )}
          >
            <span className={cn("mono-nums tracking-tight", active && index === activeIndex && "font-semibold")}>
              {range.label}
            </span>
          </button>
        );
      })}
    </div>
  );
}

export default TimeRangeSelect;
