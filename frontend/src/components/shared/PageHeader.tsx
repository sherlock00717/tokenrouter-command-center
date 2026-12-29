import * as React from "react";
import type { LucideIcon } from "lucide-react";
import { cn } from "@/lib/utils";

export interface PageHeaderProps {
  title: string;
  description?: React.ReactNode;
  /** Small uppercase label above the title. */
  eyebrow?: string;
  /** Optional Lucide icon shown in a glowing tile beside the title. */
  icon?: LucideIcon;
  /** Right-aligned actions (buttons, selects, range pickers). */
  actions?: React.ReactNode;
  className?: string;
  /** Optional content rendered under the title row (e.g. meta chips). */
  children?: React.ReactNode;
}

/**
 * Consistent page header used by every route: eyebrow, icon tile, title,
 * description and a responsive actions cluster.
 */
export function PageHeader({
  title,
  description,
  eyebrow,
  icon: Icon,
  actions,
  className,
  children,
}: PageHeaderProps) {
  return (
    <header className={cn("animate-fade-in space-y-4", className)}>
      <div className="flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
        <div className="flex min-w-0 items-start gap-3.5">
          {Icon ? (
            <div className="relative mt-0.5 hidden h-11 w-11 shrink-0 items-center justify-center rounded-xl border border-cyan-400/20 bg-gradient-to-b from-cyan-400/[0.14] to-violet-500/[0.08] text-cyan-300 shadow-[inset_0_1px_0_0_rgba(255,255,255,0.08),0_0_28px_-8px_rgba(34,211,238,0.55)] sm:flex">
              <Icon className="h-5 w-5" aria-hidden="true" />
            </div>
          ) : null}
          <div className="min-w-0">
            {eyebrow ? <p className="section-label mb-1.5">{eyebrow}</p> : null}
            <h1 className="text-[22px] font-semibold leading-tight tracking-[-0.025em] text-slate-50 sm:text-[26px]">
              {title}
            </h1>
            {description ? (
              <div className="mt-1.5 max-w-3xl text-sm leading-relaxed text-muted-foreground">
                {description}
              </div>
            ) : null}
          </div>
        </div>
        {actions ? (
          <div className="flex flex-wrap items-center gap-2 sm:shrink-0 sm:justify-end">
            {actions}
          </div>
        ) : null}
      </div>
      {children}
    </header>
  );
}

export default PageHeader;
