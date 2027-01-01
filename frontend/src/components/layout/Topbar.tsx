import * as React from "react";
import { useLocation } from "react-router-dom";
import { ChevronRight, Loader2, Lock, Menu, ShieldCheck } from "lucide-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { useAuth } from "@/context/AuthContext";
import { GATEWAY_BASE_URL } from "@/lib/constants";
import { pageTitleForPath } from "@/lib/navigation";

export interface TopbarProps {
  onOpenMobileNav: () => void;
}

/**
 * Minimal console topbar: mobile nav button, breadcrumb, loopback-only status
 * and the lock/logout control.
 */
export function Topbar({ onOpenMobileNav }: TopbarProps) {
  const location = useLocation();
  const { logout } = useAuth();
  const [locking, setLocking] = React.useState(false);
  const title = pageTitleForPath(location.pathname);

  const handleLock = async () => {
    if (locking) return;
    setLocking(true);
    try {
      await logout();
      toast.success("Console locked", {
        description: "Your local session cookie has been cleared.",
      });
    } finally {
      setLocking(false);
    }
  };

  return (
    <header className="sticky top-0 z-30 flex h-14 shrink-0 items-center bg-[#0a0c12]/75 backdrop-blur-xl">
      <div className="mx-auto flex h-full w-full max-w-[1440px] items-center justify-between gap-3 px-4 sm:px-6 lg:px-8">
        {/* Left: mobile menu + breadcrumb */}
        <div className="flex min-w-0 items-center gap-2.5">
          <Button
            type="button"
            variant="ghost"
            size="icon"
            onClick={onOpenMobileNav}
            aria-label="Open navigation menu"
            className="-ml-1.5 text-slate-300 lg:hidden"
          >
            <Menu className="h-5 w-5" />
          </Button>
          <div className="flex min-w-0 items-center gap-1.5 text-[12px]">
            <span className="hidden text-muted-foreground/70 sm:inline">Console</span>
            <ChevronRight className="hidden h-3.5 w-3.5 text-slate-600 sm:block" aria-hidden="true" />
            <span
              className="truncate text-[13px] font-medium text-slate-200"
              aria-current="page"
            >
              {title}
            </span>
          </div>
        </div>

        {/* Right: loopback pill + lock */}
        <div className="flex shrink-0 items-center gap-2">
          <Tooltip>
            <TooltipTrigger asChild>
              <div
                role="status"
                aria-label="Gateway is bound to loopback only"
                className="inline-flex h-8 cursor-default items-center gap-2 rounded-full px-2.5 text-[11.5px] font-medium text-emerald-300/90"
              >
                <span className="relative flex h-1.5 w-1.5" aria-hidden="true">
                  <span className="relative inline-flex h-1.5 w-1.5 rounded-full bg-emerald-400" />
                </span>
                <ShieldCheck className="hidden h-3.5 w-3.5 sm:block" aria-hidden="true" />
                <span>Loopback only</span>
                <span className="hidden font-mono text-[10.5px] font-normal text-muted-foreground/70 md:inline">
                  {GATEWAY_BASE_URL.replace("http://", "")}
                </span>
              </div>
            </TooltipTrigger>
            <TooltipContent side="bottom" align="end">
              Bound to 127.0.0.1 only. No external interfaces, no wildcard CORS.
            </TooltipContent>
          </Tooltip>

          <Button
            type="button"
            variant="ghost"
            size="icon-sm"
            onClick={handleLock}
            disabled={locking}
            aria-label="Lock console and sign out"
            title="Lock console"
            className="border border-white/[0.08] bg-white/[0.02] text-slate-300 hover:border-pink-400/30 hover:text-pink-200"
          >
            {locking ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
            ) : (
              <Lock className="h-3.5 w-3.5" aria-hidden="true" />
            )}
          </Button>
        </div>
      </div>
    </header>
  );
}

export default Topbar;
