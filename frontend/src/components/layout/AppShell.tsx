import * as React from "react";
import { Outlet, useLocation } from "react-router-dom";
import * as DialogPrimitive from "@radix-ui/react-dialog";
import { ChangelogDialog } from "@/components/layout/ChangelogDialog";
import { Sidebar, SidebarContent } from "@/components/layout/Sidebar";
import { Topbar } from "@/components/layout/Topbar";

/**
 * Authenticated application chrome: fixed desktop sidebar, sticky topbar with
 * loopback status + lock button, routed page content and a mobile slide-over
 * navigation drawer (Radix Dialog for focus trap + Escape handling).
 */
export function AppShell() {
  const [mobileOpen, setMobileOpen] = React.useState(false);
  const location = useLocation();

  // Close the drawer whenever the route changes.
  React.useEffect(() => {
    setMobileOpen(false);
  }, [location.pathname]);

  return (
    <div className="relative min-h-dvh">
      <Sidebar />

      <div className="relative flex min-h-dvh flex-col lg:pl-[230px]">
        <Topbar onOpenMobileNav={() => setMobileOpen(true)} />
        <main className="relative mx-auto w-full max-w-[1440px] flex-1 px-4 pb-14 pt-5 sm:px-6 lg:px-8 lg:pt-7">
          <Outlet />
        </main>
      </div>

      <ChangelogDialog />

      {/* Mobile navigation drawer */}
      <DialogPrimitive.Root open={mobileOpen} onOpenChange={setMobileOpen}>
        <DialogPrimitive.Portal>
          <DialogPrimitive.Overlay className="fixed inset-0 z-50 bg-[#07080d]/75 backdrop-blur-sm duration-200 data-[state=open]:animate-in data-[state=closed]:animate-out data-[state=closed]:fade-out-0 data-[state=open]:fade-in-0" />
          <DialogPrimitive.Content className="fixed inset-y-0 left-0 z-50 flex w-[260px] max-w-[86vw] flex-col border-r border-white/[0.08] bg-[#0b0d13]/95 shadow-[24px_0_80px_-20px_rgba(0,0,0,0.95)] outline-none backdrop-blur-2xl duration-300 data-[state=open]:animate-in data-[state=closed]:animate-out data-[state=closed]:slide-out-to-left data-[state=open]:slide-in-from-left">
            <DialogPrimitive.Title className="sr-only">Navigation</DialogPrimitive.Title>
            <DialogPrimitive.Description className="sr-only">
              Navigate between TokenRouter Command Center pages.
            </DialogPrimitive.Description>
            <SidebarContent
              onNavigate={() => setMobileOpen(false)}
              onClose={() => setMobileOpen(false)}
            />
          </DialogPrimitive.Content>
        </DialogPrimitive.Portal>
      </DialogPrimitive.Root>
    </div>
  );
}

export default AppShell;
