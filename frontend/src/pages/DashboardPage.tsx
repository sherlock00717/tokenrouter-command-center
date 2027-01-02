import * as React from "react";
import { Link } from "react-router-dom";
import {
  Activity,
  ArrowUpRight,
  CheckCircle2,
  CircleAlert,
  Clock,
  Gauge,
  Layers,
  LayoutDashboard,
  Loader2,
  RefreshCw,
  Server,
  Sigma,
  TriangleAlert,
  XCircle,
  Zap,
} from "lucide-react";
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { PageHeader } from "@/components/shared/PageHeader";
import { EmptyState } from "@/components/shared/EmptyState";
import { TimeRangeSelect } from "@/components/shared/TimeRangeSelect";
import { ChartTooltip } from "@/components/shared/ChartTooltip";
import { ConnectionBadge, StatusBadge } from "@/components/shared/StatusBadge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { LiveFlowGraph } from "@/components/dashboard/LiveFlowGraph";
import { Skeleton } from "@/components/ui/skeleton";
import {
  CHART_COLORS,
  areaGradientId,
  chartAnimationProps,
  chartAxisProps,
  chartGridProps,
  chartMargin,
  formatChartTime,
  formatCountTick,
  formatLatencyTick,
  formatRateTick,
  formatTokenTick,
  rangeLabel,
  rangeShortLabel,
  timeAxisTicks,
  tooltipWrapperStyle,
  withAlpha,
  type TimeRangeOption,
} from "@/lib/chart";
import { stateApi, accountsApi } from "@/lib/api";
import { toast } from "sonner";
import type { DashboardState, RangeMinutes, SeriesPoint, Settings } from "@/lib/types";
import {
  cn,
  formatCountdown,
  formatMs,
  formatNumber,
  formatPercent,
  formatRelative,
  formatTokens,
  formatUptime,
  getErrorMessage,
} from "@/lib/utils";

/* ------------------------------------------------------------------ */
/* Live-data hook: initial fetch + SSE stream                          */
/* ------------------------------------------------------------------ */

type StreamStatus = "connecting" | "live" | "reconnecting" | "polling";

function useDashboardState(minutes: RangeMinutes) {
  const [state, setState] = React.useState<DashboardState | null>(null);
  const [error, setError] = React.useState<string | null>(null);
  const [loading, setLoading] = React.useState(true);
  const [streamStatus, setStreamStatus] = React.useState<StreamStatus>("connecting");
  const [lastEventAt, setLastEventAt] = React.useState<number | null>(null);
  const stateRef = React.useRef<DashboardState | null>(null);
  const hasDataRef = React.useRef(false);

  const applyState = React.useCallback((next: DashboardState) => {
    stateRef.current = next;
    hasDataRef.current = true;
    setState(next);
    setError(null);
    setLoading(false);
    setLastEventAt(Date.now());
  }, []);

  // Initial snapshot on range change (SSE also sends immediately, this covers errors/fallbacks).
  React.useEffect(() => {
    const controller = new AbortController();
    setLoading((prev) => (hasDataRef.current ? prev : true));
    stateApi
      .get(minutes, controller.signal)
      .then((next) => {
        if (!controller.signal.aborted) applyState(next);
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted) return;
        if (!hasDataRef.current) {
          setLoading(false);
          setError(getErrorMessage(err, "Could not load the dashboard state."));
        }
      });
    return () => controller.abort();
  }, [minutes, applyState]);

  // SSE stream with EventSource (cookie-authenticated, auto reconnects).
  React.useEffect(() => {
    if (typeof window === "undefined" || typeof EventSource === "undefined") {
      setStreamStatus("polling");
      return;
    }
    let source: EventSource | null = null;
    let pollTimer: number | null = null;
    let closed = false;

    const startPolling = () => {
      if (pollTimer !== null) return;
      pollTimer = window.setInterval(() => {
        stateApi
          .get(minutes)
          .then((next) => {
            if (!closed) applyState(next);
          })
          .catch(() => {
            /* keep last state; the next tick retries */
          });
      }, 4000);
    };

    const connect = () => {
      if (closed) return;
      setStreamStatus((prev) => (prev === "live" ? "reconnecting" : "connecting"));
      source = new EventSource(stateApi.eventsUrl(minutes), { withCredentials: true });

      source.addEventListener("metrics", (event) => {
        if (closed) return;
        try {
          const payload = JSON.parse((event as MessageEvent<string>).data) as DashboardState;
          if (payload && payload.stats && Array.isArray(payload.series)) {
            applyState(payload);
            setStreamStatus("live");
          }
        } catch {
          /* ignore malformed frame */
        }
      });

      source.onopen = () => {
        if (!closed) setStreamStatus("live");
      };

      source.onerror = () => {
        if (closed) return;
        setStreamStatus("reconnecting");
        // EventSource retries on its own; fall back to gentle polling if it gives up.
        if (source && source.readyState === EventSource.CLOSED) {
          startPolling();
        }
      };
    };

    connect();

    return () => {
      closed = true;
      if (pollTimer !== null) window.clearInterval(pollTimer);
      source?.close();
    };
  }, [minutes, applyState]);

  const refresh = React.useCallback(async () => {
    try {
      const next = await stateApi.get(minutes);
      applyState(next);
    } catch (err) {
      setError(getErrorMessage(err, "Could not refresh the dashboard state."));
    }
  }, [minutes, applyState]);

  return { state, error, loading, streamStatus, lastEventAt, refresh };
}

