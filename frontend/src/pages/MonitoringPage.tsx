import * as React from "react";
import {
  Activity,
  CircleAlert,
  CircleCheck,
  FlaskConical,
  Gauge,
  HeartPulse,
  History as HistoryIcon,
  Info,
  Loader2,
  RefreshCw,
  RotateCcw,
  Server,
  ShieldAlert,
  TimerReset,
  TriangleAlert,
  XCircle,
} from "lucide-react";
import { toast } from "sonner";
import { PageHeader } from "@/components/shared/PageHeader";
import { EmptyState } from "@/components/shared/EmptyState";
import { StatusBadge, humanizeStatus, type StatusTone } from "@/components/shared/StatusBadge";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Progress } from "@/components/ui/progress";
import { Skeleton } from "@/components/ui/skeleton";
import { monitoringApi } from "@/lib/api";
import type {
  AccountMonitoring,
  MonitoringData,
  ProviderMonitoring,
  ProviderStatus,
  TestResult,
} from "@/lib/types";
import {
  cn,
  formatCountdown,
  formatDateTime,
  formatMs,
  formatNumber,
  formatRelative,
  formatTokens,
  getErrorMessage,
  truncate,
} from "@/lib/utils";

const PROVIDER_TONE: Record<ProviderStatus, StatusTone> = {
  available: "success",
  degraded: "warning",
  cooldown: "warning",
  error: "danger",
  unknown: "muted",
};

function providerTone(status: string): StatusTone {
  return PROVIDER_TONE[status as ProviderStatus] ?? "muted";
}

function cooldownLeft(provider: ProviderMonitoring, nowMs: number): number {
  if (!provider.cooldown_until) return 0;
  return Math.max(0, provider.cooldown_until - nowMs / 1000);
}

function policyText(policy: MonitoringData["limits_policy"]): { title: string; body: string }[] {
  if (!policy) return [];
  if (typeof policy === "string") return [{ title: "Limits policy", body: policy }];
  const entries = Object.entries(policy).filter(([, value]) => typeof value === "string" && value.trim());
  return entries.map(([key, value]) => ({
    title: key
      .split("_")
      .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
      .join(" "),
    body: value as string,
  }));
}

/* ------------------------------------------------------------------ */
/* Small display pieces                                                */
/* ------------------------------------------------------------------ */

function StatCell({
  label,
  value,
  hint,
}: {
  label: string;
  value: React.ReactNode;
  hint?: string;
}) {
  return (
    <div className="rounded-lg border border-white/[0.06] bg-white/[0.02] px-3 py-2">
      <p className="text-[10px] font-semibold uppercase tracking-[0.1em] text-muted-foreground/70">{label}</p>
      <p className="mono-nums mt-1 truncate text-[14px] font-semibold text-slate-100">{value}</p>
      {hint ? <p className="mt-0.5 truncate text-[10.5px] text-muted-foreground/70">{hint}</p> : null}
    </div>
  );
}

function statusToneForCode(code: number): string {
  if (code === 0) return "border-rose-400/25 bg-rose-400/10 text-rose-200";
  if (code >= 200 && code < 300) return "border-emerald-400/25 bg-emerald-400/10 text-emerald-200";
  if (code === 429) return "border-amber-400/25 bg-amber-400/10 text-amber-200";
  if (code >= 400 && code < 500) return "border-orange-400/25 bg-orange-400/10 text-orange-200";
  if (code >= 500) return "border-rose-400/25 bg-rose-400/10 text-rose-200";
  return "border-white/[0.08] bg-white/[0.04] text-slate-300";
}

function codeLabel(code: number): string {
  if (code === 0) return "Network / timeout";
  return `HTTP ${code}`;
}

/* ------------------------------------------------------------------ */
/* Provider card                                                       */
/* ------------------------------------------------------------------ */

