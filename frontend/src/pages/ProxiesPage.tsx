import * as React from "react";
import {
  CircleAlert,
  CircleCheck,
  FlaskConical,
  Globe,
  Loader2,
  RefreshCw,
  ShieldCheck,
  Trash2,
  Upload,
} from "lucide-react";
import { toast } from "sonner";
import { PageHeader } from "@/components/shared/PageHeader";
import { EmptyState } from "@/components/shared/EmptyState";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { Textarea } from "@/components/ui/textarea";
import { proxiesApi } from "@/lib/api";
import type { PoolProxy, ProxyPoolResponse, ProxyTestJob } from "@/lib/types";
import { getErrorMessage, truncate } from "@/lib/utils";

const STATUS_STYLES: Record<PoolProxy["status"], { label: string; className: string }> = {
  healthy: { label: "Working", className: "border-emerald-400/25 bg-emerald-400/10 text-emerald-300" },
  untried: { label: "Not tried", className: "border-pink-400/20 bg-pink-400/[0.08] text-pink-200" },
  failing: { label: "Failing", className: "border-amber-400/25 bg-amber-400/10 text-amber-200" },
  cooldown: { label: "Cooling down", className: "border-orange-400/25 bg-orange-400/10 text-orange-200" },
  disabled: { label: "Disabled", className: "border-white/[0.1] bg-white/[0.04] text-slate-400" },
};

function StatCard({ label, value, tone }: { label: string; value: number | string; tone?: string }) {
  return (
    <Card>
      <CardContent className="p-4">
        <p className="text-[10.5px] font-semibold uppercase tracking-[0.12em] text-muted-foreground/70">{label}</p>
        <p className={`mt-1 text-2xl font-semibold tabular-nums tracking-tight ${tone ?? "text-slate-50"}`}>{value}</p>
      </CardContent>
    </Card>
  );
}