/* ------------------------------------------------------------------ */
/* Stat tiles                                                          */
/* ------------------------------------------------------------------ */

interface Tile {
  key: string;
  label: string;
  value: string;
  hint?: string;
  icon: React.ComponentType<{ className?: string }>;
  tone: "cyan" | "emerald" | "rose" | "amber" | "violet" | "slate";
  wide?: boolean;
}

const TONE_TEXT: Record<Tile["tone"], string> = {
  cyan: "text-pink-300",
  emerald: "text-emerald-300",
  rose: "text-rose-300",
  amber: "text-amber-300",
  violet: "text-violet-300",
  slate: "text-slate-300",
};

const TONE_TILE: Record<Tile["tone"], string> = {
  cyan: "border-pink-400/20 bg-pink-400/[0.08]",
  emerald: "border-emerald-400/20 bg-emerald-400/[0.08]",
  rose: "border-rose-400/20 bg-rose-400/[0.08]",
  amber: "border-amber-400/20 bg-amber-400/[0.08]",
  violet: "border-violet-400/20 bg-violet-400/[0.08]",
  slate: "border-white/[0.08] bg-white/[0.04]",
};

function StatTile({ tile }: { tile: Tile }) {
  const Icon = tile.icon;
  return (
    <div className="glass-panel glass-panel-hover hover-lift p-4">
      <div className="flex items-start justify-between gap-2">
        <p className="text-[11px] font-medium uppercase tracking-[0.1em] text-muted-foreground/80">
          {tile.label}
        </p>
        <span
          className={cn(
            "flex h-7 w-7 shrink-0 items-center justify-center rounded-lg border",
            TONE_TILE[tile.tone],
            TONE_TEXT[tile.tone],
          )}
        >
          <Icon className="h-3.5 w-3.5" />
        </span>
      </div>
      <p className="mono-nums mt-2 text-[24px] font-semibold leading-none tracking-[-0.03em] text-slate-50">
        {tile.value}
      </p>
      {tile.hint ? (
        <p className="mt-2 truncate text-[11px] leading-relaxed text-muted-foreground/80" title={tile.hint}>
          {tile.hint}
        </p>
      ) : null}
    </div>
  );
}

function buildTiles(state: DashboardState): Tile[] {
  const s = state.stats;
  const settings = state.settings;
  const rpmLimit = settings?.gateway_rpm_limit ?? 0;
  const tpmLimit = settings?.gateway_tpm_limit ?? 0;
  return [
    {
      key: "total",
      label: "Total requests",
      value: formatNumber(s.total_requests),
      hint: `Gateway ${formatNumber(s.gateway_requests)} · Test ${formatNumber(s.test_requests)} · Health ${formatNumber(s.health_requests)}`,
      icon: Layers,
      tone: "cyan",
    },
    {
      key: "successful",
      label: "Successful requests",
      value: formatNumber(s.successful_requests),
      hint: s.success_rate === null ? "No completed requests yet" : `${formatPercent(s.success_rate, 1)} success rate`,
      icon: CheckCircle2,
      tone: "emerald",
    },
    {
      key: "failed",
      label: "Failed requests",
      value: formatNumber(s.failed_requests),
      hint: `${formatNumber(s.failed_requests)} of ${formatNumber(s.total_requests)} completed`,
      icon: XCircle,
      tone: s.failed_requests > 0 ? "rose" : "slate",
    },
    {
      key: "429",
      label: "HTTP 429 errors",
      value: formatNumber(s.http_429_errors),
      hint: "Rate-limited or quota-blocked responses",
      icon: TriangleAlert,
      tone: s.http_429_errors > 0 ? "amber" : "slate",
    },
    {
      key: "5xx",
      label: "HTTP 5xx errors",
      value: formatNumber(s.http_5xx_errors),
      hint: "Upstream and gateway server errors",
      icon: CircleAlert,
      tone: s.http_5xx_errors > 0 ? "rose" : "slate",
    },
    {
      key: "input",
      label: "Total input tokens",
      value: formatTokens(s.input_tokens, { precise: true }),
      hint: `${formatTokens(s.input_tokens)} prompt tokens`,
      icon: ArrowUpRight,
      tone: "violet",
    },
    {
      key: "output",
      label: "Total output tokens",
      value: formatTokens(s.output_tokens, { precise: true }),
      hint: `${formatTokens(s.output_tokens)} completion tokens`,
      icon: Zap,
      tone: "emerald",
    },
    {
      key: "tokens",
      label: "Total tokens processed",
      value: formatTokens(s.total_tokens, { precise: true }),
      hint: "Input + output across completed requests",
      icon: Sigma,
      tone: "cyan",
    },
    {
      key: "latency",
      label: "Average response time",
      value: formatMs(s.avg_response_time_ms),
      hint: "Arrival to completion, including queue and retries",
      icon: Clock,
      tone: "violet",
    },
    {
      key: "rpm",
      label: "Current requests / min",
      value: formatNumber(s.current_rpm),
      hint: rpmLimit > 0 ? `Gateway limit ${formatNumber(rpmLimit)}/min` : "Gateway limit: unlimited",
      icon: Activity,
      tone: "cyan",
    },
    {
      key: "tpm",
      label: "Current tokens / min",
      value: formatTokens(s.current_tpm, { precise: true }),
      hint: tpmLimit > 0 ? `Gateway limit ${formatTokens(tpmLimit)}/min` : "Gateway limit: unlimited",
      icon: Gauge,
      tone: "violet",
    },
    {
      key: "active",
      label: "Current active requests",
      value: formatNumber(s.active_requests),
      hint: `Concurrency limit ${formatNumber(settings?.gateway_concurrency ?? 0)} · ${formatNumber(s.queued_requests)} queued`,
      icon: Server,
      tone: s.active_requests > 0 ? "emerald" : "slate",
    },
    {
      key: "uptime",
      label: "Estimated uptime",
      value: formatPercent(s.estimated_uptime_pct, 1),
      hint: `Process up ${formatUptime(s.uptime_seconds)} · 24h heartbeat estimate`,
      icon: RefreshCw,
      tone: s.estimated_uptime_pct >= 99 ? "emerald" : "amber",
    },
  ];
}

