import * as React from "react";
import { Info, RefreshCw, TriangleAlert, Wifi } from "lucide-react";
import { toast } from "sonner";
import { CopyButton } from "@/components/shared/CopyButton";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { Switch } from "@/components/ui/switch";
import { networkApi } from "@/lib/api";
import type { LanAccessState } from "@/lib/types";
import { cn, getErrorMessage } from "@/lib/utils";

export function LanAccessCard() {
  const [access, setAccess] = React.useState<LanAccessState | null>(null);
  const [loading, setLoading] = React.useState(true);
  const [busy, setBusy] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);

  const loadAccess = React.useCallback(async (signal?: AbortSignal) => {
    try {
      const next = await networkApi.getAccess(signal);
      if (signal?.aborted) return;
      setAccess(next);
      setError(null);
    } catch (err) {
      if (signal?.aborted) return;
      setError(getErrorMessage(err, "Could not read LAN access state."));
    } finally {
      if (!signal?.aborted) setLoading(false);
    }
  }, []);

  React.useEffect(() => {
    const controller = new AbortController();
    void loadAccess(controller.signal);
    return () => controller.abort();
  }, [loadAccess]);

  // Re-detect network changes while the page is open.
  React.useEffect(() => {
    const id = window.setInterval(() => {
      if (document.visibilityState === "visible") void loadAccess();
    }, 4000);
    return () => window.clearInterval(id);
  }, [loadAccess]);

  const handleToggle = async (enabled: boolean) => {
    if (busy) return;
    setBusy(true);
    try {
      const next = await networkApi.setLanAccess(enabled);
      setAccess(next);
      setError(null);
      toast.success(enabled ? "LAN access is on" : "LAN access is off", {
        description: enabled
          ? "Other devices on this network can connect. It turns off after a service restart."
          : "Only this computer can connect.",
      });
    } catch (err) {
      const message = getErrorMessage(err, "Could not change LAN access.");
      setError(message);
      toast.error("Could not change LAN access", { description: message });
    } finally {
      setBusy(false);
    }
  };

  const enabled = Boolean(access?.enabled);
  const canToggle = Boolean(access?.local_client) && !loading && !busy;

  return (
    <Card>
      <CardHeader className="flex flex-col gap-3 pb-3 sm:flex-row sm:items-start sm:justify-between">
        <div>
          <CardTitle className="flex items-center gap-2 text-[13px]">
            <Wifi className="h-4 w-4 text-pink-300" />
            LAN access
          </CardTitle>
          <p className="mt-1 text-[11.5px] leading-relaxed text-muted-foreground">
            Allow other devices on your local network to open this dashboard and use the gateway. The address is
            detected automatically and updates when the network changes. LAN access turns off after every service
            restart. Login is still required.
          </p>
        </div>
        <Button variant="outline" size="sm" onClick={() => void loadAccess()} disabled={loading}>
          <RefreshCw className={cn("h-3.5 w-3.5", loading && "animate-spin")} />
          Refresh
        </Button>
      </CardHeader>
      <CardContent className="space-y-4">
        {error ? (
          <p className="flex items-start gap-2 rounded-lg border border-amber-400/20 bg-amber-400/[0.05] px-3 py-2 text-[11.5px] text-amber-100/90">
            <TriangleAlert className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-300" />
            {error}
          </p>
        ) : null}

        {loading && !access ? (
          <Skeleton className="h-[120px] rounded-xl" />
        ) : access ? (
          <>
            <div className="flex items-center justify-between gap-3 rounded-xl border border-white/[0.07] bg-white/[0.02] px-3.5 py-3">
              <div>
                <p className="flex items-center gap-2 text-[12.5px] font-medium text-slate-200">
                  Allow local network access
                  <span
                    className={cn(
                      "rounded-full border px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide",
                      enabled
                        ? "border-emerald-400/25 bg-emerald-400/10 text-emerald-300"
                        : "border-white/[0.08] bg-white/[0.03] text-muted-foreground",
                    )}
                  >
                    {enabled ? "On" : "Off"}
                  </span>
                </p>
                <p className="mt-0.5 text-[11px] text-muted-foreground">
                  {enabled
                    ? "Devices on this network can reach the dashboard and gateway."
                    : "Only this computer can reach the dashboard and gateway."}
                  {!access.local_client
                    ? " Change this switch on the computer that runs TokenRouter Command Center."
                    : ""}
                </p>
              </div>
              <Switch
                checked={enabled}
                disabled={!canToggle}
                onCheckedChange={(checked) => void handleToggle(checked)}
                aria-label="Allow LAN access"
              />
            </div>

            {access.urls.length > 0 ? (
              <div className="space-y-2">
                {access.urls.map((url, index) => {
                  const address = access.addresses[index];
                  const gatewayUrl = access.gateway_urls[index] ?? `${url}/v1`;
                  return (
                    <div key={url} className="panel-inset space-y-2 px-3.5 py-3">
                      <div className="flex items-center justify-between gap-2">
                        <div className="min-w-0">
                          <p className="text-[10px] font-semibold uppercase tracking-[0.1em] text-muted-foreground/70">
                            Dashboard{address?.interface ? ` · ${address.interface}` : ""}
                          </p>
                          <code className="block truncate font-mono text-[12px] text-pink-200">{url}</code>
                        </div>
                        <CopyButton value={url} size="sm" variant="outline" label="Copy URL" className="shrink-0" />
                      </div>
                      <div className="flex items-center justify-between gap-2 border-t border-white/[0.05] pt-2">
                        <div className="min-w-0">
                          <p className="text-[10px] font-semibold uppercase tracking-[0.1em] text-muted-foreground/70">
                            Gateway
                          </p>
                          <code className="block truncate font-mono text-[11.5px] text-slate-300">{gatewayUrl}</code>
                        </div>
                        <CopyButton value={gatewayUrl} size="sm" variant="ghost" label="Copy" className="shrink-0" />
                      </div>
                    </div>
                  );
                })}
              </div>
            ) : (
              <p className="text-[11.5px] text-muted-foreground">
                No local network address was found. Connect this computer to Wi-Fi or Ethernet.
              </p>
            )}

            <p className="flex items-start gap-2 text-[11px] leading-relaxed text-muted-foreground">
              <Info className="mt-0.5 h-3.5 w-3.5 shrink-0 text-pink-300/80" />
              <span>
                {access.auto_disable_note} A firewall must allow TCP port {access.port} for other devices to connect.
              </span>
            </p>
          </>
        ) : null}
      </CardContent>
    </Card>
  );
}
