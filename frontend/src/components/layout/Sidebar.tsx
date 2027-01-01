import { NavLink } from "react-router-dom";
import { X } from "lucide-react";
import { LogoMark } from "@/components/shared/Logo";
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
      <div className="flex shrink-0 items-start justify-between px-4 pb-4 pt-4">
        <NavLink
          to="/"
          onClick={onNavigate}
          className="flex items-center gap-2.5 rounded-lg outline-none transition-opacity hover:opacity-90 focus-visible:ring-2 focus-visible:ring-pink-400/50"
          aria-label="TokenRouter Command Center — Dashboard"
        >
          <LogoMark size={34} />
          <span className="flex min-w-0 flex-col leading-none">
            <span className="text-[15px] font-semibold tracking-[-0.02em] text-slate-50">
              Token<span className="text-pink-300">Router</span>
            </span>
            <span className="mt-1.5 text-[10px] font-medium text-muted-foreground/80">
              v{APP_VERSION}
            </span>
          </span>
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
      <nav aria-label="Primary" className="min-h-0 flex-1 overflow-y-auto px-2.5 pb-4 pt-2">
        <div className="space-y-5">
          {NAV_SECTIONS.map((section) => (
            <div key={section.label}>
              <p className="mb-1.5 px-2.5 text-[10px] font-semibold uppercase tracking-[0.16em] text-muted-foreground/55">
                {section.label}
              </p>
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
                            "group relative flex h-9 items-center gap-2.5 rounded-lg px-2.5 text-[13px] font-medium outline-none transition-colors duration-150 focus-visible:ring-2 focus-visible:ring-pink-400/40",
                            isActive
                              ? "bg-pink-500/[0.14] text-pink-200"
                              : "text-slate-400 hover:bg-white/[0.04] hover:text-slate-100",
                          )
                        }
                      >
                        {({ isActive }) => (
                          <>
                            <Icon
                              className={cn(
                                "h-4 w-4 shrink-0 transition-colors",
                                isActive
                                  ? "text-pink-400"
                                  : "text-slate-500 group-hover:text-slate-300",
                              )}
                              aria-hidden="true"
                            />
                            <span className="truncate">{item.label}</span>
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
      </nav>

      {/* Footer */}
      <div className="shrink-0 space-y-2.5 border-t border-white/[0.06] px-4 py-3.5">
        <div className="flex items-center justify-between gap-2">
          <div className="min-w-0">
            <p className="mb-0.5 text-[10px] font-semibold uppercase tracking-[0.14em] text-muted-foreground/60">
              Gateway endpoint
            </p>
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
            className="shrink-0 text-muted-foreground hover:text-pink-200"
          />
        </div>
        <div className="flex items-center justify-between gap-2">
          <span className="inline-flex items-center gap-1.5 rounded-full border border-emerald-400/20 bg-emerald-400/[0.07] px-2 py-0.5 text-[10.5px] font-medium text-emerald-300">
            <span className="h-1.5 w-1.5 rounded-full bg-emerald-400" />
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

/** Fixed 230px desktop sidebar. */
export function Sidebar({ className }: SidebarProps) {
  return (
    <aside
      className={cn(
        "fixed inset-y-0 left-0 z-40 hidden w-[230px] flex-col border-r border-white/[0.06] bg-[#0b0d13]/95 backdrop-blur-xl lg:flex",
        className,
      )}
      aria-label="Sidebar"
    >
      <div className="relative flex h-full min-h-0 flex-col">
        <SidebarContent />
      </div>
    </aside>
  );
}

export default Sidebar;