/* ------------------------------------------------------------------ */
/* Charts                                                              */
/* ------------------------------------------------------------------ */

interface ChartCardProps {
  title: string;
  subtitle: string;
  total?: string;
  points: SeriesPoint[];
  range: RangeMinutes;
  children: React.ReactNode;
}

function ChartCard({ title, subtitle, total, points, children }: ChartCardProps) {
  const hasActivity = points.some(
    (p) =>
      p.requests > 0 ||
      p.total_tokens > 0 ||
      p.avg_latency_ms > 0 ||
      p.http_429 > 0 ||
      p.tokens_per_minute > 0,
  );
  return (
    <Card className="overflow-hidden">
      <CardHeader className="flex-row items-start justify-between gap-3 pb-2">
        <div className="min-w-0">
          <CardTitle className="text-[13px]">{title}</CardTitle>
          <p className="mt-1 text-[11.5px] text-muted-foreground">{subtitle}</p>
        </div>
        {total ? (
          <span className="mono-nums shrink-0 rounded-md border border-white/[0.07] bg-white/[0.03] px-2 py-1 text-[11px] text-slate-300">
            {total}
          </span>
        ) : null}
      </CardHeader>
      <CardContent className="pt-1">
        <div className="relative h-[232px] w-full">
          {children}
          {!hasActivity ? (
            <div className="pointer-events-none absolute inset-0 flex items-center justify-center">
              <span className="rounded-full border border-white/[0.07] bg-[#0a0c12]/85 px-3 py-1 text-[11px] text-muted-foreground backdrop-blur">
                No traffic in this range yet
              </span>
            </div>
          ) : null}
        </div>
      </CardContent>
    </Card>
  );
}

function chartSeriesConfig(points: SeriesPoint[], range: RangeMinutes) {
  const ticks = timeAxisTicks(points, 6);
  return {
    ticks,
    tickFormatter: (value: number) => formatChartTime(value, range),
  };
}

/* ------------------------------------------------------------------ */
/* Page                                                                */
/* ------------------------------------------------------------------ */

