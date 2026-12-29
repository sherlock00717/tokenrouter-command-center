import * as React from "react";
import {
  CircleAlert,
  Cpu,
  Fan,
  HardDrive,
  MemoryStick,
  RefreshCw,
  Thermometer,
} from "lucide-react";
import { toast } from "sonner";
import { PageHeader } from "@/components/shared/PageHeader";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Progress } from "@/components/ui/progress";
import { Skeleton } from "@/components/ui/skeleton";
import { fansApi, hostApi } from "@/lib/api";
import type { HostFan, HostGpuStats, HostStatsResponse } from "@/lib/types";
import { cn, formatNumber, getErrorMessage } from "@/lib/utils";

const POLL_MS = 2000;

function percentText(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "—";
  return `${value.toFixed(1)}%`;
}

function tempText(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "—";
  return `${value.toFixed(1)} °C`;
}

function clampPercent(value: number | null | undefined): number {
  if (value === null || value === undefined || !Number.isFinite(value)) return 0;
  return Math.max(0, Math.min(100, value));
}

function usageTone(value: number | null | undefined): string {
  if (value === null || value === undefined) return "bg-slate-500";
  if (value >= 85) return "bg-rose-400";
  if (value >= 60) return "bg-amber-400";
  return "bg-cyan-400";
}

function MetricRow({
  label,
  value,
  hint,
}: {
  label: string;
  value: React.ReactNode;
  hint?: string;
}) {
  return (
    <div className="flex items-baseline justify-between gap-3 border-t border-white/[0.05] pt-2 first:border-t-0 first:pt-0">
      <span className="text-[11px] text-muted-foreground">{label}</span>
      <span className="min-w-0 text-right">
        <span className="mono-nums block truncate text-[12.5px] font-medium text-slate-100">{value}</span>
        {hint ? <span className="block truncate text-[10px] text-muted-foreground/70">{hint}</span> : null}
      </span>
    </div>
  );
}

function UsageBar({
  value,
  label,
  className,
}: {
  value: number | null | undefined;
  label: string;
  className?: string;
}) {
  return (
    <Progress
      value={clampPercent(value)}
      className={cn("h-1.5 bg-white/[0.06]", className)}
      indicatorClassName={usageTone(value)}
      aria-label={`${label} utilization`}
    />
  );
}

function ResourceCard({
  icon: Icon,
  title,
  subtitle,
  usage,
  temperature,
  children,
}: {
  icon: React.ComponentType<{ className?: string }>;
  title: string;
  subtitle?: string;
  usage: number | null | undefined;
  temperature?: number | null;
  children?: React.ReactNode;
}) {
  return (
    <Card>
      <CardHeader className="pb-3">
        <div className="min-w-0">
          <CardTitle className="flex items-center gap-2 text-[13px]">
            <Icon className="h-4 w-4 shrink-0 text-cyan-300" />
            <span className="truncate">{title}</span>
          </CardTitle>
          {subtitle ? <p className="mt-1 truncate text-[11px] text-muted-foreground">{subtitle}</p> : null}
        </div>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="flex items-center gap-3">
          <span className="mono-nums text-[28px] font-semibold leading-none tracking-tight text-slate-50">
            {percentText(usage)}
          </span>
          <span className="text-[11px] text-muted-foreground">in use</span>
        </div>
        <UsageBar value={usage} label={title} />
        <div className="space-y-2">
          {temperature !== undefined ? (
            <MetricRow
              label="Temperature"
              value={
                <span className="inline-flex items-center justify-end gap-1">
                  <Thermometer className="h-3.5 w-3.5 text-rose-300/80" />
                  {tempText(temperature)}
                </span>
              }
            />
          ) : null}
          {children}
        </div>
      </CardContent>
    </Card>
  );
}

function GpuCard({ gpu }: { gpu: HostGpuStats }) {
  const hasVram =
    gpu.memory_used_mb !== null &&
    gpu.memory_total_mb !== null &&
    gpu.memory_total_mb > 0;
  return (
    <ResourceCard
      icon={HardDrive}
      title={`GPU${gpu.index} · ${gpu.name}`}
      subtitle={gpu.vendor}
      usage={gpu.utilization_percent}
      temperature={gpu.temperature_c}
    >
      <MetricRow
        label="VRAM"
        value={
          hasVram
            ? `${formatNumber(gpu.memory_used_mb ?? 0, { maximumFractionDigits: 0 })} / ${formatNumber(gpu.memory_total_mb ?? 0, { maximumFractionDigits: 0 })} MB`
            : "—"
        }
        hint={hasVram ? undefined : "Not reported by this GPU"}
      />
    </ResourceCard>
  );
}

