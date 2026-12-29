import { Construction, Sparkles } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Card } from "@/components/ui/card";
import { cn } from "@/lib/utils";

export interface ConstructionNoticeProps {
  /** Short headline inside the card. */
  title?: string;
  /** What this screen will contain once implemented. */
  description?: string;
  /** Planned capabilities shown as chips. */
  planned?: string[];
  className?: string;
}

/**
 * Foundation-phase placeholder panel. Wave 2 page implementations replace the
 * six placeholder pages that render this notice.
 */
export function ConstructionNotice({
  title = "This view is under construction",
  description = "The foundation, routing and API layer are in place. The full screen is being built in the next implementation wave.",
  planned,
  className,
}: ConstructionNoticeProps) {
  return (
    <Card className={cn("overflow-hidden", className)}>
      <div aria-hidden="true" className="h-px w-full bg-gradient-to-r from-transparent via-cyan-400/50 to-transparent" />
      <div className="flex flex-col gap-6 p-6 sm:flex-row sm:items-start sm:p-7">
        <div className="flex h-12 w-12 shrink-0 items-center justify-center rounded-xl border border-violet-400/20 bg-violet-400/[0.08] text-violet-300 shadow-[0_0_28px_-10px_rgba(167,139,250,0.6)]">
          <Construction className="h-5 w-5" aria-hidden="true" />
        </div>
        <div className="min-w-0 flex-1">
          <Badge variant="violet" className="mb-3">
            <Sparkles className="h-3 w-3" aria-hidden="true" />
            Wave 2 implementation pending
          </Badge>
          <h2 className="text-base font-semibold tracking-tight text-slate-50">{title}</h2>
          <p className="mt-1.5 max-w-2xl text-[13px] leading-relaxed text-muted-foreground">
            {description}
          </p>
          {planned && planned.length > 0 ? (
            <div className="mt-5">
              <p className="section-label mb-2.5">Planned for this screen</p>
              <ul className="flex flex-wrap gap-2">
                {planned.map((item) => (
                  <li
                    key={item}
                    className="inline-flex items-center gap-2 rounded-lg border border-white/[0.07] bg-white/[0.025] px-2.5 py-1.5 text-[12px] text-slate-300"
                  >
                    <span
                      aria-hidden="true"
                      className="h-1 w-1 rounded-full bg-cyan-400 shadow-[0_0_6px_rgba(34,211,238,0.9)]"
                    />
                    {item}
                  </li>
                ))}
              </ul>
            </div>
          ) : null}
        </div>
      </div>
    </Card>
  );
}

export default ConstructionNotice;