export function DashboardPage() {
  const [range, setRange] = React.useState<RangeMinutes>(60);
  const { state, error, loading, streamStatus, refresh } = useDashboardState(range);

  // Keep a ticking clock for relative times / countdowns.
  const [nowMs, setNowMs] = React.useState(() => Date.now());
  React.useEffect(() => {
    const id = window.setInterval(() => setNowMs(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, []);

  const settings: Settings | null = state?.settings ?? null;
  const activeAccounts = (state?.accounts ?? []).filter((a) => a.is_active && a.enabled);
  const activeAccount = state?.active_account ?? activeAccounts[0] ?? null;
  const keepAliveUntil = activeAccount?.last_success_at ?? null;

  const tiles = state ? buildTiles(state) : [];

  const series = state?.series ?? [];
  const axis = chartSeriesConfig(series, range);
  const rangeOptions: TimeRangeOption[] = React.useMemo(
    () =>
      [
        { value: 5 as RangeMinutes, label: "5m", name: "Last 5 minutes" },
        { value: 15 as RangeMinutes, label: "15m", name: "Last 15 minutes" },
        { value: 60 as RangeMinutes, label: "1h", name: "Last hour" },
        { value: 1440 as RangeMinutes, label: "24h", name: "Last 24 hours" },
        { value: 10080 as RangeMinutes, label: "7d", name: "Last 7 days" },
        { value: 43200 as RangeMinutes, label: "30d", name: "Last 30 days" },
      ] satisfies TimeRangeOption[],
    [],
  );

  const headerActions = (
    <>
      <span
        className={cn(
          "inline-flex h-8 items-center gap-1.5 rounded-full border px-2.5 text-[11px] font-medium",
          streamStatus === "live"
            ? "border-emerald-400/25 bg-emerald-400/[0.08] text-emerald-300"
            : "border-amber-400/25 bg-amber-400/[0.08] text-amber-300",
        )}
        role="status"
      >
        {streamStatus === "live" ? (
          <span className="relative flex h-1.5 w-1.5">
            <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-emerald-400 opacity-60" />
            <span className="relative inline-flex h-1.5 w-1.5 rounded-full bg-emerald-400" />
          </span>
        ) : (
          <Loader2 className="h-3 w-3 animate-spin" />
        )}
        {streamStatus === "live" ? "Live" : streamStatus === "polling" ? "Auto-refresh" : "Connecting"}
      </span>
      <TimeRangeSelect value={range} onChange={setRange} ranges={rangeOptions} />
      <Button
        type="button"
        variant="outline"
        size="sm"
        onClick={() => void refresh()}
        aria-label="Refresh dashboard"
        className="h-8 px-2.5"
      >
        <RefreshCw className={cn("h-3.5 w-3.5", loading && "animate-spin")} />
      </Button>
    </>
  );

  return (
    <div className="space-y-6">
      <PageHeader
        icon={LayoutDashboard}
        eyebrow="Overview"
        title="Dashboard"
        description="Live request volume, token throughput, latency and gateway health — streamed from the local gateway every two seconds. Highlights: active, idle, and error graph states."
        actions={headerActions}
      />

      {error && !state ? (
        <Card className="border-rose-400/25">
          <CardContent className="flex flex-col items-start gap-3 p-5 sm:flex-row sm:items-center sm:justify-between">
            <div className="flex items-start gap-3">
              <CircleAlert className="mt-0.5 h-4 w-4 shrink-0 text-rose-300" />
              <div>
                <p className="text-sm font-medium text-rose-200">Can't load dashboard data</p>
                <p className="mt-1 text-xs text-muted-foreground">{error}</p>
              </div>
            </div>
            <Button type="button" variant="outline" size="sm" onClick={() => void refresh()}>
              <RefreshCw className="h-3.5 w-3.5" />
              Try again
            </Button>
          </CardContent>
        </Card>
      ) : null}

      {loading && !state ? (
        <DashboardSkeleton />
      ) : state ? (
        <>
          {/* Hero strip: success rate + active route + queue */}
          <div className="grid gap-4 lg:grid-cols-[1.15fr_1fr_1fr]">
            <Card className="relative overflow-hidden">
              <div
                aria-hidden="true"
                className="pointer-events-none absolute -right-16 -top-20 h-56 w-56 rounded-full bg-pink-400/10 blur-3xl"
              />
              <CardContent className="relative flex h-full flex-col justify-between gap-4 p-5">
                <div className="flex items-center justify-between gap-2">
                  <p className="section-label">Success rate</p>
                  <StatusBadge
                    status={streamStatus === "live" ? "live" : "degraded"}
                    label={streamStatus === "live" ? "Streaming" : "Reconnecting"}
                    tone={streamStatus === "live" ? "info" : "warning"}
                    pulse={streamStatus === "live"}
                  />
                </div>
                <div>
                  <p className="mono-nums text-[44px] font-semibold leading-none tracking-[-0.04em] text-slate-50">
                    {state.stats.success_rate === null
                      ? "—"
                      : formatPercent(state.stats.success_rate, 1)}
                  </p>
                  <p className="mt-2 text-xs text-muted-foreground">
                    {state.stats.success_rate === null
                      ? "No completed requests yet. Send a request to the gateway to see live numbers."
                      : `${formatNumber(state.stats.successful_requests)} successful of ${formatNumber(state.stats.total_requests)} completed · ${formatNumber(state.stats.failed_requests)} failed`}
                  </p>
                </div>
                <div className="flex items-center gap-2 text-[11px] text-muted-foreground/80">
                  <Clock className="h-3.5 w-3.5 text-pink-300/80" />
                  Up {formatUptime(state.stats.uptime_seconds)} · updated {formatRelative(state.generated_at, nowMs)}
                </div>
              </CardContent>
            </Card>

            {/* Active route */}
            <Card>
              <CardContent className="flex h-full flex-col justify-between gap-3 p-5">
                <div className="flex items-center justify-between gap-2">
                  <p className="section-label">Active rotation</p>
                  <Button asChild variant="ghost" size="sm" className="h-7 px-2 text-[11px]">
                    <Link to="/accounts">
                      Accounts
                      <ArrowUpRight className="h-3 w-3" />
                    </Link>
                  </Button>
                </div>
                {activeAccount ? (
                  <div className="min-w-0">
                    <div className="flex items-center gap-2">
                      <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-pink-400/25 bg-pink-400/10 text-pink-300">
                        <Server className="h-4 w-4" />
                      </span>
                      <div className="min-w-0">
                        <p className="truncate text-sm font-semibold text-slate-100">
                          {activeAccount.name}
                          {activeAccounts.length > 1 ? ` + ${activeAccounts.length - 1} more` : ""}
                        </p>
                        <p className="truncate font-mono text-[11px] text-muted-foreground">
                          {activeAccount.provider} · {activeAccount.model}
                        </p>
                      </div>
                    </div>
                    <div className="mt-3 flex flex-wrap items-center gap-2">
                      <ConnectionBadge status={activeAccount.connection_status} />
                      <span className="text-[11px] text-muted-foreground">
                        {activeAccounts.length} active · Last success {formatRelative(keepAliveUntil, nowMs)}
                      </span>
                    </div>
                  </div>
                ) : (
                  <EmptyState
                    compact
                    icon={Server}
                    title="No active account"
                    description="Add an account and activate it. Requests return 503 until then."
                    action={
                      <Button asChild size="sm">
                        <Link to="/accounts">Add account</Link>
                      </Button>
                    }
                  />
                )}
                <p className="text-[11px] leading-relaxed text-muted-foreground/75">
                  Requests spread round-robin across active accounts for the requested model. One request never
                  switches accounts.
                </p>
              </CardContent>
            </Card>

            {/* Queue / limits */}
            <Card>
              <CardContent className="flex h-full flex-col justify-between gap-3 p-5">
                <div className="flex items-center justify-between gap-2">
                  <p className="section-label">In-flight &amp; limits</p>
                  <Button asChild variant="ghost" size="sm" className="h-7 px-2 text-[11px]">
                    <Link to="/settings">
                      Settings
                      <ArrowUpRight className="h-3 w-3" />
                    </Link>
                  </Button>
                </div>
                <div className="grid grid-cols-2 gap-3">
                  <div className="panel-inset p-3">
                    <p className="text-[10.5px] uppercase tracking-[0.1em] text-muted-foreground/75">
                      Active
                    </p>
                    <p className="mono-nums mt-1 text-xl font-semibold text-slate-50">
                      {formatNumber(state.queue.active)}
                      <span className="ml-1 text-xs font-normal text-muted-foreground">
                        / {formatNumber(state.queue.concurrency_limit)}
                      </span>
                    </p>
                  </div>
                  <div className="panel-inset p-3">
                    <p className="text-[10.5px] uppercase tracking-[0.1em] text-muted-foreground/75">
                      Queued
                    </p>
                    <p className="mono-nums mt-1 text-xl font-semibold text-slate-50">
                      {formatNumber(state.queue.queued)}
                    </p>
                  </div>
                </div>
                <dl className="space-y-1.5 text-[11.5px]">
                  <div className="flex items-center justify-between gap-2">
                    <dt className="text-muted-foreground">Gateway RPM limit</dt>
                    <dd className="mono-nums text-slate-200">
                      {settings && settings.gateway_rpm_limit > 0
                        ? `${formatNumber(settings.gateway_rpm_limit)} / min`
                        : "Unlimited"}
                    </dd>
                  </div>
                  <div className="flex items-center justify-between gap-2">
                    <dt className="text-muted-foreground">Gateway TPM limit</dt>
                    <dd className="mono-nums text-slate-200">
                      {settings && settings.gateway_tpm_limit > 0
                        ? `${formatTokens(settings.gateway_tpm_limit)} / min`
                        : "Unlimited"}
                    </dd>
                  </div>
                  <div className="flex items-center justify-between gap-2">
                    <dt className="text-muted-foreground">Queue timeout</dt>
                    <dd className="mono-nums text-slate-200">
                      {settings ? formatCountdown(settings.queue_timeout_seconds) : "—"}
                    </dd>
                  </div>
                  <div className="flex items-center justify-between gap-2">
                    <dt className="text-muted-foreground">Range</dt>
                    <dd className="text-slate-200">
                      {rangeLabel(range)} · {rangeShortLabel(range)} buckets of{" "}
                      {state.bucket_seconds}s
                    </dd>
                  </div>
                </dl>
              </CardContent>
            </Card>
          </div>

          {/* Live account flow graph */}
          <LiveFlowGraph state={state} nowMs={nowMs} />

          {/* Account recovery */}
          <Card>
            <CardContent className="flex flex-col gap-3 p-5 sm:flex-row sm:items-center sm:justify-between">
              <div>
                <p className="section-label">Account recovery</p>
                <p className="mt-1 text-xs text-muted-foreground">
                  Clear cooldowns for errored or rate-limited accounts, or switch them to Tor.
                </p>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  onClick={async () => {
                    try {
                      const res = await accountsApi.retryErrored();
                      toast.success(`Retried ${res.updated} account${res.updated === 1 ? "" : "s"}`);
                      void refresh();
                    } catch (err) {
                      toast.error("Could not retry accounts", { description: getErrorMessage(err) });
                    }
                  }}
                >
                  Retry errored accounts
                </Button>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  onClick={async () => {
                    try {
                      const res = await accountsApi.switchToTor();
                      toast.success(`Switched ${res.updated} account${res.updated === 1 ? "" : "s"} to Tor`);
                      void refresh();
                    } catch (err) {
                      toast.error("Could not switch accounts to Tor", { description: getErrorMessage(err) });
                    }
                  }}
                >
                  Switch errored accounts to Tor
                </Button>
              </div>
            </CardContent>
          </Card>

          {/* Stat tiles */}
          <section aria-label="Live statistics" className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
            {tiles.map((tile) => (
              <StatTile key={tile.key} tile={tile} />
            ))}
            <div className="glass-panel relative overflow-hidden p-4 sm:col-span-2 xl:col-span-4">
              <div className="grid gap-4 sm:grid-cols-3">
                <LimitMeter
                  label="RPM usage"
                  value={state.stats.current_rpm}
                  limit={settings?.gateway_rpm_limit ?? 0}
                  format={(v) => `${formatNumber(v)} / min`}
                />
                <LimitMeter
                  label="TPM usage"
                  value={state.stats.current_tpm}
                  limit={settings?.gateway_tpm_limit ?? 0}
                  format={(v) => `${formatTokens(v)} / min`}
                  tone="violet"
                />
                <LimitMeter
                  label="Concurrency"
                  value={state.queue.active}
                  limit={state.queue.concurrency_limit}
                  format={(v) => `${formatNumber(v)} active`}
                  tone="emerald"
                />
              </div>
            </div>
          </section>

          {/* Charts */}
          <section aria-label="Traffic charts" className="grid gap-4 xl:grid-cols-2">
            <ChartCard
              title="Requests over time"
              subtitle={`${rangeLabel(range)} · total requests per bucket`}
              total={`${formatNumber(state.stats.total_requests)} all-time`}
              points={series}
              range={range}
            >
              <ResponsiveContainer width="100%" height="100%">
                <AreaChart data={series} margin={chartMargin}>
                  <defs>
                    <linearGradient id={areaGradientId("requests")} x1="0" y1="0" x2="0" y2="1">
                      <stop offset="0%" stopColor={CHART_COLORS.cyan} stopOpacity={0.38} />
                      <stop offset="100%" stopColor={CHART_COLORS.cyan} stopOpacity={0.02} />
                    </linearGradient>
                  </defs>
                  <CartesianGrid {...chartGridProps} />
                  <XAxis
                    dataKey="ts"
                    {...chartAxisProps}
                    ticks={axis.ticks}
                    tickFormatter={axis.tickFormatter}
                    minTickGap={16}
                  />
                  <YAxis
                    {...chartAxisProps}
                    width={46}
                    allowDecimals={false}
                    tickFormatter={formatCountTick}
                  />
                  <Tooltip
                    wrapperStyle={tooltipWrapperStyle}
                    cursor={{ stroke: CHART_COLORS.cursor, strokeDasharray: "3 4" }}
                    content={
                      <ChartTooltip
                        rangeMinutes={range}
                        series={[
                          { key: "requests", name: "Requests", color: CHART_COLORS.cyan },
                        ]}
                      />
                    }
                  />
                  <Area
                    type="monotone"
                    dataKey="requests"
                    name="Requests"
                    stroke={CHART_COLORS.cyan}
                    strokeWidth={2}
                    fill={`url(#${areaGradientId("requests")})`}
                    dot={false}
                    activeDot={{ r: 3, strokeWidth: 0, fill: CHART_COLORS.cyanSoft }}
                    {...chartAnimationProps}
                  />
                </AreaChart>
              </ResponsiveContainer>
            </ChartCard>

            <ChartCard
              title="Successful vs failed"
              subtitle={`${rangeLabel(range)} · completed requests by outcome`}
              total={`${formatNumber(state.stats.successful_requests)} ok · ${formatNumber(state.stats.failed_requests)} failed`}
              points={series}
              range={range}
            >
              <ResponsiveContainer width="100%" height="100%">
                <LineChart data={series} margin={chartMargin}>
                  <CartesianGrid {...chartGridProps} />
                  <XAxis
                    dataKey="ts"
                    {...chartAxisProps}
                    ticks={axis.ticks}
                    tickFormatter={axis.tickFormatter}
                    minTickGap={16}
                  />
                  <YAxis
                    {...chartAxisProps}
                    width={46}
                    allowDecimals={false}
                    tickFormatter={formatCountTick}
                  />
                  <Tooltip
                    wrapperStyle={tooltipWrapperStyle}
                    cursor={{ stroke: CHART_COLORS.cursor, strokeDasharray: "3 4" }}
                    content={
                      <ChartTooltip
                        rangeMinutes={range}
                        series={[
                          { key: "successful", name: "Successful", color: CHART_COLORS.emerald },
                          { key: "failed", name: "Failed", color: CHART_COLORS.rose },
                        ]}
                      />
                    }
                  />
                  <Line
                    type="monotone"
                    dataKey="successful"
                    name="Successful"
                    stroke={CHART_COLORS.emerald}
                    strokeWidth={2}
                    dot={false}
                    activeDot={{ r: 3, strokeWidth: 0, fill: CHART_COLORS.emerald }}
                    {...chartAnimationProps}
                  />
                  <Line
                    type="monotone"
                    dataKey="failed"
                    name="Failed"
                    stroke={CHART_COLORS.rose}
                    strokeWidth={2}
                    dot={false}
                    activeDot={{ r: 3, strokeWidth: 0, fill: CHART_COLORS.rose }}
                    {...chartAnimationProps}
                  />
                </LineChart>
              </ResponsiveContainer>
            </ChartCard>

            <ChartCard
              title="Input vs output tokens"
              subtitle={`${rangeLabel(range)} · prompt and completion tokens per bucket`}
              total={`${formatTokens(state.stats.total_tokens)} all-time`}
              points={series}
              range={range}
            >
              <ResponsiveContainer width="100%" height="100%">
                <AreaChart data={series} margin={chartMargin}>
                  <defs>
                    <linearGradient id={areaGradientId("input")} x1="0" y1="0" x2="0" y2="1">
                      <stop offset="0%" stopColor={CHART_COLORS.violet} stopOpacity={0.32} />
                      <stop offset="100%" stopColor={CHART_COLORS.violet} stopOpacity={0.02} />
                    </linearGradient>
                    <linearGradient id={areaGradientId("output")} x1="0" y1="0" x2="0" y2="1">
                      <stop offset="0%" stopColor={CHART_COLORS.emerald} stopOpacity={0.3} />
                      <stop offset="100%" stopColor={CHART_COLORS.emerald} stopOpacity={0.02} />
                    </linearGradient>
                  </defs>
                  <CartesianGrid {...chartGridProps} />
                  <XAxis
                    dataKey="ts"
                    {...chartAxisProps}
                    ticks={axis.ticks}
                    tickFormatter={axis.tickFormatter}
                    minTickGap={16}
                  />
                  <YAxis {...chartAxisProps} width={50} tickFormatter={formatTokenTick} />
                  <Tooltip
                    wrapperStyle={tooltipWrapperStyle}
                    cursor={{ stroke: CHART_COLORS.cursor, strokeDasharray: "3 4" }}
                    content={
                      <ChartTooltip
                        rangeMinutes={range}
                        showTotal
                        totalLabel="Total tokens"
                        series={[
                          { key: "input_tokens", name: "Input tokens", color: CHART_COLORS.violet },
                          { key: "output_tokens", name: "Output tokens", color: CHART_COLORS.emerald },
                        ]}
                      />
                    }
                  />
                  <Area
                    type="monotone"
                    dataKey="input_tokens"
                    name="Input tokens"
                    stroke={CHART_COLORS.violet}
                    strokeWidth={2}
                    fill={`url(#${areaGradientId("input")})`}
                    dot={false}
                    activeDot={{ r: 3, strokeWidth: 0, fill: CHART_COLORS.violet }}
                    {...chartAnimationProps}
                  />
                  <Area
                    type="monotone"
                    dataKey="output_tokens"
                    name="Output tokens"
                    stroke={CHART_COLORS.emerald}
                    strokeWidth={2}
                    fill={`url(#${areaGradientId("output")})`}
                    dot={false}
                    activeDot={{ r: 3, strokeWidth: 0, fill: CHART_COLORS.emerald }}
                    {...chartAnimationProps}
                  />
                </AreaChart>
              </ResponsiveContainer>
            </ChartCard>

            <ChartCard
              title="HTTP 429 errors over time"
              subtitle={`${rangeLabel(range)} · rate-limit responses returned to clients`}
              total={`${formatNumber(state.stats.http_429_errors)} all-time`}
              points={series}
              range={range}
            >
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={series} margin={chartMargin} barCategoryGap="18%">
                  <CartesianGrid {...chartGridProps} />
                  <XAxis
                    dataKey="ts"
                    {...chartAxisProps}
                    ticks={axis.ticks}
                    tickFormatter={axis.tickFormatter}
                    minTickGap={16}
                  />
                  <YAxis
                    {...chartAxisProps}
                    width={46}
                    allowDecimals={false}
                    tickFormatter={formatCountTick}
                  />
                  <Tooltip
                    wrapperStyle={tooltipWrapperStyle}
                    cursor={{ fill: withAlpha(CHART_COLORS.amber, 0.06) }}
                    content={
                      <ChartTooltip
                        rangeMinutes={range}
                        series={[
                          { key: "http_429", name: "HTTP 429", color: CHART_COLORS.amber },
                        ]}
                      />
                    }
                  />
                  <Bar
                    dataKey="http_429"
                    name="HTTP 429"
                    fill={withAlpha(CHART_COLORS.amber, 0.75)}
                    stroke={CHART_COLORS.amber}
                    strokeWidth={1}
                    radius={[3, 3, 0, 0]}
                    maxBarSize={18}
                    {...chartAnimationProps}
                  />
                </BarChart>
              </ResponsiveContainer>
            </ChartCard>

            <ChartCard
              title="Response latency over time"
              subtitle={`${rangeLabel(range)} · average request duration per bucket`}
              total={`${formatMs(state.stats.avg_response_time_ms)} average`}
              points={series}
              range={range}
            >
              <ResponsiveContainer width="100%" height="100%">
                <AreaChart data={series} margin={chartMargin}>
                  <defs>
                    <linearGradient id={areaGradientId("latency")} x1="0" y1="0" x2="0" y2="1">
                      <stop offset="0%" stopColor={CHART_COLORS.sky} stopOpacity={0.32} />
                      <stop offset="100%" stopColor={CHART_COLORS.sky} stopOpacity={0.02} />
                    </linearGradient>
                  </defs>
                  <CartesianGrid {...chartGridProps} />
                  <XAxis
                    dataKey="ts"
                    {...chartAxisProps}
                    ticks={axis.ticks}
                    tickFormatter={axis.tickFormatter}
                    minTickGap={16}
                  />
                  <YAxis {...chartAxisProps} width={52} tickFormatter={formatLatencyTick} />
                  <Tooltip
                    wrapperStyle={tooltipWrapperStyle}
                    cursor={{ stroke: CHART_COLORS.cursor, strokeDasharray: "3 4" }}
                    content={
                      <ChartTooltip
                        rangeMinutes={range}
                        series={[
                          {
                            key: "avg_latency_ms",
                            name: "Avg latency",
                            color: CHART_COLORS.sky,
                            format: (v) => formatMs(v),
                          },
                        ]}
                      />
                    }
                  />
                  <Area
                    type="monotone"
                    dataKey="avg_latency_ms"
                    name="Avg latency"
                    stroke={CHART_COLORS.sky}
                    strokeWidth={2}
                    fill={`url(#${areaGradientId("latency")})`}
                    dot={false}
                    activeDot={{ r: 3, strokeWidth: 0, fill: CHART_COLORS.sky }}
                    {...chartAnimationProps}
                  />
                </AreaChart>
              </ResponsiveContainer>
            </ChartCard>

            <ChartCard
              title="Tokens per minute over time"
              subtitle={`${rangeLabel(range)} · normalized token throughput`}
              total={`${formatTokens(state.stats.current_tpm)} / min now`}
              points={series}
              range={range}
            >
              <ResponsiveContainer width="100%" height="100%">
                <AreaChart data={series} margin={chartMargin}>
                  <defs>
                    <linearGradient id={areaGradientId("tpm")} x1="0" y1="0" x2="0" y2="1">
                      <stop offset="0%" stopColor={CHART_COLORS.cyan} stopOpacity={0.34} />
                      <stop offset="100%" stopColor={CHART_COLORS.cyan} stopOpacity={0.02} />
                    </linearGradient>
                  </defs>
                  <CartesianGrid {...chartGridProps} />
                  <XAxis
                    dataKey="ts"
                    {...chartAxisProps}
                    ticks={axis.ticks}
                    tickFormatter={axis.tickFormatter}
                    minTickGap={16}
                  />
                  <YAxis {...chartAxisProps} width={52} tickFormatter={formatRateTick} />
                  <Tooltip
                    wrapperStyle={tooltipWrapperStyle}
                    cursor={{ stroke: CHART_COLORS.cursor, strokeDasharray: "3 4" }}
                    content={
                      <ChartTooltip
                        rangeMinutes={range}
                        series={[
                          {
                            key: "tokens_per_minute",
                            name: "Tokens / min",
                            color: CHART_COLORS.cyan,
                            format: (v) => `${formatNumber(v, { maximumFractionDigits: 0 })} tok/min`,
                          },
                        ]}
                      />
                    }
                  />
                  <Area
                    type="monotone"
                    dataKey="tokens_per_minute"
                    name="Tokens / min"
                    stroke={CHART_COLORS.cyan}
                    strokeWidth={2}
                    fill={`url(#${areaGradientId("tpm")})`}
                    dot={false}
                    activeDot={{ r: 3, strokeWidth: 0, fill: CHART_COLORS.cyanSoft }}
                    {...chartAnimationProps}
                  />
                </AreaChart>
              </ResponsiveContainer>
            </ChartCard>
          </section>
        </>
      ) : null}
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Small pieces                                                        */
/* ------------------------------------------------------------------ */

function LimitMeter({
  label,
  value,
  limit,
  format,
  tone = "cyan",
}: {
  label: string;
  value: number;
  limit: number;
  format: (value: number) => string;
  tone?: "cyan" | "violet" | "emerald";
}) {
  const limited = limit > 0;
  const pct = limited ? Math.min(100, (value / limit) * 100) : 0;
  const barTone =
    tone === "violet"
      ? "from-violet-400 to-violet-500"
      : tone === "emerald"
        ? "from-emerald-400 to-emerald-500"
        : "from-pink-400 to-pink-500";
  return (
    <div>
      <div className="flex items-center justify-between gap-2">
        <p className="text-[11px] font-medium uppercase tracking-[0.1em] text-muted-foreground/80">
          {label}
        </p>
        <p className="mono-nums text-[12px] text-slate-200">
          {format(value)}
          {limited ? (
            <span className="text-muted-foreground"> / {formatNumber(limit)}</span>
          ) : (
            <span className="text-muted-foreground"> · no limit</span>
          )}
        </p>
      </div>
      <div className="mt-2 h-1.5 w-full overflow-hidden rounded-full border border-white/[0.05] bg-white/[0.05]">
        <div
          className={cn(
            "h-full rounded-full bg-gradient-to-r transition-[width] duration-500",
            barTone,
            limited && pct >= 90 && "from-rose-400 to-rose-500",
          )}
          style={{ width: limited ? `${Math.max(pct, value > 0 ? 2 : 0)}%` : value > 0 ? "4%" : "0%" }}
        />
      </div>
    </div>
  );
}

function DashboardSkeleton() {
  return (
    <div className="space-y-4">
      <div className="grid gap-4 lg:grid-cols-3">
        {Array.from({ length: 3 }).map((_, i) => (
          <Skeleton key={i} className="h-[196px] rounded-xl" />
        ))}
      </div>
      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        {Array.from({ length: 12 }).map((_, i) => (
          <Skeleton key={i} className="h-[118px] rounded-xl" />
        ))}
      </div>
      <div className="grid gap-4 xl:grid-cols-2">
        {Array.from({ length: 4 }).map((_, i) => (
          <Skeleton key={i} className="h-[300px] rounded-xl" />
        ))}
      </div>
    </div>
  );
}

export default DashboardPage;