export function ProxiesPage() {
  const [data, setData] = React.useState<ProxyPoolResponse | null>(null);
  const [loading, setLoading] = React.useState(true);
  const [error, setError] = React.useState<string | null>(null);
  const [input, setInput] = React.useState("");
  const [importing, setImporting] = React.useState(false);
  const [clearing, setClearing] = React.useState(false);
  const [busyId, setBusyId] = React.useState<number | null>(null);
  const [testStarting, setTestStarting] = React.useState(false);
  const [testJob, setTestJob] = React.useState<ProxyTestJob | null>(null);

  const load = React.useCallback(async (signal?: AbortSignal) => {
    try {
      const next = await proxiesApi.list(200, 0, signal);
      if (signal?.aborted) return;
      setData(next);
      setError(null);
    } catch (err) {
      if (signal?.aborted) return;
      setError(getErrorMessage(err, "Could not load the proxy pool."));
    } finally {
      if (!signal?.aborted) setLoading(false);
    }
  }, []);

  React.useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    return () => controller.abort();
  }, [load]);

  // Resume showing a sandbox test that another tab or page load started.
  React.useEffect(() => {
    let cancelled = false;
    proxiesApi
      .getTestCleanStatus()
      .then((res) => {
        if (!cancelled && res.job?.running) setTestJob(res.job);
      })
      .catch(() => {
        // Status is optional; the page still works if it fails.
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const testRunning = Boolean(testJob?.running);

  // Poll the background job while it runs. No account traffic is involved.
  React.useEffect(() => {
    if (!testRunning) return;
    let cancelled = false;
    const id = window.setInterval(() => {
      void proxiesApi
        .getTestCleanStatus()
        .then((res) => {
          if (cancelled) return;
          const job = res.job;
          if (!job) return;
          setTestJob(job);
          if (!job.running) {
            if (job.error) {
              toast.error("Proxy test failed", { description: job.error });
            } else {
              toast.success(`Tested ${job.tested} proxies`, {
                description: `${job.working} working kept, ${job.removed} removed.`,
              });
              void load();
            }
          }
        })
        .catch(() => {
          // Keep polling; a short network error should not cancel the job view.
        });
    }, 1000);
    return () => {
      cancelled = true;
      window.clearInterval(id);
    };
  }, [testRunning, load]);

  const handleImport = async () => {
    const text = input.trim();
    if (!text) {
      toast.error("Paste a proxy list first.");
      return;
    }
    setImporting(true);
    try {
      const res = await proxiesApi.importList(text);
      toast.success(`Imported ${res.added} proxies`, {
        description: `${res.duplicate} duplicate, ${res.unsupported} SOCKS4 skipped, ${res.invalid} invalid. Pool total: ${res.total}.`,
      });
      setInput("");
      await load();
    } catch (err) {
      toast.error(getErrorMessage(err, "Could not import the proxy list."));
    } finally {
      setImporting(false);
    }
  };

  const handleClear = async () => {
    if (!data || data.total === 0) return;
    if (!window.confirm(`Remove all ${data.total} proxies from the pool? Accounts in Auto pool mode will have no proxies until you import a list again.`)) {
      return;
    }
    setClearing(true);
    try {
      const res = await proxiesApi.clear();
      toast.success(`Removed ${res.removed} proxies`);
      await load();
    } catch (err) {
      toast.error(getErrorMessage(err, "Could not clear the proxy pool."));
    } finally {
      setClearing(false);
    }
  };

  const handleTestClean = async () => {
    if (!data || data.total === 0 || testRunning || testStarting) return;
    const ok = window.confirm(
      `Test all ${data.total} proxies in isolation?\n\n` +
        "No account, gateway request, or request history is used. " +
        "Proxies that fail will be deleted. Working proxies stay in the pool.",
    );
    if (!ok) return;
    setTestStarting(true);
    try {
      const res = await proxiesApi.startTestClean();
      if (res.job) setTestJob(res.job);
    } catch (err) {
      toast.error(getErrorMessage(err, "Could not start the proxy test."));
    } finally {
      setTestStarting(false);
    }
  };

  const handleRemove = async (proxy: PoolProxy) => {
    setBusyId(proxy.id);
    try {
      await proxiesApi.remove(proxy.id);
      toast.success("Proxy removed");
      await load();
    } catch (err) {
      toast.error(getErrorMessage(err, "Could not remove the proxy."));
    } finally {
      setBusyId(null);
    }
  };

  const torAvailable = data?.tor.available ?? false;

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="Gateway"
        title="Proxy Pool"
        icon={Globe}
        description="Import a proxy list. Accounts in Auto pool mode pick a proxy automatically and rotate to the next proxy when one fails. The gateway keeps the current direct connection unless you select another route in Accounts."
        actions={
          <Button variant="outline" size="sm" onClick={() => void load()} disabled={loading}>
            <RefreshCw className={loading ? "h-4 w-4 animate-spin" : "h-4 w-4"} />
            Refresh
          </Button>
        }
      />

      {error ? (
        <div className="flex items-start gap-2 rounded-xl border border-red-400/20 bg-red-400/[0.06] px-3.5 py-3 text-[12.5px] text-red-200">
          <CircleAlert className="mt-0.5 h-4 w-4 shrink-0" />
          <span>{error}</span>
        </div>
      ) : null}

      {loading && !data ? (
        <div className="space-y-4">
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
            {Array.from({ length: 5 }).map((_, i) => (
              <Skeleton key={i} className="h-24 rounded-xl" />
            ))}
          </div>
          <Skeleton className="h-64 rounded-xl" />
        </div>
      ) : (
        <>
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
            <StatCard label="Total proxies" value={data?.total ?? 0} />
            <StatCard label="Working" value={data?.healthy ?? 0} tone="text-emerald-300" />
            <StatCard label="Not tried" value={data?.untried ?? 0} tone="text-pink-200" />
            <StatCard label="Failing" value={data?.failing ?? 0} tone="text-amber-200" />
            <StatCard label="Cooling down" value={data?.cooling_down ?? 0} tone="text-orange-200" />
          </div>

          {testJob?.running ? (
            <div
              role="status"
              className="flex items-start gap-2.5 rounded-xl border border-pink-400/20 bg-pink-400/[0.05] px-3.5 py-3 text-[11.5px] leading-relaxed text-pink-100/90"
            >
              <Loader2 className="mt-0.5 h-4 w-4 shrink-0 animate-spin text-pink-300" />
              <div>
                <p className="font-medium text-pink-100">
                  Testing proxies in isolation: {testJob.done} of {testJob.total} done.
                </p>
                <p className="mt-0.5 text-muted-foreground">
                  Working so far: {testJob.working}. Failing so far: {testJob.removed}. Each proxy sends one plain GET
                  to <span className="font-mono text-slate-300">{testJob.check_url}</span>. No account traffic or
                  request history is touched. Changes apply when the test finishes.
                </p>
              </div>
            </div>
          ) : testJob ? (
            testJob.error ? (
              <div
                role="alert"
                className="flex items-start gap-2.5 rounded-xl border border-rose-400/25 bg-rose-500/[0.07] px-3.5 py-3 text-[11.5px] leading-relaxed text-rose-200"
              >
                <CircleAlert className="mt-0.5 h-4 w-4 shrink-0 text-rose-300" />
                <div>
                  <p className="font-medium text-rose-100">Proxy test did not run.</p>
                  <p className="mt-0.5">{testJob.error}</p>
                </div>
              </div>
            ) : (
              <div
                role="status"
                className="flex items-start gap-2.5 rounded-xl border border-pink-400/20 bg-pink-400/[0.05] px-3.5 py-3 text-[11.5px] leading-relaxed text-pink-100/90"
              >
                <CircleCheck className="mt-0.5 h-4 w-4 shrink-0 text-pink-300" />
                <div className="min-w-0">
                  <p className="font-medium text-pink-100">
                    Isolated test finished: {testJob.tested} tested, {testJob.working} working kept,{" "}
                    {testJob.removed} removed.
                  </p>
                  <p className="mt-0.5 text-muted-foreground">
                    Each proxy sent one plain GET to{" "}
                    <span className="font-mono text-slate-300">{testJob.check_url}</span>. No account traffic or
                    request history was touched.
                  </p>
                  {testJob.results.some((item) => !item.ok) ? (
                    <details className="mt-1.5 text-muted-foreground">
                      <summary className="cursor-pointer text-pink-200/90">
                        Show removed proxies ({testJob.removed})
                      </summary>
                      <ul className="mt-1.5 space-y-0.5 font-mono text-[10.5px]">
                        {testJob.results
                          .filter((item) => !item.ok)
                          .slice(0, 30)
                          .map((item) => (
                            <li key={item.id} className="truncate" title={item.error ?? undefined}>
                              {item.display} — {item.error ?? "failed"}
                            </li>
                          ))}
                        {testJob.removed > 30 ? (
                          <li className="font-sans">…and {testJob.removed - 30} more.</li>
                        ) : null}
                      </ul>
                    </details>
                  ) : null}
                </div>
              </div>
            )
          ) : null}

          <div className="grid gap-4 lg:grid-cols-3">
            <Card className="lg:col-span-2">
              <CardHeader className="flex-row items-center justify-between space-y-0">
                <CardTitle className="flex items-center gap-2 text-[14px]">
                  <Upload className="h-4 w-4 text-pink-300" />
                  Import proxy list
                </CardTitle>
              </CardHeader>
              <CardContent className="space-y-3">
                <p className="text-[12px] leading-relaxed text-muted-foreground">
                  Paste one proxy per line. Supported: http://, https://, socks5://, socks5h://. SOCKS4 lines are
                  skipped because the HTTP client does not support them. Proxy URLs and credentials are encrypted at
                  rest and never returned by the API.
                </p>
                <Textarea
                  value={input}
                  onChange={(e) => setInput(e.target.value)}
                  placeholder={"socks5://192.0.2.10:1080\nhttp://198.51.100.20:8080\nhttp://user:pass@203.0.113.30:3128"}
                  className="min-h-[150px] font-mono text-[12px]"
                  disabled={importing}
                  spellCheck={false}
                />
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="text-[11px] text-muted-foreground">
                    {input.trim() ? `${input.trim().split(/\r?\n/).filter((line) => line.trim()).length} lines entered` : "No list entered yet"}
                  </span>
                  <div className="flex flex-wrap gap-2">
                    <Button
                      variant="outline"
                      size="sm"
                      onClick={() => void handleClear()}
                      disabled={clearing || importing || !data || data.total === 0}
                    >
                      {clearing ? <Loader2 className="h-4 w-4 animate-spin" /> : <Trash2 className="h-4 w-4" />}
                      Clear pool
                    </Button>
                    <Button size="sm" onClick={() => void handleImport()} disabled={importing || !input.trim()}>
                      {importing ? <Loader2 className="h-4 w-4 animate-spin" /> : <Upload className="h-4 w-4" />}
                      Import
                    </Button>
                  </div>
                </div>
              </CardContent>
            </Card>

            <Card>
              <CardHeader>
                <CardTitle className="flex items-center gap-2 text-[14px]">
                  <ShieldCheck className="h-4 w-4 text-pink-300" />
                  Tor routing
                </CardTitle>
              </CardHeader>
              <CardContent className="space-y-3">
                <div className="flex items-center gap-2">
                  {torAvailable ? (
                    <CircleCheck className="h-4 w-4 text-emerald-300" />
                  ) : (
                    <CircleAlert className="h-4 w-4 text-amber-300" />
                  )}
                  <Badge
                    variant="secondary"
                    className={
                      torAvailable
                        ? "border-emerald-400/25 bg-emerald-400/10 text-emerald-300"
                        : "border-amber-400/25 bg-amber-400/10 text-amber-200"
                    }
                  >
                    {torAvailable ? "Reachable" : "Not reachable"}
                  </Badge>
                </div>
                <p className="font-mono text-[12px] text-slate-200">{data?.tor.display ?? "socks5h://127.0.0.1:9050"}</p>
                <p className="text-[12px] leading-relaxed text-muted-foreground">
                  Choose <span className="text-slate-200">Tor routing</span> as the connection route in Accounts to send
                  that account's requests through Tor. The gateway uses this local SOCKS address.
                </p>
                {!torAvailable ? (
                  <p className="rounded-lg border border-white/[0.07] bg-white/[0.02] px-3 py-2 text-[11px] leading-relaxed text-muted-foreground">
                    The Tor port is closed. Start the Tor service on this computer, for example:{" "}
                    <span className="font-mono text-slate-300">systemctl enable --now tor</span>.
                  </p>
                ) : null}
              </CardContent>
            </Card>
          </div>

          <Card>
            <CardHeader className="flex flex-col gap-2 space-y-0 sm:flex-row sm:items-center sm:justify-between">
              <CardTitle className="flex items-center gap-2 text-[14px]">
                <Globe className="h-4 w-4 text-pink-300" />
                Pool proxies
              </CardTitle>
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-[11px] text-muted-foreground">
                  {data && data.proxies.length < data.total
                    ? `Showing ${data.proxies.length} of ${data.total}`
                    : `${data?.proxies.length ?? 0} proxies`}
                </span>
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => void handleTestClean()}
                  disabled={testRunning || testStarting || clearing || importing || !data || data.total === 0}
                >
                  {testRunning || testStarting ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <FlaskConical className="h-3.5 w-3.5" />
                  )}
                  {testRunning
                    ? `Testing ${testJob?.done ?? 0}/${testJob?.total ?? 0}…`
                    : testStarting
                      ? "Starting…"
                      : "Test & clean"}
                </Button>
              </div>
            </CardHeader>
            <CardContent className="p-0">
              {!data || data.proxies.length === 0 ? (
                <div className="p-5">
                  <EmptyState
                    icon={Globe}
                    title="No proxies in the pool"
                    description="Import a proxy list above. Then set an account's Connection route to Auto pool in Accounts."
                  />
                </div>
              ) : (
                <div className="max-h-[560px] overflow-auto">
                  <table className="w-full border-collapse text-left text-[12px]">
                    <thead className="sticky top-0 z-10 bg-[#12151d]/95 text-[10.5px] uppercase tracking-[0.1em] text-muted-foreground/70 backdrop-blur">
                      <tr className="border-b border-white/[0.06]">
                        <th className="px-4 py-2.5 font-semibold">Proxy</th>
                        <th className="px-3 py-2.5 font-semibold">Status</th>
                        <th className="px-3 py-2.5 font-semibold">Works</th>
                        <th className="px-3 py-2.5 font-semibold">Fails</th>
                        <th className="px-3 py-2.5 font-semibold">Last error</th>
                        <th className="px-4 py-2.5 text-right font-semibold">Action</th>
                      </tr>
                    </thead>
                    <tbody>
                      {data.proxies.map((proxy) => {
                        const meta = STATUS_STYLES[proxy.status];
                        return (
                          <tr key={proxy.id} className="border-b border-white/[0.04] last:border-0 hover:bg-white/[0.02]">
                            <td className="px-4 py-2.5 font-mono text-slate-200">{proxy.display}</td>
                            <td className="px-3 py-2.5">
                              <span className={`inline-flex items-center rounded-full border px-2 py-0.5 text-[10.5px] font-medium ${meta.className}`}>
                                {meta.label}
                              </span>
                            </td>
                            <td className="px-3 py-2.5 tabular-nums text-emerald-300/90">{proxy.success_count}</td>
                            <td className="px-3 py-2.5 tabular-nums text-amber-200/90">{proxy.failure_count}</td>
                            <td className="max-w-[320px] px-3 py-2.5 text-muted-foreground" title={proxy.last_error ?? undefined}>
                              {proxy.last_error ? truncate(proxy.last_error, 70) : "—"}
                            </td>
                            <td className="px-4 py-2.5 text-right">
                              <Button
                                variant="ghost"
                                size="icon-sm"
                                onClick={() => void handleRemove(proxy)}
                                disabled={busyId === proxy.id}
                                aria-label={`Remove ${proxy.display}`}
                              >
                                {busyId === proxy.id ? (
                                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                                ) : (
                                  <Trash2 className="h-3.5 w-3.5" />
                                )}
                              </Button>
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              )}
            </CardContent>
          </Card>
        </>
      )}
    </div>
  );
}

export default ProxiesPage;
