import * as React from "react";
import type { LucideIcon } from "lucide-react";
import { cn } from "@/lib/utils";

export interface EmptyStateProps {
  icon?: LucideIcon;
  title: string;
  description?: React.ReactNode;
  /** Primary call-to-action (button/link). */
  action?: React.ReactNode;
  /** Secondary action rendered next to the primary. */
  secondaryAction?: React.ReactNode;
  /** Compact padding for use inside small cards. */
  compact?: boolean;
  className?: string;
}

/** Polished empty / zero-data state with an optional icon and actions. */
export function EmptyState({
  icon: Icon,
  title,
  description,
  action,
  secondaryAction,
  compact = false,
  className,
}: EmptyStateProps) {
  return (
    <div
      className={cn(
        "relative flex flex-col items-center justify-center overflow-hidden rounded-xl border border-dashed border-white/[0.09] bg-white/[0.015] px-6 text-center",
        compact ? "py-8" : "py-14",
        className,
      )}
    >
      <div
        aria-hidden="true"
        className="pointer-events-none absolute inset-x-0 top-0 h-32 bg-[radial-gradient(50%_100%_at_50%_0%,rgba(236,72,153,0.08),transparent_75%)]"
      />
      {Icon ? (
        <div className="relative mb-4 flex h-10 w-10 items-center justify-center rounded-lg border border-pink-400/20 bg-pink-500/10 text-pink-300">
          <Icon className="h-4 w-4" aria-hidden="true" />
        </div>
      ) : null}
      <h3 className="relative text-sm font-semibold tracking-tight text-foreground">{title}</h3>
      {description ? (
        <div className="relative mt-1.5 max-w-md text-[13px] leading-relaxed text-muted-foreground">
          {description}
        </div>
      ) : null}
      {action || secondaryAction ? (
        <div className="relative mt-5 flex flex-wrap items-center justify-center gap-2">
          {action}
          {secondaryAction}
        </div>
      ) : null}
    </div>
  );
}

export default EmptyState;
