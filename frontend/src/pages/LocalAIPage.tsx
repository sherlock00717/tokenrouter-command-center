import * as React from "react";
import {
  Area,
  AreaChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import {
  Check,
  CircleAlert,
  Cpu,
  Download,
  HardDrive,
  Loader2,
  Play,
  RefreshCw,
  Save,
  Square,
} from "lucide-react";
import { toast } from "sonner";
import { CopyButton } from "@/components/shared/CopyButton";
import { EmptyState } from "@/components/shared/EmptyState";
import { PageHeader } from "@/components/shared/PageHeader";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { Switch } from "@/components/ui/switch";
import { localLlmApi } from "@/lib/api";
import { CHART_COLORS } from "@/lib/chart";
import type {
  LocalAiRangeMinutes,
  LocalAiSetupStatus,
  LocalLlmModel,
  LocalLlmStatusResponse,
} from "@/lib/types";
import {
  cn,
  formatBytes,
  formatNumber,
  formatRelative,
  formatTime,
  formatTokens,
  getErrorMessage,
} from "@/lib/utils";

const POLL_MS = 5000;
const EFFORT_OPTIONS = ["off", "low", "medium", "high"] as const;

const RANGE_OPTIONS: { value: LocalAiRangeMinutes; label: string }[] = [
  { value: 15, label: "15m" },
  { value: 60, label: "1h" },
  { value: 1440, label: "24h" },
];

function rangeLabel(minutes: number): string {
  if (minutes === 15) return "Last 15 minutes";
  if (minutes === 60) return "Last hour";
  if (minutes === 1440) return "Last 24 hours";
  return `Last ${minutes} minutes`;
}

function formatGb(mb: number | null | undefined): string {
  if (typeof mb !== "number" || !Number.isFinite(mb)) return "—";
  return `${formatNumber(mb / 1024, { maximumFractionDigits: 1 })} GB`;
}

function formatTokenCount(value: number | null | undefined): string {
  if (typeof value !== "number" || !Number.isFinite(value)) return "—";
  return formatNumber(value, { maximumFractionDigits: 0 });
}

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

function formatSpeed(value: number | null | undefined): string {
  if (typeof value !== "number" || !Number.isFinite(value)) return "—";
  return `${formatNumber(value, { maximumFractionDigits: 1 })} tok/s`;
}

function timeTick(ts: number): string {
  return formatTime(ts, { hour: "2-digit", minute: "2-digit", second: undefined });
}

function ModelSpeedChart({
  series,
  rangeMinutes,
}: {
  series: LocalLlmModel["stats"]["series"];
  rangeMinutes: number;
}) {
  const gradientId = `local-ai-speed-${React.useId().replace(/:/g, "")}`;
  const hasPoints = series.some((point) => point.tokens_per_sec !== null);
  if (!hasPoints) {
    return (
      <p className="flex h-[96px] items-center justify-center rounded-lg border border-dashed border-white/[0.07] text-[11px] text-muted-foreground/70">
        No tokens/sec data in the {rangeLabel(rangeMinutes).toLowerCase()}.
      </p>
    );
  }
  return (
    <div className="h-[96px] w-full" aria-label={`Tokens per second over the ${rangeLabel(rangeMinutes).toLowerCase()}`}>
      <ResponsiveContainer width="100%" height="100%">
        <AreaChart data={series} margin={{ top: 6, right: 6, bottom: 0, left: -14 }}>
          <defs>
            <linearGradient id={gradientId} x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor={CHART_COLORS.cyan} stopOpacity={0.34} />
              <stop offset="100%" stopColor={CHART_COLORS.cyan} stopOpacity={0.02} />
            </linearGradient>
          </defs>
          <CartesianGrid vertical={false} stroke={CHART_COLORS.grid} />
          <XAxis
            dataKey="ts"
            tickFormatter={(value) => timeTick(Number(value))}
            tick={{ fill: CHART_COLORS.axis, fontSize: 10 }}
            axisLine={false}
            tickLine={false}
            minTickGap={28}
          />
          <YAxis
            width={42}
            tick={{ fill: CHART_COLORS.axis, fontSize: 10 }}
            axisLine={false}
            tickLine={false}
            allowDecimals={false}
            tickFormatter={(value) => formatNumber(Number(value), { maximumFractionDigits: 0 })}
          />
          <Tooltip
            cursor={{ stroke: CHART_COLORS.cursor, strokeDasharray: "3 4" }}
            contentStyle={{
              background: CHART_COLORS.tooltipBg,
              border: `1px solid ${CHART_COLORS.tooltipBorder}`,
              borderRadius: 10,
              fontSize: 11,
            }}
            labelStyle={{ color: "#cbd5e1" }}
            labelFormatter={(label) => timeTick(Number(label))}
            formatter={(value) => [
              value === null || value === undefined ? "—" : formatSpeed(Number(value)),
              "Tokens/sec",
            ]}
          />
          <Area
            type="monotone"
            dataKey="tokens_per_sec"
            name="Tokens/sec"
            stroke={CHART_COLORS.cyan}
            strokeWidth={2}
            fill={`url(#${gradientId})`}
            connectNulls
            dot={false}
            activeDot={{ r: 3, strokeWidth: 0, fill: CHART_COLORS.cyanSoft }}
            isAnimationActive={false}
          />
        </AreaChart>
      </ResponsiveContainer>
    </div>
  );
}

function ModelCard({
  model,
  rangeMinutes,
  nowMs,
  isDefault,
  saving,
  onUseModel,
}: {
  model: LocalLlmModel;
  rangeMinutes: number;
  nowMs: number;
  isDefault: boolean;
  saving: boolean;
  onUseModel: () => void;
}) {
  const stats = model.stats;
  const hasData = stats.requests > 0;
  const emptyHint = `No requests in the ${rangeLabel(rangeMinutes).toLowerCase()}`;
  const hasThinking = model.efforts.includes("low");

  return (
    <Card className={cn("overflow-hidden", isDefault && "border-cyan-400/25")}>
      <CardContent className="space-y-3.5 p-4">
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <h3 className="truncate font-mono text-[13.5px] font-semibold text-slate-50">{model.name}</h3>
              {isDefault ? (
                <Badge variant="secondary" className="gap-1 border-cyan-400/25 bg-cyan-400/10 text-cyan-200">
                  <Check className="h-3 w-3" aria-hidden="true" />
                  Default
                </Badge>
              ) : null}
              {!model.available ? (
                <Badge variant="destructive" className="gap-1">
                  <CircleAlert className="h-3 w-3" />
                  Check failed
                </Badge>
              ) : null}
              {model.active_requests > 0 ? (
                <Badge variant="secondary" className="gap-1 border-emerald-400/30 bg-emerald-500/10 text-emerald-200">
                  <span aria-hidden="true" className="h-1.5 w-1.5 animate-pulse rounded-full bg-emerald-400" />
                  Pulling tokens
                </Badge>
              ) : null}
            </div>
            <div className="mt-1 flex flex-wrap items-center gap-1.5">
              {model.parameter_size ? (
                <Badge variant="secondary" className="text-[10.5px]">
                  {model.parameter_size}
                </Badge>
              ) : null}
              {model.family ? (
                <Badge variant="secondary" className="text-[10.5px]">
                  {model.family}
                </Badge>
              ) : null}
              {model.quantization_level ? (
                <Badge variant="secondary" className="text-[10.5px]">
                  {model.quantization_level}
                </Badge>
              ) : null}
              {model.capabilities.map((cap) => (
                <Badge key={cap} variant="secondary" className="text-[10.5px] text-muted-foreground">
                  {cap}
                </Badge>
              ))}
              <span className="text-[11px] text-muted-foreground">
                Pulled {model.modified_at ? formatRelative(Date.parse(model.modified_at) / 1000, nowMs) : "unknown"}
              </span>
            </div>
          </div>
          <div className="flex items-center gap-1.5 text-[11.5px] text-muted-foreground">
            <HardDrive className="h-3.5 w-3.5" />
            <span className="mono-nums">{model.size !== null ? formatBytes(model.size) : "—"}</span>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {isDefault ? (
            <Badge variant="secondary" className="border-cyan-400/25 bg-cyan-400/10 text-cyan-200">
              Active on /local/v1
            </Badge>
          ) : (
            <Button size="sm" variant="outline" onClick={onUseModel} disabled={saving || !model.available}>
              {saving ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : null}
              {saving ? "Saving…" : "Use this model"}
            </Button>
          )}
          <span className="text-[10.5px] text-muted-foreground/75">
            Checked {model.checked_at ? formatRelative(model.checked_at, nowMs) : "not yet"}
          </span>
        </div>
        {model.error ? (
          <p className="rounded-md border border-amber-400/20 bg-amber-400/[0.05] px-2.5 py-1.5 text-[11px] text-amber-200/90">
            {model.error}
          </p>
        ) : null}

        <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-4">
          <StatCell
            label="Max tokens (device)"
            value={formatTokenCount(model.max_tokens)}
            hint={
              model.max_tokens === 0
                ? "Does not fit in free memory"
                : "Fits in free memory now"
            }
          />
          <StatCell
            label="Model context"
            value={formatTokenCount(model.context_length)}
            hint={
              model.serving_context_length
                ? `Default run ${formatTokenCount(model.serving_context_length)}`
                : "Model maximum"
            }
          />
          <StatCell
            label="Efforts"
            value={model.efforts.join(" · ")}
            hint={hasThinking ? "Thinking supported" : "No thinking"}
          />
          <StatCell
            label="Checked"
            value={model.checked_at ? formatRelative(model.checked_at, nowMs) : "—"}
            hint="Launch / refresh check"
          />
        </div>

        <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-4">
          <StatCell
            label="Avg tokens/sec"
            value={formatSpeed(stats.avg_tokens_per_sec)}
            hint={hasData ? "Output tokens per request" : emptyHint}
          />
          <StatCell
            label="Max tokens/sec"
            value={formatSpeed(stats.max_tokens_per_sec)}
            hint={hasData ? "Fastest request" : emptyHint}
          />
          <StatCell
            label="Min tokens/sec"
            value={formatSpeed(stats.min_tokens_per_sec)}
            hint={hasData ? "Slowest request" : emptyHint}
          />
          <StatCell
            label="Tokens/min"
            value={formatTokens(stats.current_tokens_per_min)}
            hint={`Peak ${formatTokens(stats.peak_tokens_per_min)}/min`}
          />
        </div>

        <ModelSpeedChart series={stats.series} rangeMinutes={rangeMinutes} />

        <p className="text-[10.5px] text-muted-foreground/75">
          {formatNumber(stats.requests)} completed requests · {formatTokens(stats.total_tokens)} tokens ·{" "}
          {rangeLabel(rangeMinutes).toLowerCase()}
        </p>
      </CardContent>
    </Card>
  );
}

export function LocalAIPage() {
  const [data, setData] = React.useState<LocalLlmStatusResponse | null>(null);
  const [loading, setLoading] = React.useState(true);
  const [refreshing, setRefreshing] = React.useState(false);
  const [checking, setChecking] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);
  const [range, setRange] = React.useState<LocalAiRangeMinutes>(60);
  const [busy, setBusy] = React.useState<"start" | "stop" | "autostart" | null>(null);
  const [savingModel, setSavingModel] = React.useState<string | null>(null);
  const [savingConfig, setSavingConfig] = React.useState(false);
  const [configTouched, setConfigTouched] = React.useState(false);
  const [modelDraft, setModelDraft] = React.useState("");
  const [effortDraft, setEffortDraft] = React.useState("off");
  const [urlDraft, setUrlDraft] = React.useState("");
  const [urlTouched, setUrlTouched] = React.useState(false);
  const [savingUrl, setSavingUrl] = React.useState(false);
  const [nowMs, setNowMs] = React.useState(() => Date.now());
  const [setupStatus, setSetupStatus] = React.useState<LocalAiSetupStatus | null>(null);
  const [setupStarting, setSetupStarting] = React.useState(false);

  const load = React.useCallback(
    async (signal?: AbortSignal, silent = false) => {
      if (!silent) setRefreshing(true);
      try {
        const [next, nextSetup] = await Promise.all([
          localLlmApi.status(range, signal),
          localLlmApi.setupStatus(signal),
        ]);
        if (signal?.aborted) return;
        setData(next);
        setSetupStatus(nextSetup);
        setError(null);
      } catch (err) {
        if (signal?.aborted) return;
        setError(getErrorMessage(err, "Could not load Local AI status."));
      } finally {
        if (signal?.aborted) return;
        setLoading(false);
        if (!silent) setRefreshing(false);
      }
    },
    [range],
  );

  React.useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    return () => controller.abort();
  }, [load]);

  // Keep the URL field in sync with the server until the user edits it.
  React.useEffect(() => {
    if (data && !urlTouched) setUrlDraft(data.url);
  }, [data, urlTouched]);

  // Keep the model/effort drafts in sync until the user edits them.
  React.useEffect(() => {
    if (data && !configTouched) {
      setModelDraft(data.config.model ?? "");
      setEffortDraft(data.config.effort);
    }
  }, [data, configTouched]);

  // Auto-refresh every 5s; tick the clock every second.
  React.useEffect(() => {
    const tick = window.setInterval(() => setNowMs(Date.now()), 1000);
    const poll = window.setInterval(() => {
      if (document.visibilityState === "visible") void load(undefined, true);
    }, POLL_MS);
    return () => {
      window.clearInterval(tick);
      window.clearInterval(poll);
    };
  }, [load]);

  // Poll faster while Ollama install or model download is running.
  React.useEffect(() => {
    if (!setupStatus?.job?.running) return;
    const timer = window.setInterval(() => {
      void (async () => {
        try {
          const nextSetup = await localLlmApi.setupStatus();
          setSetupStatus(nextSetup);
          if (!nextSetup.job?.running) await load(undefined, true);
        } catch {
          // The normal page poll retries.
        }
      })();
    }, 1500);
    return () => window.clearInterval(timer);
  }, [setupStatus?.job?.running, load]);

  // Keep the delayed refresh on the latest range and clear its timer on close.
  const loadRef = React.useRef(load);
  React.useEffect(() => {
    loadRef.current = load;
  }, [load]);
  const refreshTimer = React.useRef<number | null>(null);
  React.useEffect(
    () => () => {
      if (refreshTimer.current !== null) window.clearTimeout(refreshTimer.current);
    },
    [],
  );

  const refreshSoon = () => {
    // Start/stop needs a moment to bind or release the port; refresh twice.
    void loadRef.current(undefined, true);
    if (refreshTimer.current !== null) window.clearTimeout(refreshTimer.current);
    refreshTimer.current = window.setTimeout(() => {
      refreshTimer.current = null;
      void loadRef.current(undefined, true);
    }, 2000);
  };

  const handleRefresh = async () => {
    setChecking(true);
    try {
      const res = await localLlmApi.refresh();
      if (res.ok) {
        toast.success("Local LLM models refreshed and checked.", {
          description: `${res.models.length} model${res.models.length === 1 ? "" : "s"} checked.`,
        });
      } else {
        toast.error(res.error ?? "Could not reach Ollama to refresh models.");
      }
      setConfigTouched(false);
      await load(undefined, true);
    } catch (err) {
      toast.error(getErrorMessage(err, "Could not refresh local LLM models."));
    } finally {
      setChecking(false);
    }
  };

  const handleService = async (action: "start" | "stop") => {
    setBusy(action);
    try {
      const res = action === "start" ? await localLlmApi.start() : await localLlmApi.stop();
      setData((prev) => (prev ? { ...prev, service: res.service } : prev));
      toast.success(action === "start" ? "Ollama start requested." : "Ollama stop requested.");
      refreshSoon();
    } catch (err) {
      toast.error(getErrorMessage(err, `Could not ${action} Ollama.`));
    } finally {
      setBusy(null);
    }
  };

  const handleAutostart = async (enabled: boolean) => {
    setBusy("autostart");
    try {
      const res = await localLlmApi.setAutostart(enabled);
      setData((prev) => (prev ? { ...prev, service: res.service } : prev));
      toast.success(enabled ? "Ollama will start at login." : "Ollama will not start at login.");
    } catch (err) {
      toast.error(getErrorMessage(err, "Could not change Ollama autostart."));
    } finally {
      setBusy(null);
    }
  };

  const handleSetup = async () => {
    setSetupStarting(true);
    try {
      const nextSetup = await localLlmApi.startSetup();
      setSetupStatus(nextSetup);
      toast.success("Local AI setup started.", {
        description: nextSetup.job?.message ?? "Checking Ollama and the local model.",
      });
      await load(undefined, true);
    } catch (err) {
      toast.error(getErrorMessage(err, "Could not start local AI setup."));
    } finally {
      setSetupStarting(false);
    }
  };

  const handleSaveUrl = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (savingUrl) return;
    setSavingUrl(true);
    try {
      const res = await localLlmApi.saveUrl(urlDraft.trim());
      setUrlTouched(false);
      setUrlDraft(res.url);
      toast.success("Ollama host URL saved.");
      await handleRefresh();
    } catch (err) {
      toast.error(getErrorMessage(err, "Could not save the Ollama host URL."));
    } finally {
      setSavingUrl(false);
    }
  };

  const saveConfig = async (patch: { model?: string; effort?: string }) => {
    setSavingConfig(true);
    try {
      const res = await localLlmApi.updateConfig(patch);
      setData((prev) => (prev ? { ...prev, config: res.config } : prev));
      setModelDraft(res.config.model ?? "");
      setEffortDraft(res.config.effort);
      setConfigTouched(false);
      return true;
    } catch (err) {
      toast.error(getErrorMessage(err, "Could not change the local LLM config."));
      return false;
    } finally {
      setSavingConfig(false);
    }
  };

  const handleSaveConfig = async () => {
    if (!data || savingConfig) return;
    const ok = await saveConfig({ model: modelDraft || undefined, effort: effortDraft });
    if (ok) toast.success("Local LLM default model and effort saved.");
  };

  const handleUseModel = async (model: LocalLlmModel) => {
    if (!data || savingModel) return;
    setSavingModel(model.name);
    try {
      const support = model.efforts.includes(configTouched ? effortDraft : data.config.effort)
        ? configTouched
          ? effortDraft
          : data.config.effort
        : "off";
      const res = await localLlmApi.updateConfig({ model: model.name, effort: support });
      setData((prev) => (prev ? { ...prev, config: res.config } : prev));
      setModelDraft(res.config.model ?? "");
      setEffortDraft(res.config.effort);
      setConfigTouched(false);
      toast.success("Default local model changed.", { description: `${model.name} · effort ${res.config.effort}` });
      await load(undefined, true);
    } catch (err) {
      toast.error(getErrorMessage(err, "Could not change the default local model."));
    } finally {
      setSavingModel(null);
    }
  };

  const service = data?.service;
  const running = Boolean(service?.active);
  const controllable = Boolean(service?.available);
  const models = data?.models ?? [];
  const setupJob = setupStatus?.job;
  const setupRunning = Boolean(setupJob?.running);
  const setupNeeded = Boolean(setupStatus && !setupStatus.ready);
  const setupProgress = typeof setupJob?.progress === "number" ? setupJob.progress : null;
  const rangeMinutes = data?.range_minutes ?? range;
  const selectedModel = models.find((model) => model.name === modelDraft) ?? null;
  const supportedEfforts = selectedModel?.efforts ?? ["off"];
  const origin = typeof window !== "undefined" ? window.location.origin : "";
  const gatewayUrl = data ? `${origin}${data.gateway_base_url}` : "";
  const controlApiUrl = `${origin}/api/local-llm`;

  return (
    <div className="space-y-5">
      <PageHeader
        eyebrow="Gateway"
        title="Local AI"
        icon={Cpu}
        description="Separate local LLM gateway at /local/v1 with its own API at /api/local-llm. Models are checked at launch and on Refresh. The device scan sets the maximum tokens each model can handle and the reasoning efforts it supports."
        actions={
          <Button variant="outline" size="sm" onClick={() => void handleRefresh()} disabled={checking || refreshing}>
            <RefreshCw className={cn("h-4 w-4", (checking || refreshing) && "animate-spin")} />
            {checking ? "Checking…" : "Refresh & check"}
          </Button>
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
          <Skeleton className="h-[280px] rounded-xl" />
          <Skeleton className="h-[240px] rounded-xl" />
          <Skeleton className="h-[260px] rounded-xl" />
        </div>
      ) : data ? (
        <>
          {setupStatus && (setupNeeded || setupRunning) ? (
            <Card className="border-amber-400/30 bg-amber-500/[0.03]">
              <CardHeader className="pb-2">
                <CardTitle className="flex flex-wrap items-center gap-2 text-[13px]">
                  <Download className="h-4 w-4 text-amber-300" />
                  Local AI setup
                  <Badge variant="secondary" className="text-muted-foreground">
                    {setupRunning
                      ? "Setting up"
                      : setupStatus.needs_install
                        ? "Ollama not installed"
                        : setupStatus.needs_start
                          ? "Ollama not running"
                          : "No local model"}
                  </Badge>
                </CardTitle>
              </CardHeader>
              <CardContent className="space-y-3">
                <p className="text-[12px] leading-relaxed text-muted-foreground">
                  {setupStatus.needs_install
                    ? "Ollama is not installed on this computer. One click downloads a user-local Ollama runtime (about 1.8 GB) and a small local model."
                    : setupStatus.needs_start
                      ? "Ollama is installed but not running. One click starts it and downloads a small local model if needed."
                      : "Ollama is running but has no local model. One click downloads a small local model."}{" "}
                  No provider, API key, or manual model setup is needed.
                </p>
                {setupRunning || setupJob?.message ? (
                  <div className="space-y-1.5">
                    <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-slate-200">
                      <span className="flex items-center gap-2">
                        {setupRunning ? <Loader2 className="h-3.5 w-3.5 animate-spin text-cyan-300" /> : null}
                        {setupJob?.message ?? "Ready"}
                      </span>
                      {setupProgress !== null ? (
                        <span className="mono-nums text-muted-foreground">{setupProgress.toFixed(0)}%</span>
                      ) : null}
                    </div>
                    {setupProgress !== null ? (
                      <div className="h-1.5 w-full overflow-hidden rounded-full bg-white/[0.08]">
                        <div
                          className="h-full rounded-full bg-cyan-400 transition-[width]"
                          style={{ width: `${Math.max(0, Math.min(100, setupProgress))}%` }}
                        />
                      </div>
                    ) : null}
                  </div>
                ) : null}
                {setupJob?.error ? (
                  <p role="alert" className="text-[11.5px] leading-relaxed text-rose-200">
                    {setupJob.error}
                  </p>
                ) : null}
                <div className="flex flex-wrap items-center gap-2">
                  <Button size="sm" onClick={() => void handleSetup()} disabled={setupStarting || setupRunning}>
                    {setupStarting || setupRunning ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <Download className="h-3.5 w-3.5" />
                    )}
                    {setupRunning
                      ? "Setting up local AI..."
                      : setupStatus.needs_install
                        ? `Install Ollama and download ${setupStatus.default_model}`
                        : setupStatus.needs_start
                          ? "Start Ollama and finish setup"
                          : `Download ${setupStatus.default_model}`}
                  </Button>
                  <span className="text-[10.5px] text-muted-foreground/75">
                    Default model: <code className="font-mono">{setupStatus.default_model}</code>
                  </span>
                </div>
              </CardContent>
            </Card>
          ) : null}

          {/* Local LLM gateway & config card */}
          <Card className={data.available ? "border-emerald-400/25" : undefined}>
            <CardHeader className="pb-2">
              <CardTitle className="flex flex-wrap items-center gap-2 text-[13px]">
                <Cpu className="h-4 w-4 text-cyan-300" />
                Local LLM gateway
                {data.available ? (
                  <Badge variant="secondary" className="gap-1 border-emerald-400/30 bg-emerald-500/10 text-emerald-200">
                    <span aria-hidden="true" className="h-1.5 w-1.5 rounded-full bg-emerald-400" />
                    Connected
                  </Badge>
                ) : (
                  <Badge variant="secondary" className="text-muted-foreground">
                    Ollama not reachable
                  </Badge>
                )}
              </CardTitle>
            </CardHeader>
            <CardContent className="space-y-3">
              <div className="grid gap-2.5 sm:grid-cols-2">
                <div className="rounded-lg border border-white/[0.06] bg-white/[0.02] px-3 py-2">
                  <p className="text-[10px] font-semibold uppercase tracking-[0.1em] text-muted-foreground/70">
                    Local gateway (OpenAI-compatible)
                  </p>
                  <div className="mt-1 flex items-center justify-between gap-2">
                    <code className="truncate font-mono text-[12px] text-slate-200">{gatewayUrl}</code>
                    <CopyButton
                      value={gatewayUrl}
                      iconOnly
                      variant="ghost"
                      size="icon-sm"
                      aria-label="Copy local LLM gateway URL"
                      className="shrink-0 text-muted-foreground hover:text-cyan-200"
                    />
                  </div>
                  <p className="mt-0.5 text-[10.5px] text-muted-foreground/70">
                    /models · /chat/completions · /config — uses the gateway key
                  </p>
                </div>
                <div className="rounded-lg border border-white/[0.06] bg-white/[0.02] px-3 py-2">
                  <p className="text-[10px] font-semibold uppercase tracking-[0.1em] text-muted-foreground/70">
                    Control API
                  </p>
                  <div className="mt-1 flex items-center justify-between gap-2">
                    <code className="truncate font-mono text-[12px] text-slate-200">{controlApiUrl}</code>
                    <CopyButton
                      value={controlApiUrl}
                      iconOnly
                      variant="ghost"
                      size="icon-sm"
                      aria-label="Copy local LLM control API URL"
                      className="shrink-0 text-muted-foreground hover:text-cyan-200"
                    />
                  </div>
                  <p className="mt-0.5 text-[10.5px] text-muted-foreground/70">
                    status · refresh · config · start · stop · settings
                  </p>
                </div>
              </div>

              <div className="flex flex-wrap items-end gap-3 border-t border-white/[0.06] pt-3">
                <div className="min-w-[220px] flex-1 space-y-1.5">
                  <Label htmlFor="local-llm-model" className="text-[11px] text-muted-foreground">
                    Default model
                  </Label>
                  <select
                    id="local-llm-model"
                    value={modelDraft}
                    onChange={(event) => {
                      const nextModel = event.target.value;
                      setConfigTouched(true);
                      setModelDraft(nextModel);
                      const nextRow = models.find((model) => model.name === nextModel);
                      if (nextRow && !nextRow.efforts.includes(effortDraft)) setEffortDraft("off");
                    }}
                    disabled={savingConfig || models.length === 0}
                    className="h-8 w-full rounded-lg border border-white/[0.09] bg-[#070c16]/80 px-2.5 text-[12px] text-foreground shadow-[inset_0_1px_2px_rgba(0,0,0,0.35)] focus-visible:border-cyan-400/60 focus-visible:outline-none disabled:cursor-not-allowed disabled:opacity-50"
                  >
                    {models.length === 0 ? <option value="">No models detected</option> : null}
                    {models.map((model) => (
                      <option key={model.name} value={model.name}>
                        {model.name}
                        {model.available ? "" : " (check failed)"}
                      </option>
                    ))}
                  </select>
                </div>
                <div className="space-y-1.5">
                  <p className="text-[11px] text-muted-foreground">Default effort</p>
                  <div
                    role="group"
                    aria-label="Default reasoning effort"
                    className="flex items-center gap-1 rounded-lg border border-white/[0.08] bg-white/[0.02] p-0.5"
                  >
                    {EFFORT_OPTIONS.map((effort) => {
                      const supported = supportedEfforts.includes(effort);
                      return (
                        <Button
                          key={effort}
                          type="button"
                          size="sm"
                          variant={effortDraft === effort ? "default" : "ghost"}
                          className="h-7 px-2.5 text-[11px] capitalize"
                          disabled={!supported || savingConfig || models.length === 0}
                          onClick={() => {
                            setConfigTouched(true);
                            setEffortDraft(effort);
                          }}
                          aria-pressed={effortDraft === effort}
                          title={supported ? `Use ${effort} effort` : "Not supported by this model"}
                        >
                          {effort}
                        </Button>
                      );
                    })}
                  </div>
                </div>
                <Button
                  size="sm"
                  onClick={() => void handleSaveConfig()}
                  disabled={savingConfig || models.length === 0 || !modelDraft}
                >
                  {savingConfig ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Save className="h-3.5 w-3.5" />}
                  Save
                </Button>
              </div>
              <p className="text-[10.5px] leading-relaxed text-muted-foreground/70">
                Clients can override the model and effort per request with <code className="font-mono">model</code> and{" "}
                <code className="font-mono">reasoning_effort</code> (or <code className="font-mono">effort</code>).
                Change the default with <code className="font-mono">PUT /local/v1/config</code>.
              </p>

              <div className="panel-inset grid gap-2 p-3 text-[11px] text-muted-foreground sm:grid-cols-2 lg:grid-cols-4">
                <div>
                  <p className="text-[10px] font-semibold uppercase tracking-[0.1em] text-muted-foreground/70">Device scan</p>
                  <p className="mono-nums mt-1 text-[12px] text-slate-200">
                    Free RAM {formatGb(data.device.ram_available_mb)} · free VRAM{" "}
                    {formatGb(data.device.vram_free_mb)}
                  </p>
                  <p className="mt-0.5 text-[10.5px] text-muted-foreground/70">
                    Usable {formatGb(data.device.usable_memory_mb)} (reserve {formatGb(data.device.reserved_mb)} ·
                    total RAM {formatGb(data.device.ram_total_mb)} / VRAM {formatGb(data.device.vram_total_mb)})
                  </p>
                </div>
                <div>
                  <p className="text-[10px] font-semibold uppercase tracking-[0.1em] text-muted-foreground/70">
                    Selected model limit
                  </p>
                  <p className="mono-nums mt-1 text-[12px] text-slate-200">
                    Max {formatTokenCount(selectedModel?.max_tokens ?? data.config.max_tokens)} tokens
                  </p>
                  <p className="mt-0.5 text-[10.5px] text-muted-foreground/70">
                    Context {formatTokenCount(selectedModel?.context_length ?? data.config.context_length)} · efforts{" "}
                    {(selectedModel?.efforts ?? data.config.efforts).join(" / ")}
                  </p>
                </div>
                <div>
                  <p className="text-[10px] font-semibold uppercase tracking-[0.1em] text-muted-foreground/70">Last check</p>
                  <p className="mono-nums mt-1 text-[12px] text-slate-200">
                    {data.last_refresh_at ? formatRelative(data.last_refresh_at, nowMs) : "Not checked yet"}
                  </p>
                  <p className="mt-0.5 truncate text-[10.5px] text-muted-foreground/70">
                    {data.last_refresh_error ?? `Auto-refresh every ${POLL_MS / 1000}s`}
                  </p>
                </div>
                <div>
                  <p className="text-[10px] font-semibold uppercase tracking-[0.1em] text-muted-foreground/70">Ollama server</p>
                  <p className="mono-nums mt-1 truncate text-[12px] text-slate-200">{data.url}</p>
                  <p className="mt-0.5 text-[10.5px] text-muted-foreground/70">
                    {data.available ? "Reachable" : "Not reachable"} · {models.length} model{models.length === 1 ? "" : "s"}
                  </p>
                </div>
              </div>
            </CardContent>
          </Card>

          {/* Ollama service card */}
          <Card className={running ? "border-emerald-400/25" : undefined}>
            <CardHeader className="pb-2">
              <CardTitle className="flex flex-wrap items-center gap-2 text-[13px]">
                <Cpu className="h-4 w-4 text-cyan-300" />
                Ollama service
                {running ? (
                  <Badge variant="secondary" className="gap-1 border-emerald-400/30 bg-emerald-500/10 text-emerald-200">
                    <span aria-hidden="true" className="h-1.5 w-1.5 rounded-full bg-emerald-400" />
                    Running
                  </Badge>
                ) : (
                  <Badge variant="secondary" className="text-muted-foreground">
                    Stopped
                  </Badge>
                )}
                {!controllable ? (
                  <Badge variant="destructive" className="gap-1">
                    <CircleAlert className="h-3 w-3" />
                    Service control unavailable
                  </Badge>
                ) : null}
              </CardTitle>
            </CardHeader>
            <CardContent className="space-y-3">
              <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-4">
                <StatCell label="Unit" value={service?.unit_name ?? "—"} hint="systemd user service" />
                <StatCell
                  label="Server"
                  value={data.available ? "Reachable" : "Not reachable"}
                  hint={data.url}
                />
                <StatCell label="Models" value={formatNumber(models.length)} hint="Registered local LLMs" />
                <StatCell
                  label="Updated"
                  value={formatRelative(data.generated_at, nowMs)}
                  hint={`Auto-refresh every ${POLL_MS / 1000}s`}
                />
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <Button
                  size="sm"
                  onClick={() => void handleService("start")}
                  disabled={busy !== null || running || !controllable}
                >
                  {busy === "start" ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Play className="h-3.5 w-3.5" />}
                  {busy === "start" ? "Starting…" : "Start Ollama"}
                </Button>
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => void handleService("stop")}
                  disabled={busy !== null || !running || !controllable}
                >
                  {busy === "stop" ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Square className="h-3.5 w-3.5" />}
                  {busy === "stop" ? "Stopping…" : "Stop Ollama"}
                </Button>
                {data.error ? <span className="text-[11.5px] text-amber-200/90">{data.error}</span> : null}
              </div>

              <div className="grid gap-4 border-t border-white/[0.06] pt-3 sm:grid-cols-2">
                <form onSubmit={handleSaveUrl} className="space-y-1.5" noValidate>
                  <Label htmlFor="ollama-url" className="text-[11px] text-muted-foreground">
                    Ollama host URL
                  </Label>
                  <div className="flex gap-2">
                    <Input
                      id="ollama-url"
                      value={urlDraft}
                      onChange={(event) => {
                        setUrlTouched(true);
                        setUrlDraft(event.target.value);
                      }}
                      placeholder="http://127.0.0.1:11434"
                      className="h-8 font-mono text-[12px]"
                      spellCheck={false}
                      autoComplete="off"
                      disabled={savingUrl}
                    />
                    <Button
                      type="submit"
                      variant="outline"
                      size="sm"
                      disabled={savingUrl || urlDraft.trim() === data.url}
                    >
                      {savingUrl ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : null}
                      Save
                    </Button>
                  </div>
                  <p className="text-[10.5px] leading-relaxed text-muted-foreground/70">
                    Model discovery, checks and the local LLM gateway use this address. Clear the field and save to use
                    the default.
                  </p>
                </form>
                <div className="space-y-1.5">
                  <p className="text-[11px] text-muted-foreground">Start Ollama at login</p>
                  <div className="flex h-8 items-center gap-2">
                    <Switch
                      checked={Boolean(service?.autostart_enabled)}
                      onCheckedChange={(checked) => void handleAutostart(checked)}
                      disabled={busy !== null || !controllable}
                      aria-label="Start Ollama at login"
                    />
                    <span className="text-[12px] text-slate-200">
                      {service?.autostart_enabled ? "On" : "Off"}
                    </span>
                  </div>
                  <p className="text-[10.5px] leading-relaxed text-muted-foreground/70">
                    Enables or disables the login autostart of the {service?.unit_name ?? "ollama.service"} user
                    service.
                  </p>
                </div>
              </div>
            </CardContent>
          </Card>

          {/* Models */}
          <section aria-label="Registered local models" className="space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-[13px] font-semibold uppercase tracking-[0.12em] text-muted-foreground/80">
                Registered local models — checked at launch
              </h2>
              <div
                role="group"
                aria-label="Stats time range"
                className="flex items-center gap-0.5 rounded-lg border border-white/[0.08] bg-white/[0.02] p-0.5"
              >
                {RANGE_OPTIONS.map((option) => (
                  <Button
                    key={option.value}
                    size="sm"
                    variant={range === option.value ? "default" : "ghost"}
                    className="h-6 px-2.5 text-[11px]"
                    onClick={() => setRange(option.value)}
                    aria-pressed={range === option.value}
                  >
                    {option.label}
                  </Button>
                ))}
              </div>
            </div>
            {models.length === 0 ? (
              <EmptyState
                compact
                icon={Cpu}
                title={running ? "No local models detected" : "Ollama is stopped"}
                description={
                  running
                    ? `Ollama is running at ${data.url} but reports no installed models. Use Local AI setup above to download a small model automatically, then Refresh & check.`
                    : "Start Ollama or use Local AI setup above to install it. The local LLM gateway at /local/v1 serves these models without accounts."
                }
                action={
                  !running && controllable ? (
                    <Button size="sm" onClick={() => void handleService("start")} disabled={busy !== null}>
                      {busy === "start" ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Play className="h-3.5 w-3.5" />}
                      Start Ollama
                    </Button>
                  ) : undefined
                }
              />
            ) : (
              <div className="grid gap-4 xl:grid-cols-2">
                {models.map((model) => (
                  <ModelCard
                    key={model.name}
                    model={model}
                    rangeMinutes={rangeMinutes}
                    nowMs={nowMs}
                    isDefault={data.config.model === model.name}
                    saving={savingModel === model.name}
                    onUseModel={() => void handleUseModel(model)}
                  />
                ))}
              </div>
            )}
          </section>

          <p className="text-[11px] leading-relaxed text-muted-foreground/70">
            Tokens/sec is output tokens divided by request time for each completed request in the selected range.
            The chart shows weighted tokens/sec per time bucket: 1-minute buckets for 15m, 5-minute buckets for 1h,
            and 1-hour buckets for 24h. Tokens/min is the input plus output token total in the last 60 seconds; peak
            is the busiest 60-second window. Requests to the local LLM gateway (/local/v1) and legacy local Ollama
            accounts are counted. Max tokens is an estimate from free device memory (available RAM + free VRAM,
            minus a 1 GB reserve) and the model KV cache size; it is capped by the model context length and shows 0
            when the model does not fit in free memory right now. Use Refresh & check after closing other apps.
          </p>
        </>
      ) : null}
    </div>
  );
}

export default LocalAIPage;
