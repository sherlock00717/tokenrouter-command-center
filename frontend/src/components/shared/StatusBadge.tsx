import * as React from "react";
import { Badge, type BadgeProps } from "@/components/ui/badge";
import type { ConnectionStatus } from "@/lib/types";
import { cn } from "@/lib/utils";

export type StatusTone = "success" | "warning" | "danger" | "info" | "violet" | "muted";

export const STATUS_TONE_VARIANT: Record<StatusTone, NonNullable<BadgeProps["variant"]>> = {
  success: "success",
  warning: "warning",
  danger: "destructive",
  info: "default",
  violet: "violet",
  muted: "secondary",
};

const STATUS_TONE_DOT: Record<StatusTone, string> = {
  success: "text-emerald-400",
  warning: "text-amber-400",
  danger: "text-rose-400",
  info: "text-cyan-300",
  violet: "text-violet-400",
  muted: "text-slate-500",
};

const TONE_LOOKUP: Record<string, StatusTone> = {
  // healthy / positive
  connected: "success",
  available: "success",
  ok: "success",
  active: "success",
  enabled: "success",
  success: "success",
  successful: "success",
  healthy: "success",
  online: "success",
  authenticated: "success",
  completed: "success",
  passed: "success",
  up: "success",
  // caution
  degraded: "warning",
  rate_limited: "warning",
  cooldown: "warning",
  cooling_down: "warning",
  warning: "warning",
  pending: "warning",
  queued: "warning",
  partial: "warning",
  throttled: "warning",
  retrying: "warning",
  // failure
  error: "danger",
  failed: "danger",
  failure: "danger",
  unavailable: "danger",
  offline: "danger",
  down: "danger",
  disconnected: "danger",
  unhealthy: "danger",
  exhausted: "danger",
  // informational
  info: "info",
  live: "info",
  running: "info",
  streaming: "info",
  gateway: "info",
  session: "info",
  bearer: "info",
  // accent
  test: "violet",
  hermes_test: "violet",
  hermes: "violet",
  violet: "violet",
  // neutral
  disabled: "muted",
  inactive: "muted",
  unknown: "muted",
  untested: "muted",
  idle: "muted",
  canceled: "muted",
  cancelled: "muted",
  stopped: "muted",
};

/** Map an arbitrary backend status string to a semantic tone. */
export function statusToneFor(status: string | null | undefined): StatusTone {
  if (!status) return "muted";
  const key = status.trim().toLowerCase().replace(/[\s-]+/g, "_");
  return TONE_LOOKUP[key] ?? "muted";
}

/** Humanize `rate_limited` -> "Rate limited". */
export function humanizeStatus(status: string | null | undefined): string {
  if (!status) return "Unknown";
  const cleaned = status.trim().replace(/[_-]+/g, " ");
  if (!cleaned) return "Unknown";
  return cleaned.charAt(0).toUpperCase() + cleaned.slice(1);
}

export interface StatusBadgeProps
  extends Omit<React.HTMLAttributes<HTMLSpanElement>, "children"> {
  /** Raw backend status, e.g. "connected", "rate_limited", "gateway". */
  status: string;
  /** Override the auto-derived display text. */
  label?: React.ReactNode;
  /** Override the auto-derived color tone. */
  tone?: StatusTone;
  /** Override the badge variant entirely. */
  variant?: BadgeProps["variant"];
  /** Show the leading status dot (default true). */
  dot?: boolean;
  /** Animate the dot (for live/connected states). */
  pulse?: boolean;
  /** Optional icon rendered before the label. */
  icon?: React.ReactNode;
}

/**
 * Semantic status pill with a colored dot. Auto-maps common backend statuses;
 * pass `label`/`tone` for anything bespoke.
 */
export function StatusBadge({
  status,
  label,
  tone,
  variant,
  dot = true,
  pulse = false,
  icon,
  className,
  ...props
}: StatusBadgeProps) {
  const resolvedTone = tone ?? statusToneFor(status);
  return (
    <Badge
      variant={variant ?? STATUS_TONE_VARIANT[resolvedTone]}
      className={cn("gap-1.5", className)}
      {...props}
    >
      {dot ? (
        <span
          aria-hidden="true"
          className={cn(
            "inline-block h-1.5 w-1.5 shrink-0 rounded-full bg-current",
            STATUS_TONE_DOT[resolvedTone],
            pulse && "animate-pulse shadow-[0_0_8px_currentColor]",
          )}
        />
      ) : null}
      {icon}
      {label ?? humanizeStatus(status)}
    </Badge>
  );
}

export interface ConnectionBadgeProps extends Omit<StatusBadgeProps, "status" | "tone"> {
  status: ConnectionStatus | null | undefined;
}

/** Account connection status pill (`unknown` renders as "Not tested"). */
export function ConnectionBadge({ status, label, pulse, ...props }: ConnectionBadgeProps) {
  const raw = (status ?? "unknown").toString();
  const normalized = raw.trim().toLowerCase();
  const tone: StatusTone =
    normalized === "connected"
      ? "success"
      : normalized === "rate_limited"
        ? "warning"
        : normalized === "error"
          ? "danger"
          : "muted";
  const defaultLabel =
    normalized === "connected"
      ? "Connected"
      : normalized === "rate_limited"
        ? "Rate limited"
        : normalized === "error"
          ? "Error"
          : normalized === "unknown" || normalized === ""
            ? "Not tested"
            : normalized === "disabled"
              ? "Disabled"
              : humanizeStatus(raw);
  return (
    <StatusBadge
      status={raw}
      tone={tone}
      label={label ?? defaultLabel}
      pulse={pulse ?? normalized === "connected"}
      {...props}
    />
  );
}

export default StatusBadge;
