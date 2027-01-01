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
  actions,
  className,
  children,
}: PageHeaderProps) {
  return (
    <header className={cn("animate-fade-in space-y-4", className)}>
      <div className="flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
        <div className="min-w-0">
          {eyebrow ? <p className="section-label mb-1">{eyebrow}</p> : null}
          <h1 className="text-[22px] font-semibold leading-tight tracking-[-0.025em] text-slate-50 sm:text-[24px]">
            {title}
          </h1>
          {description ? (
            <div className="mt-1.5 max-w-3xl text-sm leading-relaxed text-muted-foreground">
              {description}
            </div>
          ) : null}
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
