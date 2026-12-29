import { NavLink } from "react-router-dom";
import { Route, ShieldCheck, X } from "lucide-react";
import { Logo } from "@/components/shared/Logo";
import { CopyButton } from "@/components/shared/CopyButton";
import { Button } from "@/components/ui/button";
import { APP_VERSION, GATEWAY_ENDPOINT } from "@/lib/constants";
import { NAV_SECTIONS } from "@/lib/navigation";
import { cn } from "@/lib/utils";

export interface SidebarContentProps {
  /** Called after a nav link is activated (mobile drawer closes itself). */
  onNavigate?: () => void;
  /** Show a close button in the top-right (mobile drawer). */
  onClose?: () => void;
  className?: string;
}

/** Inner sidebar markup shared by the desktop rail and the mobile drawer. */
export function SidebarContent({ onNavigate, onClose, className }: SidebarContentProps) {
  return (
    <div className={cn("flex h-full min-h-0 flex-col", className)}>
      {/* Brand */}
      <div className="flex h-16 shrink-0 items-center justify-between border-b border-white/[0.06] px-5">
        <NavLink
          to="/"
          onClick={onNavigate}
          className="rounded-lg outline-none transition-opacity hover:opacity-90 focus-visible:ring-2 focus-visible:ring-cyan-400/50"
          aria-label="TokenRouter Command Center — Dashboard"
        >
          <Logo size="md" />
        </NavLink>
        {onClose ? (
          <Button
            type="button"
            variant="ghost"
            size="icon-sm"
            onClick={onClose}
            aria-label="Close navigation"
            className="text-muted-foreground"
          >
            <X />
          </Button>
        ) : null}
      </div>

      {/* Navigation */}
      <nav aria-label="Primary" className="min-h-0 flex-1 overflow-y-auto px-3 py-5">
        <div className="space-y-6">
          {NAV_SECTIONS.map((section) => (
            <div key={section.label}>
              <p className="section-label mb-2 px-2.5">{section.label}</p>
              <ul className="space-y-0.5">
                {section.items.map((item) => {
                  const Icon = item.icon;
                  return (
                    <li key={item.to}>
                      <NavLink
                        to={item.to}
                        end={item.end}
                        onClick={onNavigate}
                        title={item.description}
                        className={({ isActive }) =>
                          cn(
                            "group relative flex items-center gap-2.5 rounded-lg border px-2.5 py-2 text-[13px] font-medium outline-none transition-all duration-200 focus-visible:ring-2 focus-visible:ring-cyan-400/40",
                            isActive
                              ? "border-cyan-400/[0.16] bg-gradient-to-r from-cyan-400/[0.14] via-cyan-400/[0.05] to-transparent text-slate-50 shadow-[inset_0_1px_0_0_rgba(103,232,249,0.08)]"
                              : "border-transparent text-slate-400 hover:bg-white/[0.04] hover:text-slate-100",
                          )
                        }
                      >
                        {({ isActive }) => (
                          <>
                            <span
                              aria-hidden="true"
                              className={cn(
                                "absolute left-0 top-1/2 h-5 w-[2.5px] -translate-y-1/2 rounded-full bg-cyan-300 shadow-[0_0_10px_rgba(34,211,238,0.95)] transition-all duration-200",
                                isActive ? "scale-y-100 opacity-100" : "scale-y-0 opacity-0",
                              )}
                            />
                            <Icon
                              className={cn(
                                "h-4 w-4 shrink-0 transition-colors",
                                isActive
                                  ? "text-cyan-300 drop-shadow-[0_0_6px_rgba(34,211,238,0.55)]"
                                  : "text-slate-500 group-hover:text-slate-300",
                              )}
                              aria-hidden="true"
                            />
                            <span className="truncate">{item.label}</span>
                            {isActive ? (
                              <span className="ml-auto h-1 w-1 rounded-full bg-cyan-300 shadow-[0_0_6px_rgba(34,211,238,0.9)]" />
                            ) : null}
                          </>
                        )}
                      </NavLink>
                    </li>
                  );
                })}
              </ul>
            </div>
          ))}
        </div>

        {/* Routing policy reminder */}
        <div className="panel-inset mt-7 p-3">
          <div className="flex items-start gap-2.5">
            <div className="mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-md border border-emerald-400/20 bg-emerald-400/[0.08] text-emerald-300">
              <ShieldCheck className="h-3.5 w-3.5" aria-hidden="true" />
            </div>
            <div className="min-w-0">
              <p className="text-[11.5px] font-medium text-slate-200">Round-robin routing</p>
              <p className="mt-0.5 text-[11px] leading-relaxed text-muted-foreground/80">
                Requests spread across active accounts. No mid-request failover.
              </p>
            </div>
          </div>
          <div className="mt-2.5 flex items-center gap-1.5 border-t border-white/[0.05] pt-2 text-[10.5px] text-muted-foreground/70">
            <Route className="h-3 w-3 text-cyan-400/80" aria-hidden="true" />
            <span>Active model IDs</span>
            <span className="text-slate-600">→ active accounts</span>
          </div>
        </div>
      </nav>

      {/* Footer */}
      <div className="shrink-0 space-y-3 border-t border-white/[0.06] px-4 py-4">
        <div className="flex items-center justify-between gap-2">
          <div className="min-w-0">
            <p className="section-label mb-1">Gateway endpoint</p>
            <code className="block truncate font-mono text-[11px] text-slate-300" title={GATEWAY_ENDPOINT}>
              {GATEWAY_ENDPOINT}
            </code>
          </div>
          <CopyButton
            value={GATEWAY_ENDPOINT}
            iconOnly
            variant="ghost"
            size="icon-sm"
            aria-label="Copy gateway endpoint"
            className="shrink-0 text-muted-foreground hover:text-cyan-200"
          />
        </div>
        <div className="flex items-center justify-between gap-2">
          <span className="inline-flex items-center gap-1.5 rounded-full border border-emerald-400/20 bg-emerald-400/[0.07] px-2 py-0.5 text-[10.5px] font-medium text-emerald-300">
            <span className="h-1.5 w-1.5 rounded-full bg-emerald-400 shadow-[0_0_6px_rgba(52,211,153,0.9)]" />
            Local-only
          </span>
          <span className="font-mono text-[10.5px] text-muted-foreground/70">v{APP_VERSION}</span>
        </div>
      </div>
    </div>
  );
}

export interface SidebarProps {
  className?: string;
}

/** Fixed 256px desktop sidebar. */
export function Sidebar({ className }: SidebarProps) {
  return (
    <aside
      className={cn(
        "fixed inset-y-0 left-0 z-40 hidden w-64 flex-col border-r border-white/[0.07] bg-[#060a13]/85 backdrop-blur-2xl lg:flex",
        className,
      )}
      aria-label="Sidebar"
    >
      {/* Subtle top edge glow */}
      <div
        aria-hidden="true"
        className="pointer-events-none absolute inset-x-0 top-0 h-40 bg-[radial-gradient(70%_100%_at_20%_0%,rgba(34,211,238,0.08),transparent_70%)]"
      />
      <div className="relative flex h-full min-h-0 flex-col">
        <SidebarContent />
      </div>
    </aside>
  );
}

export default Sidebar;