function MissingGpuCard({ index }: { index: number }) {
  return (
    <Card>
      <CardHeader className="pb-3">
        <CardTitle className="flex items-center gap-2 text-[13px]">
          <HardDrive className="h-4 w-4 text-slate-500" />
          GPU{index}
        </CardTitle>
      </CardHeader>
      <CardContent>
        <p className="text-[12px] text-muted-foreground">No GPU detected at this index.</p>
      </CardContent>
    </Card>
  );
}

function FanStat({ label, value }: { label: string; value: React.ReactNode }) {
  return (
    <div className="rounded-lg border border-white/[0.06] bg-white/[0.02] px-2.5 py-1.5">
      <p className="text-[9.5px] font-semibold uppercase tracking-[0.1em] text-muted-foreground/70">{label}</p>
      <p className="mono-nums mt-0.5 truncate text-[12.5px] font-semibold text-slate-100">{value}</p>
    </div>
  );
}

function fanModeLabel(mode: HostFan["mode"]): string {
  if (mode === "auto") return "Automatic";
  if (mode === "manual") return "Manual";
  if (mode === "off") return "Off";
  return "Unknown";
}

function FanCard({
  fan,
  onSaved,
}: {
  fan: HostFan;
  onSaved: (fan: HostFan) => void;
}) {
  const [percent, setPercent] = React.useState<number>(fan.percent ?? 50);
  const [busy, setBusy] = React.useState<"auto" | "manual" | null>(null);

  React.useEffect(() => {
    setPercent(fan.percent ?? 50);
  }, [fan.percent, fan.id]);

  const apply = async (mode: "auto" | "manual", value?: number) => {
    setBusy(mode);
    try {
      const targetPercent = mode === "manual" ? (value ?? percent) : null;
      const res = await fansApi.set(fan.id, {
        mode,
        ...(targetPercent !== null ? { percent: targetPercent } : {}),
      });
      onSaved(res.fan);
      toast.success(
        mode === "auto"
          ? `${fan.name}: automatic mode.`
          : `${fan.name}: manual ${targetPercent ?? percent}%.`,
      );
    } catch (err) {
      toast.error(getErrorMessage(err, "Could not change fan speed."));
    } finally {
      setBusy(null);
    }
  };

  return (
    <Card>
      <CardHeader className="pb-3">
        <CardTitle className="flex flex-wrap items-center gap-2 text-[13px]">
          <Fan className="h-4 w-4 shrink-0 text-cyan-300" />
          <span className="truncate">{fan.name}</span>
          <Badge variant="secondary" className="text-[10px]">
            {fanModeLabel(fan.mode)}
          </Badge>
          {!fan.controllable ? (
            <Badge variant="secondary" className="text-[10px] text-muted-foreground">
              Read-only
            </Badge>
          ) : null}
        </CardTitle>
        <p className="mt-1 truncate text-[11px] text-muted-foreground">
          {fan.chip} · hwmon{fan.has_pwm ? "" : " · speed sensor only"}
        </p>
      </CardHeader>
      <CardContent className="space-y-3">
        <div className="grid grid-cols-3 gap-2">
          <FanStat label="Speed" value={fan.percent !== null ? `${fan.percent}%` : "—"} />
          <FanStat
            label="RPM"
            value={fan.rpm !== null ? formatNumber(fan.rpm, { maximumFractionDigits: 0 }) : "—"}
          />
          <FanStat label="Temp" value={tempText(fan.temperature_c)} />
        </div>
        {fan.controllable ? (
          <div className="space-y-2.5 border-t border-white/[0.05] pt-2.5">
            <div className="flex flex-wrap items-center gap-2">
              <Button
                size="sm"
                variant={fan.mode === "auto" ? "default" : "outline"}
                disabled={busy !== null || !fan.auto_supported}
                onClick={() => void apply("auto")}
              >
                {busy === "auto" ? "Setting…" : "Automatic"}
              </Button>
              <Button
                size="sm"
                variant={fan.mode === "manual" ? "default" : "outline"}
                disabled={busy !== null || !fan.has_pwm}
                onClick={() => void apply("manual", percent)}
              >
                {busy === "manual" ? "Setting…" : `Manual ${percent}%`}
              </Button>
            </div>
            {fan.has_pwm ? (
              <div className="flex items-center gap-2">
                <input
                  type="range"
                  min={0}
                  max={100}
                  step={5}
                  value={percent}
                  onChange={(event) => setPercent(Number(event.target.value))}
                  disabled={busy !== null}
                  aria-label={`${fan.name} manual speed percent`}
                  className="w-full accent-cyan-400"
                />
                <span className="mono-nums w-10 text-right text-[11.5px] text-slate-200">{percent}%</span>
                <Button
                  size="sm"
                  variant="outline"
                  disabled={busy !== null}
                  onClick={() => void apply("manual", percent)}
                >
                  Set
                </Button>
              </div>
            ) : null}
            <p className="text-[10.5px] leading-relaxed text-muted-foreground/70">
              Manual mode writes the pwm control. Automatic mode returns the fan to the kernel driver curve.
            </p>
          </div>
        ) : (
          <p className="border-t border-white/[0.05] pt-2.5 text-[11px] leading-relaxed text-muted-foreground">
            {fan.has_pwm
              ? "Read-only: the app user cannot write this fan's controls. Run the one-time fan permission helper shown above as root to grant pwm write access."
              : "This sensor reports fan speed only. It has no speed control interface."}
          </p>
        )}
      </CardContent>
    </Card>
  );
}