function ProviderCard({
  provider,
  nowMs,
  clearing,
  onClearCooldown,
}: {
  provider: ProviderMonitoring;
  nowMs: number;
  clearing: boolean;
  onClearCooldown: () => void;
}) {
  const remaining = cooldownLeft(provider, nowMs);
  const cooling = remaining > 0;
  const published = provider.provider_published;
  const reportedEntries = Object.entries(provider.provider_reported_headers ?? {});
  const totalAttempts = provider.status_counts.reduce((sum, item) => sum + item.count, 0);

  return (
    <Card className={cn("overflow-hidden", cooling && "border-amber-400/30")}>
      {cooling ? (
        <div aria-hidden="true" className="h-px w-full bg-gradient-to-r from-transparent via-amber-400/80 to-transparent" />
      ) : null}
      <CardHeader className="flex-row items-start justify-between gap-3">
        <div className="flex min-w-0 items-start gap-3">
          <div
            className={cn(
              "flex h-9 w-9 shrink-0 items-center justify-center rounded-xl border",
              provider.status === "available"
                ? "border-emerald-400/25 bg-emerald-400/10 text-emerald-300"
                : provider.status === "error"
                  ? "border-rose-400/25 bg-rose-400/10 text-rose-300"
                  : provider.status === "degraded" || provider.status === "cooldown"
                    ? "border-amber-400/25 bg-amber-400/10 text-amber-300"
                    : "border-white/[0.08] bg-white/[0.04] text-slate-400",
            )}
          >
            <Server className="h-4 w-4" />
          </div>
          <div className="min-w-0">
            <CardTitle className="truncate text-[14px]">{provider.provider}</CardTitle>
            <p className="mt-1 text-[11.5px] text-muted-foreground">
              {provider.enabled_accounts} of {provider.total_accounts} account
              {provider.total_accounts === 1 ? "" : "s"} enabled
            </p>
          </div>
        </div>
        <div className="flex shrink-0 flex-col items-end gap-1.5">
          <StatusBadge
            status={provider.status}
            label={humanizeStatus(provider.status)}
            tone={providerTone(provider.status)}
            pulse={provider.status === "available"}
          />
          {provider.last_status !== null ? (
            <span className="font-mono text-[10.5px] text-muted-foreground">
              last HTTP {provider.last_status}
            </span>
          ) : null}
        </div>
      </CardHeader>

      <CardContent className="space-y-4">
        {cooling ? (
          <div className="flex flex-col gap-2.5 rounded-lg border border-amber-400/25 bg-amber-400/[0.06] px-3 py-2.5 sm:flex-row sm:items-center sm:justify-between">
            <div className="flex items-start gap-2 text-[12px] text-amber-100">
              <TimerReset className="mt-0.5 h-4 w-4 shrink-0 text-amber-300" />
              <div>
                <p className="font-medium">
                  Cooling down — {formatCountdown(remaining)} left
                </p>
                <p className="mt-0.5 text-[11px] text-amber-100/75">
                  New requests fail fast with a clear error. The gateway does not switch accounts.
                </p>
              </div>
            </div>
            <Button variant="outline" size="sm" onClick={onClearCooldown} disabled={clearing} className="shrink-0">
              {clearing ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <RotateCcw className="h-3.5 w-3.5" />}
              Clear cooldown
            </Button>
          </div>
        ) : null}

        {provider.last_error ? (
          <div className="flex items-start gap-2 rounded-lg border border-rose-400/20 bg-rose-500/[0.05] px-3 py-2 text-[11.5px] leading-relaxed text-rose-100/90">
            <XCircle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-rose-300" />
            <span className="min-w-0 break-words">
              <span className="font-medium">Last error</span>
              <span className="ml-1.5 opacity-70">
                {provider.last_failure_at ? formatRelative(provider.last_failure_at, nowMs) : ""}
              </span>
              <span className="mt-0.5 block">{truncate(provider.last_error, 300)}</span>
            </span>
          </div>
        ) : null}

        <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-4">
          <StatCell
            label="Last success"
            value={provider.last_success_at ? formatRelative(provider.last_success_at, nowMs) : "Never"}
            hint={provider.last_success_at ? formatDateTime(provider.last_success_at) : "No successful request yet"}
          />
          <StatCell
            label="Avg latency"
            value={provider.avg_latency_ms !== null ? formatMs(provider.avg_latency_ms) : "—"}
            hint={provider.last_latency_ms !== null ? `Last ${formatMs(provider.last_latency_ms)}` : "No samples"}
          />
          <StatCell
            label="Current RPM / TPM"
            value={`${formatNumber(provider.current_rpm)} / ${formatTokens(provider.current_tpm)}`}
            hint="Last 60 seconds"
          />
          <StatCell
            label="Observed max RPM / TPM"
            value={`${formatNumber(provider.observed_max_rpm)} / ${formatTokens(provider.observed_max_tpm)}`}
            hint="Best 60s window on record"
          />
        </div>

        {/* Limits — clearly separated */}
        <div className="grid gap-2.5 lg:grid-cols-2">
          <div className="panel-inset p-3">
            <p className="section-label mb-2">Provider-published limits</p>
            {published.rpm === null && published.tpm === null ? (
              <p className="text-[11.5px] text-muted-foreground">
                Not entered — the console never invents limits.
              </p>
            ) : (
              <dl className="grid grid-cols-2 gap-2 text-[11.5px]">
                <div>
                  <dt className="text-muted-foreground">RPM</dt>
                  <dd className="mono-nums mt-0.5 text-slate-100">
                    {published.rpm === null ? "—" : formatNumber(published.rpm)}
                  </dd>
                </div>
                <div>
                  <dt className="text-muted-foreground">TPM</dt>
                  <dd className="mono-nums mt-0.5 text-slate-100">
                    {published.tpm === null ? "—" : formatTokens(published.tpm)}
                  </dd>
                </div>
              </dl>
            )}
            {published.source ? (
              <p className="mt-1.5 break-words text-[10.5px] text-muted-foreground/75">Source: {published.source}</p>
            ) : null}
          </div>
          <div className="panel-inset p-3">
            <p className="section-label mb-2">Provider-reported headers</p>
            {reportedEntries.length === 0 ? (
              <p className="text-[11.5px] text-muted-foreground">
                None observed. Only headers actually returned by the provider appear here.
              </p>
            ) : (
              <dl className="space-y-1 text-[11px]">
                {reportedEntries.slice(0, 8).map(([key, value]) => (
                  <div key={key} className="flex items-center justify-between gap-3">
                    <dt className="truncate font-mono text-muted-foreground">{key}</dt>
                    <dd className="mono-nums shrink-0 text-slate-200">{String(value)}</dd>
                  </div>
                ))}
              </dl>
            )}
          </div>
        </div>

        {/* Status distribution */}
        <div>
          <p className="section-label mb-2">HTTP status history · {formatNumber(totalAttempts)} attempts</p>
          {provider.status_counts.length === 0 ? (
            <p className="text-[11.5px] text-muted-foreground">No upstream attempts recorded yet.</p>
          ) : (
            <div className="flex flex-wrap gap-1.5">
              {provider.status_counts.map((item) => (
                <span
                  key={item.status}
                  className={cn(
                    "inline-flex items-center gap-1.5 rounded-md border px-2 py-1 font-mono text-[10.5px]",
                    statusToneForCode(item.status),
                  )}
                >
                  {codeLabel(item.status)}
                  <span className="font-semibold">× {formatNumber(item.count)}</span>
                </span>
              ))}
            </div>
          )}
        </div>

        {/* Attempt history + recent errors */}
        <div className="grid gap-2.5 lg:grid-cols-2">
          <div className="panel-inset overflow-hidden">
            <p className="section-label flex items-center gap-1.5 border-b border-white/[0.05] px-3 py-2">
              <HistoryIcon className="h-3 w-3" /> Recent attempts
            </p>
            {provider.status_history.length === 0 ? (
              <p className="px-3 py-3 text-[11.5px] text-muted-foreground">No attempts yet.</p>
            ) : (
              <ul className="max-h-52 divide-y divide-white/[0.04] overflow-y-auto">
                {provider.status_history.map((item, index) => (
                  <li key={`${item.ts}-${index}`} className="flex items-center gap-2 px-3 py-1.5 text-[11px]">
                    <span
                      className={cn(
                        "inline-flex w-[86px] shrink-0 justify-center rounded border px-1.5 py-0.5 font-mono text-[10px]",
                        statusToneForCode(item.status),
                      )}
                    >
                      {codeLabel(item.status)}
                    </span>
                    <span className="min-w-0 flex-1 truncate text-slate-300" title={item.error ?? item.model ?? undefined}>
                      {item.account_name ?? "—"}
                      {item.model ? <span className="text-muted-foreground"> · {item.model}</span> : null}
                    </span>
                    <span className="mono-nums shrink-0 text-muted-foreground">
                      {item.duration_ms !== null ? formatMs(item.duration_ms) : "—"}
                    </span>
                    <span className="shrink-0 text-muted-foreground/70" title={formatDateTime(item.ts)}>
                      {formatRelative(item.ts, nowMs)}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </div>

          <div className="panel-inset overflow-hidden">
            <p className="section-label flex items-center gap-1.5 border-b border-white/[0.05] px-3 py-2">
              <CircleAlert className="h-3 w-3" /> Recent errors
            </p>
            {provider.recent_errors.length === 0 ? (
              <p className="px-3 py-3 text-[11.5px] text-muted-foreground">No failed requests recorded.</p>
            ) : (
              <ul className="max-h-52 divide-y divide-white/[0.04] overflow-y-auto">
                {provider.recent_errors.map((item) => (
                  <li key={item.request_id} className="px-3 py-2 text-[11px]">
                    <div className="flex items-center gap-2">
                      <span
                        className={cn(
                          "inline-flex shrink-0 rounded border px-1.5 py-0.5 font-mono text-[10px]",
                          statusToneForCode(item.status),
                        )}
                      >
                        HTTP {item.status}
                      </span>
                      {item.error_code ? (
                        <span className="truncate font-mono text-[10px] text-muted-foreground">{item.error_code}</span>
                      ) : null}
                      <span className="ml-auto shrink-0 text-muted-foreground/70" title={formatDateTime(item.ts)}>
                        {formatRelative(item.ts, nowMs)}
                      </span>
                    </div>
                    {item.error ? (
                      <p className="mt-1 break-words leading-relaxed text-rose-100/85" title={item.error}>
                        {truncate(item.error, 180)}
                      </p>
                    ) : null}
                  </li>
                ))}
              </ul>
            )}
          </div>
        </div>
      </CardContent>
    </Card>
  );
}

/* ------------------------------------------------------------------ */
/* Account monitoring row                                              */
/* ------------------------------------------------------------------ */

function AccountMonitorCard({ account, nowMs }: { account: AccountMonitoring; nowMs: number }) {
  const hardStop = account.hard_stop;

  const quota = (used: number, limit: number | null) => {
    if (limit === null) return { pct: null as number | null, text: "No limit", over: false };
    const pct = limit > 0 ? Math.min(100, (used / limit) * 100) : 100;
    return { pct, text: `${formatTokens(used)} / ${formatTokens(limit)}`, over: used >= limit };
  };
  const daily = quota(account.observed.daily_tokens, account.configured.daily_tokens);
  const monthly = quota(account.observed.monthly_tokens, account.configured.monthly_tokens);

  return (
    <Card className={cn("overflow-hidden", account.is_active && "border-cyan-400/25", hardStop.active && "border-rose-400/35")}>
      <CardContent className="space-y-3.5 p-4">
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <h3 className="truncate text-[13.5px] font-semibold text-slate-50">{account.name}</h3>
              {account.is_active ? <Badge variant="default">Active</Badge> : null}
              {account.active_requests > 0 ? (
                <Badge variant="secondary" className="gap-1 border-emerald-400/30 bg-emerald-500/10 text-emerald-200">
                  <span aria-hidden="true" className="h-1.5 w-1.5 animate-pulse rounded-full bg-emerald-400" />
                  Pulling tokens
                </Badge>
              ) : null}
              {!account.enabled ? <Badge variant="secondary">Disabled</Badge> : null}
              {hardStop.active ? (
                <Badge variant="destructive" className="gap-1">
                  <ShieldAlert className="h-3 w-3" />
                  Hard stop
                </Badge>
              ) : null}
            </div>
            <p className="mt-1 truncate text-[11.5px] text-muted-foreground">
              {account.provider} · last success{" "}
              {account.last_success_at ? formatRelative(account.last_success_at, nowMs) : "never"}
              {account.last_latency_ms !== null ? ` · ${formatMs(account.last_latency_ms)}` : ""}
            </p>
          </div>
          <StatusBadge
            status={account.connection_status}
            label={
              account.connection_status === "connected"
                ? "Connected"
                : account.connection_status === "rate_limited"
                  ? "Rate limited"
                  : account.connection_status === "error"
                    ? "Error"
                    : "Not tested"
            }
            tone={
              account.connection_status === "connected"
                ? "success"
                : account.connection_status === "rate_limited"
                  ? "warning"
                  : account.connection_status === "error"
                    ? "danger"
                    : "muted"
            }
          />
        </div>

        {hardStop.active ? (
          <div className="flex items-start gap-2 rounded-lg border border-rose-400/25 bg-rose-500/[0.07] px-3 py-2 text-[11.5px] leading-relaxed text-rose-100">
            <ShieldAlert className="mt-0.5 h-3.5 w-3.5 shrink-0 text-rose-300" />
            <div className="min-w-0">
              <p className="break-words">{hardStop.reason ?? "A configured hard stop is active."}</p>
              {hardStop.resets_at ? (
                <p className="mt-0.5 text-[10.5px] opacity-80">Resets {formatDateTime(hardStop.resets_at)}</p>
              ) : null}
            </div>
          </div>
        ) : null}

        {account.provider_cooldown_remaining_seconds > 0 ? (
          <p className="flex items-center gap-1.5 text-[11.5px] text-amber-200/90">
            <TimerReset className="h-3.5 w-3.5" />
            Provider cooldown: {formatCountdown(account.provider_cooldown_remaining_seconds)} remaining
          </p>
        ) : null}

        <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-4">
          <StatCell
            label="Current RPM / TPM"
            value={`${formatNumber(account.observed.current_rpm)} / ${formatTokens(account.observed.current_tpm)}`}
            hint="Last 60s"
          />
          <StatCell
            label="Observed max"
            value={`${formatNumber(account.observed.observed_max_rpm)} / ${formatTokens(account.observed.observed_max_tpm)}`}
            hint="Peak 60s window"
          />
          <StatCell
            label="Configured limits"
            value={`${account.configured.rpm === null ? "—" : formatNumber(account.configured.rpm)} RPM / ${account.configured.tpm === null ? "—" : formatTokens(account.configured.tpm)} TPM`}
            hint="Hard stops set in Accounts"
          />
          <StatCell
            label="Published"
            value={`${account.provider_published.rpm === null ? "—" : formatNumber(account.provider_published.rpm)} RPM / ${account.provider_published.tpm === null ? "—" : formatTokens(account.provider_published.tpm)} TPM`}
            hint="Display only"
          />
        </div>

        <div className="grid gap-3 sm:grid-cols-2">
          <div>
            <div className="flex items-center justify-between text-[11px]">
              <span className="text-muted-foreground">Daily tokens</span>
              <span className="mono-nums text-slate-200">{daily.text}</span>
            </div>
            <Progress
              value={daily.pct ?? 0}
              className="mt-1.5"
              indicatorClassName={cn(daily.over ? "from-rose-400 to-rose-500" : "from-cyan-400 to-cyan-500")}
            />
          </div>
          <div>
            <div className="flex items-center justify-between text-[11px]">
              <span className="text-muted-foreground">Monthly tokens</span>
              <span className="mono-nums text-slate-200">{monthly.text}</span>
            </div>
            <Progress
              value={monthly.pct ?? 0}
              className="mt-1.5"
              indicatorClassName={cn(monthly.over ? "from-rose-400 to-rose-500" : "from-violet-400 to-violet-500")}
            />
          </div>
        </div>

        <p className="text-[10.5px] text-muted-foreground/75">
          {formatNumber(account.observed.request_count)} requests · {formatNumber(account.observed.error_count)} failed ·{" "}
          {formatNumber(account.observed.attempts)} upstream attempts · {formatTokens(account.observed.total_tokens)} total
          tokens
        </p>
      </CardContent>
    </Card>
  );
}

/* ------------------------------------------------------------------ */
/* Page                                                                */
/* ------------------------------------------------------------------ */

export function MonitoringPage() {
  const [data, setData] = React.useState<MonitoringData | null>(null);
  const [loading, setLoading] = React.useState(true);
  const [refreshing, setRefreshing] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);
  const [nowMs, setNowMs] = React.useState(() => Date.now());
  const [checking, setChecking] = React.useState(false);
  const [lastCheck, setLastCheck] = React.useState<{ ran: boolean; result: TestResult | null; message?: string } | null>(null);
  const [clearingProvider, setClearingProvider] = React.useState<string | null>(null);

  const load = React.useCallback(async (signal?: AbortSignal, silent = false) => {
    if (!silent) setRefreshing(true);
    try {
      const next = await monitoringApi.get(signal);
      if (signal?.aborted) return;
      setData(next);
      setError(null);
    } catch (err) {
      if (signal?.aborted) return;
      setError(getErrorMessage(err, "Could not load monitoring data."));
    } finally {
      if (signal?.aborted) return;
      setLoading(false);
      if (!silent) setRefreshing(false);
    }
  }, []);

  React.useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    return () => controller.abort();
  }, [load]);

  // Refresh counts/countdowns every 5s; tick the clock every second.
  React.useEffect(() => {
    const tick = window.setInterval(() => setNowMs(Date.now()), 1000);
    const poll = window.setInterval(() => {
      if (document.visibilityState === "visible") void load(undefined, true);
    }, 5000);
    return () => {
      window.clearInterval(tick);
      window.clearInterval(poll);
    };
  }, [load]);

  const handleHealthCheck = async () => {
    if (checking) return;
    setChecking(true);
    try {
      const response = await monitoringApi.healthCheck();
      setLastCheck(response);
      if (response.ran && response.result?.ok) {
        toast.success("Health check passed", {
          description: `The next active account replied in ${formatMs(response.result.latency_ms)}.`,
        });
      } else if (response.ran && response.result) {
        toast.error("Health check failed", {
          description: response.result.error ?? `Upstream returned HTTP ${response.result.status}.`,
        });
      } else {
        toast.info("Health check skipped", {
          description: response.message ?? "Add and activate an account to run health checks.",
        });
      }
      void load(undefined, true);
    } catch (err) {
      toast.error("Health check failed", { description: getErrorMessage(err) });
    } finally {
      setChecking(false);
    }
  };

  const handleClearCooldown = async (provider: string) => {
    if (clearingProvider) return;
    setClearingProvider(provider);
    try {
      await monitoringApi.clearCooldown(provider);
      toast.success(`Cooldown cleared for ${provider}`);
      await load(undefined, true);
    } catch (err) {
      toast.error("Could not clear the cooldown", { description: getErrorMessage(err) });
    } finally {
      setClearingProvider(null);
    }
  };

  const health = data?.health_checks ?? null;
  const policy = policyText(data?.limits_policy ?? "");
  const gatewayLimits = data?.gateway_limits ?? null;
  const providers = data?.providers ?? [];
  const accounts = data?.accounts ?? [];

  return (
    <div className="space-y-6">
      <PageHeader
        icon={Activity}
        eyebrow="Gateway"
        title="Monitoring"
        description="Provider health, cooldowns, observed limits and published rate-limit headers — measured from real traffic, never estimated."
        actions={
          <>
            <Button variant="outline" size="sm" onClick={() => void load()} disabled={refreshing}>
              <RefreshCw className={cn("h-3.5 w-3.5", refreshing && "animate-spin")} />
              Refresh
            </Button>
            <Button size="sm" onClick={() => void handleHealthCheck()} disabled={checking}>
              {checking ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <HeartPulse className="h-3.5 w-3.5" />}
              {checking ? "Checking…" : "Run health check"}
            </Button>
          </>
        }
      />

      {error ? (
        <div
          role="alert"
          className="flex flex-col items-start gap-3 rounded-xl border border-rose-400/25 bg-rose-500/[0.06] px-4 py-3 sm:flex-row sm:items-center sm:justify-between"
        >
          <div className="flex items-start gap-2.5 text-[12.5px] text-rose-200">
            <CircleAlert className="mt-0.5 h-4 w-4 shrink-0 text-rose-300" />
            <span>{error}</span>
          </div>
          <Button variant="outline" size="sm" onClick={() => void load()}>
            Try again
          </Button>
        </div>
      ) : null}

      {loading && !data ? (
        <div className="space-y-4">
          <Skeleton className="h-[120px] rounded-xl" />
          <Skeleton className="h-[420px] rounded-xl" />
          <Skeleton className="h-[260px] rounded-xl" />
        </div>
      ) : data ? (
        <>
          {/* Top strip: gateway limits + health checks */}
          <div className="grid gap-4 lg:grid-cols-[1.15fr_1fr]">
            <Card>
              <CardHeader className="pb-2">
                <CardTitle className="flex items-center gap-2 text-[13px]">
                  <Gauge className="h-4 w-4 text-cyan-300" />
                  Gateway admission limits
                </CardTitle>
              </CardHeader>
              <CardContent className="space-y-3">
                <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-4">
                  <StatCell
                    label="Gateway RPM"
                    value={gatewayLimits && gatewayLimits.gateway_rpm_limit > 0 ? `${formatNumber(gatewayLimits.gateway_rpm_limit)}/min` : "Unlimited"}
                    hint="Configured"
                  />
                  <StatCell
                    label="Gateway TPM"
                    value={gatewayLimits && gatewayLimits.gateway_tpm_limit > 0 ? `${formatTokens(gatewayLimits.gateway_tpm_limit)}/min` : "Unlimited"}
                    hint="Configured"
                  />
                  <StatCell
                    label="Concurrency"
                    value={gatewayLimits ? formatNumber(gatewayLimits.gateway_concurrency) : "—"}
                    hint="In-flight slots"
                  />
                  <StatCell
                    label="Max retries"
                    value={gatewayLimits ? formatNumber(gatewayLimits.max_retries) : "—"}
                    hint={gatewayLimits ? `Cooldown ${formatCountdown(gatewayLimits.provider_cooldown_seconds)}` : undefined}
                  />
                </div>
                <p className="flex items-start gap-2 rounded-lg border border-white/[0.06] bg-white/[0.02] px-3 py-2 text-[11.5px] leading-relaxed text-muted-foreground">
                  <Info className="mt-0.5 h-3.5 w-3.5 shrink-0 text-cyan-300/80" />
                  <span>
                    <span className="font-medium text-slate-300">Estimated limits: none.</span> The gateway enforces
                    only the limits you configure here and in Accounts. Provider limits are shown only when you enter
                    them or when the provider reports them in response headers.
                  </span>
                </p>
              </CardContent>
            </Card>

            <Card>
              <CardHeader className="flex-row items-start justify-between gap-2 pb-2">
                <CardTitle className="flex items-center gap-2 text-[13px]">
                  <HeartPulse className="h-4 w-4 text-emerald-300" />
                  Health checks
                </CardTitle>
                <StatusBadge
                  status={health?.enabled ? "active" : "disabled"}
                  label={health?.enabled ? `Every ${formatCountdown(health.interval_seconds)}` : "Disabled"}
                  tone={health?.enabled ? "success" : "muted"}
                />
              </CardHeader>
              <CardContent className="space-y-3">
                <dl className="grid grid-cols-2 gap-2.5 text-[11.5px] sm:grid-cols-3">
                  <div className="rounded-lg border border-white/[0.06] bg-white/[0.02] px-3 py-2">
                    <dt className="text-[10px] uppercase tracking-[0.1em] text-muted-foreground/70">Last run</dt>
                    <dd className="mt-1 text-slate-100">
                      {health?.last_run_at ? formatRelative(health.last_run_at, nowMs) : "Never"}
                    </dd>
                  </div>
                  <div className="rounded-lg border border-white/[0.06] bg-white/[0.02] px-3 py-2">
                    <dt className="text-[10px] uppercase tracking-[0.1em] text-muted-foreground/70">Last result</dt>
                    <dd className="mt-1 flex items-center gap-1.5 text-slate-100">
                      {health?.last_status === null || health?.last_status === undefined ? (
                        "—"
                      ) : health.last_status >= 200 && health.last_status < 300 ? (
                        <>
                          <CircleCheck className="h-3.5 w-3.5 text-emerald-300" /> HTTP {health.last_status}
                        </>
                      ) : (
                        <>
                          <XCircle className="h-3.5 w-3.5 text-rose-300" /> HTTP {health.last_status}
                        </>
                      )}
                    </dd>
                  </div>
                  <div className="rounded-lg border border-white/[0.06] bg-white/[0.02] px-3 py-2">
                    <dt className="text-[10px] uppercase tracking-[0.1em] text-muted-foreground/70">Scope</dt>
                    <dd className="mt-1 text-slate-100">
                      {health?.scope === "active_account" ? "Next active account (rotates)" : health?.scope ?? "—"}
                    </dd>
                  </div>
                </dl>
                {health?.last_error ? (
                  <p className="break-words rounded-lg border border-rose-400/20 bg-rose-500/[0.05] px-3 py-2 text-[11.5px] text-rose-100/90">
                    {truncate(health.last_error, 260)}
                  </p>
                ) : null}
                <p className="text-[11px] leading-relaxed text-muted-foreground/80">
                  Scheduled checks send a real <code className="font-mono">max_tokens=1</code> request to the next
                  active account in the rotation. They count as usage and appear in history. The interval is set in Settings; 0 disables the
                  scheduler.
                </p>
                {lastCheck ? (
                  <div
                    role="status"
                    className={cn(
                      "flex items-start gap-2 rounded-lg border px-3 py-2 text-[11.5px] leading-relaxed",
                      !lastCheck.ran
                        ? "border-amber-400/25 bg-amber-400/[0.06] text-amber-100"
                        : lastCheck.result?.ok
                          ? "border-emerald-400/25 bg-emerald-400/[0.06] text-emerald-100"
                          : "border-rose-400/25 bg-rose-500/[0.06] text-rose-100",
                    )}
                  >
                    {lastCheck.ran && lastCheck.result?.ok ? (
                      <CircleCheck className="mt-0.5 h-3.5 w-3.5 shrink-0 text-emerald-300" />
                    ) : (
                      <TriangleAlert className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                    )}
                    <span className="min-w-0 break-words">
                      {lastCheck.ran
                        ? lastCheck.result?.ok
                          ? `Manual health check passed: HTTP ${lastCheck.result.status} in ${formatMs(lastCheck.result.latency_ms)} via ${lastCheck.result.upstream_model ?? lastCheck.result.model ?? "an active account"}.`
                          : `Manual health check failed: ${lastCheck.result?.error ?? `HTTP ${lastCheck.result?.status ?? "?"}`}`
                        : lastCheck.message ?? "Health check did not run: no active account."}
                    </span>
                  </div>
                ) : null}
              </CardContent>
            </Card>
          </div>

          {/* Limits policy notes */}
          {policy.length > 0 ? (
            <div className="panel-inset grid gap-3 p-3.5 text-[11.5px] leading-relaxed text-muted-foreground sm:grid-cols-2 xl:grid-cols-4">
              {policy.map((entry) => (
                <div key={entry.title}>
                  <p className="section-label mb-1">{entry.title}</p>
                  <p>{entry.body}</p>
                </div>
              ))}
            </div>
          ) : null}

          {/* Providers */}
          <section aria-label="Providers" className="space-y-4">
            <div className="flex items-center justify-between gap-2">
              <h2 className="text-[13px] font-semibold uppercase tracking-[0.12em] text-muted-foreground/80">
                Providers
              </h2>
              <span className="text-[11px] text-muted-foreground/70">
                Updated {formatRelative(data.generated_at, nowMs)}
              </span>
            </div>
            {providers.length === 0 ? (
              <EmptyState
                compact
                icon={Server}
                title="No providers yet"
                description="Add a provider account to see availability, cooldowns, observed traffic and HTTP status history here."
              />
            ) : (
              <div className="grid gap-4 2xl:grid-cols-2">
                {providers.map((provider) => (
                  <ProviderCard
                    key={provider.provider}
                    provider={provider}
                    nowMs={nowMs}
                    clearing={clearingProvider === provider.provider}
                    onClearCooldown={() => void handleClearCooldown(provider.provider)}
                  />
                ))}
              </div>
            )}
          </section>

          {/* Accounts */}
          <section aria-label="Account limits and usage" className="space-y-4">
            <h2 className="text-[13px] font-semibold uppercase tracking-[0.12em] text-muted-foreground/80">
              Accounts — hard stops and observed usage
            </h2>
            {accounts.length === 0 ? (
              <EmptyState
                compact
                icon={FlaskConical}
                title="No accounts to monitor"
                description="Configured, published and observed limits for each account appear here once you add one."
              />
            ) : (
              <div className="grid gap-4 xl:grid-cols-2">
                {accounts.map((account) => (
                  <AccountMonitorCard key={account.id} account={account} nowMs={nowMs} />
                ))}
              </div>
            )}
          </section>
        </>
      ) : null}
    </div>
  );
}

export default MonitoringPage;