export function DevicePage() {
  const [data, setData] = React.useState<HostStatsResponse | null>(null);
  const [loading, setLoading] = React.useState(true);
  const [refreshing, setRefreshing] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);
  const [fans, setFans] = React.useState<HostFan[]>([]);
  const [fanNotes, setFanNotes] = React.useState("");
  const [fanPermissionHint, setFanPermissionHint] = React.useState<string | null>(null);
  const [fanSetupCommand, setFanSetupCommand] = React.useState("");

  const loadFans = React.useCallback(async (signal?: AbortSignal) => {
    try {
      const next = await fansApi.list(signal);
      if (signal?.aborted) return;
      setFans(next.fans);
      setFanNotes(next.notes);
      setFanPermissionHint(next.permission_hint);
      setFanSetupCommand(next.setup_command);
    } catch {
      // Keep the previous fan list when a poll fails.
    }
  }, []);

  const load = React.useCallback(async (signal?: AbortSignal, silent = false) => {
    if (!silent) setRefreshing(true);
    try {
      const next = await hostApi.stats(signal);
      if (signal?.aborted) return;
      setData(next);
      setError(null);
    } catch (err) {
      if (signal?.aborted) return;
      setError(getErrorMessage(err, "Could not read device stats."));
    } finally {
      if (signal?.aborted) return;
      setLoading(false);
      if (!silent) setRefreshing(false);
    }
  }, []);

  React.useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    void loadFans(controller.signal);
    return () => controller.abort();
  }, [load, loadFans]);

  React.useEffect(() => {
    const timer = window.setInterval(() => {
      if (document.visibilityState === "visible") {
        void load(undefined, true);
        void loadFans();
      }
    }, POLL_MS);
    return () => window.clearInterval(timer);
  }, [load, loadFans]);

  const gpus = data?.gpus ?? [];
  const gpuByIndex = new Map(gpus.map((gpu) => [gpu.index, gpu]));
  const memory = data?.memory;
  const memorySummary =
    memory &&
    memory.used_mb !== null &&
    memory.total_mb !== null &&
    memory.total_mb > 0
      ? `${formatNumber(memory.used_mb, { maximumFractionDigits: 0 })} / ${formatNumber(memory.total_mb, { maximumFractionDigits: 0 })} MB`
      : "—";

  return (
    <div className="space-y-6">
      <PageHeader
        icon={Cpu}
        eyebrow="System"
        title="Device"
        description="Live CPU, GPU, memory, temperature and fan control for this computer. Readings come from the local system and are never stored. Refresh every 2 seconds."
        actions={
          <Button variant="outline" size="sm" onClick={() => void load()} disabled={refreshing}>
            <RefreshCw className={cn("h-3.5 w-3.5", refreshing && "animate-spin")} />
            Refresh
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
        <div className="grid gap-4 md:grid-cols-2">
          <Skeleton className="h-[240px] rounded-xl" />
          <Skeleton className="h-[240px] rounded-xl" />
          <Skeleton className="h-[240px] rounded-xl" />
          <Skeleton className="h-[240px] rounded-xl" />
        </div>
      ) : data ? (
        <div className="grid gap-4 md:grid-cols-2">
          <ResourceCard
            icon={Cpu}
            title="CPU"
            subtitle="Processor"
            usage={data.cpu.usage_percent}
            temperature={data.cpu.temperature_c}
          />
          <ResourceCard
            icon={MemoryStick}
            title="RAM"
            subtitle="System memory"
            usage={memory?.usage_percent}
          >
            <MetricRow label="Used / total" value={memorySummary} />
          </ResourceCard>
          {gpuByIndex.get(0) ? <GpuCard gpu={gpuByIndex.get(0)!} /> : <MissingGpuCard index={0} />}
          {gpuByIndex.get(1) ? <GpuCard gpu={gpuByIndex.get(1)!} /> : <MissingGpuCard index={1} />}
          {gpus
            .filter((gpu) => gpu.index > 1)
            .map((gpu) => (
              <GpuCard key={gpu.index} gpu={gpu} />
            ))}
        </div>
      ) : null}

      <section aria-label="Fan control" className="space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-[13px] font-semibold uppercase tracking-[0.12em] text-muted-foreground/80">
            Fan control
          </h2>
          <span className="text-[11px] text-muted-foreground/70">
            {fans.length} fan{fans.length === 1 ? "" : "s"} detected
          </span>
        </div>
        {fanPermissionHint ? (
          <Card className="border-amber-400/25">
            <CardContent className="flex items-start gap-2.5 p-4 text-[12px] leading-relaxed text-amber-100/90">
              <CircleAlert className="mt-0.5 h-4 w-4 shrink-0 text-amber-300" />
              <div className="min-w-0 space-y-1.5">
                <p>{fanPermissionHint}</p>
                {fanSetupCommand ? (
                  <code className="block overflow-x-auto whitespace-pre rounded-md border border-white/[0.08] bg-black/30 px-2.5 py-1.5 font-mono text-[11px] text-slate-200">
                    {fanSetupCommand}
                  </code>
                ) : null}
                <p className="text-[10.5px] text-amber-100/70">
                  The app never runs elevation commands itself. The helper installs a narrow udev rule for
                  <code className="mx-1 font-mono">pwmN</code>/<code className="mr-1 font-mono">pwmN_enable</code>
                  files only. Use <code className="font-mono">--uninstall</code> to undo it.
                </p>
              </div>
            </CardContent>
          </Card>
        ) : null}
        {fans.length === 0 ? (
          <Card>
            <CardContent className="flex items-start gap-2.5 p-4 text-[12px] leading-relaxed text-muted-foreground">
              <Fan className="mt-0.5 h-4 w-4 shrink-0 text-cyan-300/80" />
              <p>
                {fanNotes ||
                  "No fan sensors were found. Fan control uses Linux hwmon sysfs; this device does not expose fan sensors or pwm controls to the operating system."}
              </p>
            </CardContent>
          </Card>
        ) : (
          <div className="grid gap-4 md:grid-cols-2">
            {fans.map((fan) => (
              <FanCard
                key={fan.id}
                fan={fan}
                onSaved={(updated) =>
                  setFans((prev) => prev.map((item) => (item.id === updated.id ? updated : item)))
                }
              />
            ))}
          </div>
        )}
      </section>

      <div className="panel-inset flex items-start gap-2.5 p-3.5 text-[11.5px] leading-relaxed text-muted-foreground">
        <Thermometer className="mt-0.5 h-4 w-4 shrink-0 text-cyan-300/80" />
        <p>
          CPU and memory come from <code className="font-mono">/proc/stat</code> and{" "}
          <code className="font-mono">/proc/meminfo</code>. GPU usage and temperature come from{" "}
          <code className="font-mono">nvidia-smi</code> and the kernel <code className="font-mono">amdgpu</code>{" "}
          sensors. Fans come from <code className="font-mono">/sys/class/hwmon</code>; manual mode needs write
          permission to the pwm files. A missing sensor shows “—”. Values are not GPU load from other apps or a
          history graph.
        </p>
      </div>
    </div>
  );
}

export default DevicePage;
