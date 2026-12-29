import * as React from "react";
import {
  CircleAlert,
  CircleCheck,
  Clock,
  Gauge,
  HeartPulse,
  Info,
  Loader2,
  Power,
  RefreshCw,
  RotateCcw,
  Save,
  Server,
  Settings as SettingsIcon,
  ShieldCheck,
  TimerReset,
  TriangleAlert,
} from "lucide-react";
import { toast } from "sonner";
import { GatewayKeyCard } from "@/components/shared/GatewayKeyCard";
import { LanAccessCard } from "@/components/shared/LanAccessCard";
import { PageHeader } from "@/components/shared/PageHeader";
import { StatusBadge } from "@/components/shared/StatusBadge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { Switch } from "@/components/ui/switch";
import { settingsApi, systemApi } from "@/lib/api";
import { SYSTEMD_UNIT } from "@/lib/constants";
import type { ServiceState, Settings, SettingsKey, SettingsPatch } from "@/lib/types";
import { cn, formatRelative, getErrorMessage } from "@/lib/utils";

type FormValues = Record<SettingsKey, string>;

const FIELD_LABELS: Record<SettingsKey, string> = {
  gateway_rpm_limit: "Gateway RPM limit",
  gateway_tpm_limit: "Gateway TPM limit",
  gateway_concurrency: "Concurrent requests",
  request_timeout_seconds: "Request timeout",
  queue_timeout_seconds: "Queue timeout",
  max_retries: "Max retries",
  retry_base_delay_seconds: "Retry base delay",
  retry_max_delay_seconds: "Retry max delay",
  retry_after_max_wait_seconds: "Max Retry-After wait",
  provider_cooldown_seconds: "Provider cooldown",
  health_check_interval_seconds: "Health check interval",
};

function toForm(settings: Settings): FormValues {
  return {
    gateway_rpm_limit: String(settings.gateway_rpm_limit),
    gateway_tpm_limit: String(settings.gateway_tpm_limit),
    gateway_concurrency: String(settings.gateway_concurrency),
    request_timeout_seconds: String(settings.request_timeout_seconds),
    queue_timeout_seconds: String(settings.queue_timeout_seconds),
    max_retries: String(settings.max_retries),
    retry_base_delay_seconds: String(settings.retry_base_delay_seconds),
    retry_max_delay_seconds: String(settings.retry_max_delay_seconds),
    retry_after_max_wait_seconds: String(settings.retry_after_max_wait_seconds),
    provider_cooldown_seconds: String(settings.provider_cooldown_seconds),
    health_check_interval_seconds: String(settings.health_check_interval_seconds),
  };
}

interface FieldSpec {
  key: SettingsKey;
  label: string;
  hint: string;
  unit?: string;
  step?: string;
  min?: number;
  max?: number;
  integer?: boolean;
}

function parseForm(values: FormValues): { patch: SettingsPatch | null; errors: string[] } {
  const errors: string[] = [];
  const patch: Record<string, number> = {};
  const specs: Record<SettingsKey, { integer: boolean; min: number; max: number; label: string }> = {
    gateway_rpm_limit: { integer: true, min: 1, max: 100000, label: FIELD_LABELS.gateway_rpm_limit },
    gateway_tpm_limit: { integer: true, min: 0, max: 2_000_000_000, label: FIELD_LABELS.gateway_tpm_limit },
    gateway_concurrency: { integer: true, min: 1, max: 64, label: FIELD_LABELS.gateway_concurrency },
    request_timeout_seconds: { integer: false, min: 1, max: 900, label: FIELD_LABELS.request_timeout_seconds },
    queue_timeout_seconds: { integer: false, min: 0.1, max: 300, label: FIELD_LABELS.queue_timeout_seconds },
    max_retries: { integer: true, min: 0, max: 5, label: FIELD_LABELS.max_retries },
    retry_base_delay_seconds: { integer: false, min: 0.01, max: 30, label: FIELD_LABELS.retry_base_delay_seconds },
    retry_max_delay_seconds: { integer: false, min: 0.05, max: 300, label: FIELD_LABELS.retry_max_delay_seconds },
    retry_after_max_wait_seconds: { integer: false, min: 0, max: 300, label: FIELD_LABELS.retry_after_max_wait_seconds },
    provider_cooldown_seconds: { integer: false, min: 1, max: 3600, label: FIELD_LABELS.provider_cooldown_seconds },
    health_check_interval_seconds: { integer: true, min: 0, max: 86400, label: FIELD_LABELS.health_check_interval_seconds },
  };
  for (const key of Object.keys(specs) as SettingsKey[]) {
    const raw = values[key].trim();
    const spec = specs[key];
    if (raw === "") {
      errors.push(`${spec.label} is required.`);
      continue;
    }
    const num = Number(raw);
    if (!Number.isFinite(num)) {
      errors.push(`${spec.label} must be a number.`);
      continue;
    }
    if (spec.integer && !Number.isInteger(num)) {
      errors.push(`${spec.label} must be a whole number.`);
      continue;
    }
    if (num < spec.min || num > spec.max) {
      errors.push(`${spec.label} must be between ${spec.min} and ${spec.max}.`);
      continue;
    }
    patch[key] = num;
  }
  const interval = Number(values.health_check_interval_seconds);
  if (Number.isFinite(interval) && interval !== 0 && interval < 30) {
    errors.push("Health check interval must be 0 (off) or at least 30 seconds.");
  }
  if (Number(values.retry_max_delay_seconds) < Number(values.retry_base_delay_seconds)) {
    errors.push("Retry max delay must be greater than or equal to the retry base delay.");
  }
  return { patch: errors.length ? null : (patch as SettingsPatch), errors };
}

interface NumberSettingProps {
  spec: FieldSpec;
  value: string;
  onChange: (value: string) => void;
  disabled?: boolean;
}

function NumberSetting({ spec, value, onChange, disabled }: NumberSettingProps) {
  const id = `setting-${spec.key}`;
  return (
    <div className="space-y-1.5">
      <Label htmlFor={id}>{spec.label}</Label>
      <div className="relative">
        <Input
          id={id}
          type="number"
          inputMode={spec.integer ? "numeric" : "decimal"}
          value={value}
          min={spec.min}
          max={spec.max}
          step={spec.step ?? (spec.integer ? 1 : "any")}
          onChange={(e) => onChange(e.target.value)}
          disabled={disabled}
          className={cn("mono-nums", spec.unit && "pr-24")}
        />
        {spec.unit ? (
          <span className="pointer-events-none absolute right-3 top-1/2 -translate-y-1/2 text-[10.5px] text-muted-foreground/70">
            {spec.unit}
          </span>
        ) : null}
      </div>
      <p className="text-[10.5px] leading-relaxed text-muted-foreground/70">{spec.hint}</p>
    </div>
  );
}

function SettingGroup({
  icon: Icon,
  title,
  description,
  children,
}: {
  icon: React.ComponentType<{ className?: string }>;
  title: string;
  description: string;
  children: React.ReactNode;
}) {
  return (
    <Card>
      <CardHeader className="pb-3">
        <CardTitle className="flex items-center gap-2 text-[13px]">
          <Icon className="h-4 w-4 text-cyan-300" />
          {title}
        </CardTitle>
        <p className="text-[11.5px] leading-relaxed text-muted-foreground">{description}</p>
      </CardHeader>
      <CardContent className="grid gap-4 sm:grid-cols-2">{children}</CardContent>
    </Card>
  );
}

export function SettingsPage() {
  const [settings, setSettings] = React.useState<Settings | null>(null);
  const [form, setForm] = React.useState<FormValues | null>(null);
  const [loading, setLoading] = React.useState(true);
  const [saving, setSaving] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);
  const [fieldErrors, setFieldErrors] = React.useState<string[]>([]);
  const [service, setService] = React.useState<ServiceState | null>(null);
  const [serviceError, setServiceError] = React.useState<string | null>(null);
  const [autostartBusy, setAutostartBusy] = React.useState(false);
  const [nowMs, setNowMs] = React.useState(() => Date.now());

  const loadSettings = React.useCallback(async (signal?: AbortSignal) => {
    try {
      const next = await settingsApi.get(signal);
      if (signal?.aborted) return;
      setSettings(next);
      setForm(toForm(next));
      setError(null);
    } catch (err) {
      if (signal?.aborted) return;
      setError(getErrorMessage(err, "Could not load settings."));
    } finally {
      if (!signal?.aborted) setLoading(false);
    }
  }, []);

  const loadService = React.useCallback(async (signal?: AbortSignal) => {
    try {
      const next = await systemApi.getService(signal);
      if (signal?.aborted) return;
      setService(next);
      setServiceError(null);
    } catch (err) {
      if (signal?.aborted) return;
      setServiceError(getErrorMessage(err, "Could not read the service state."));
    }
  }, []);

  React.useEffect(() => {
    const controller = new AbortController();
    void loadSettings(controller.signal);
    void loadService(controller.signal);
    return () => controller.abort();
  }, [loadSettings, loadService]);

  React.useEffect(() => {
    const id = window.setInterval(() => setNowMs(Date.now()), 5000);
    return () => window.clearInterval(id);
  }, []);

  const dirty = React.useMemo(() => {
    if (!settings || !form) return false;
    const baseline = toForm(settings);
    return (Object.keys(baseline) as SettingsKey[]).some((key) => baseline[key] !== form[key]);
  }, [settings, form]);

  const setField = (key: SettingsKey, value: string) => {
    setForm((prev) => (prev ? { ...prev, [key]: value } : prev));
    if (fieldErrors.length) setFieldErrors([]);
  };

  const handleReset = () => {
    if (!settings) return;
    setForm(toForm(settings));
    setFieldErrors([]);
  };

  const handleSave = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!form || saving) return;
    const { patch, errors } = parseForm(form);
    if (!patch) {
      setFieldErrors(errors);
      return;
    }
    setSaving(true);
    setFieldErrors([]);
    try {
      const next = await settingsApi.update(patch);
      setSettings(next);
      setForm(toForm(next));
      toast.success("Settings saved", { description: "New requests use these limits immediately." });
    } catch (err) {
      setError(getErrorMessage(err, "Could not save settings."));
      toast.error("Could not save settings", { description: getErrorMessage(err) });
    } finally {
      setSaving(false);
    }
  };

  const handleAutostart = async (enabled: boolean) => {
    if (autostartBusy) return;
    setAutostartBusy(true);
    try {
      const next = await systemApi.setAutostart(enabled);
      setService(next);
      toast.success(enabled ? "Autostart enabled" : "Autostart disabled", {
        description: enabled
          ? "The gateway service starts when you log in."
          : "The gateway service no longer starts at login.",
      });
    } catch (err) {
      toast.error("Could not change autostart", { description: getErrorMessage(err) });
      void loadService();
    } finally {
      setAutostartBusy(false);
    }
  };

  const healthEnabled = form ? Number(form.health_check_interval_seconds) !== 0 : false;

  const admissionSpecs: FieldSpec[] = [
    {
      key: "gateway_rpm_limit",
      label: "Gateway RPM limit",
      hint: "Maximum accepted requests per rolling minute across all clients (1–100000).",
      unit: "req / min",
      min: 1,
      max: 100000,
      integer: true,
    },
    {
      key: "gateway_tpm_limit",
      label: "Gateway TPM limit",
      hint: "Rolling token budget per minute. 0 means no token limit.",
      unit: "tokens / min",
      min: 0,
      max: 2_000_000_000,
      integer: true,
    },
    {
      key: "gateway_concurrency",
      label: "Concurrent requests",
      hint: "In-flight slots. Extra requests wait in the queue (1–64).",
      unit: "slots",
      min: 1,
      max: 64,
      integer: true,
    },
    {
      key: "queue_timeout_seconds",
      label: "Queue timeout",
      hint: "How long a request may wait for a slot before returning 429 queue_timeout (0.1–300s).",
      unit: "seconds",
      min: 0.1,
      max: 300,
      step: "0.1",
    },
  ];

  const timeoutSpecs: FieldSpec[] = [
    {
      key: "request_timeout_seconds",
      label: "Request timeout",
      hint: "Overall upstream time budget per request, including retries (1–900s). A read timeout returns 504.",
      unit: "seconds",
      min: 1,
      max: 900,
      step: "0.5",
    },
  ];

  const retrySpecs: FieldSpec[] = [
    {
      key: "max_retries",
      label: "Max retries",
      hint: "Retries after the first attempt for 429 and 503 only (0–5). Never infinite, never on another account.",
      unit: "retries",
      min: 0,
      max: 5,
      integer: true,
    },
    {
      key: "retry_base_delay_seconds",
      label: "Retry base delay",
      hint: "Exponential backoff starts at this delay when the provider sends no Retry-After (0.01–30s).",
      unit: "seconds",
      min: 0.01,
      max: 30,
      step: "0.05",
    },
    {
      key: "retry_max_delay_seconds",
      label: "Retry max delay",
      hint: "Upper bound for computed backoff delays; must be at least the base delay (0.05–300s).",
      unit: "seconds",
      min: 0.05,
      max: 300,
      step: "0.1",
    },
    {
      key: "retry_after_max_wait_seconds",
      label: "Max Retry-After wait",
      hint: "Skip retrying when the provider asks to wait longer than this (0–300s).",
      unit: "seconds",
      min: 0,
      max: 300,
      step: "0.5",
    },
  ];

  const cooldownSpecs: FieldSpec[] = [
    {
      key: "provider_cooldown_seconds",
      label: "Provider cooldown",
      hint: "After a final 429/503, new requests fail fast for this long (1–3600s).",
      unit: "seconds",
      min: 1,
      max: 3600,
      step: "1",
    },
  ];

  return (
    <div className="space-y-6">
      <PageHeader
        icon={SettingsIcon}
        eyebrow="System"
        title="Settings"
        description="Tune admission limits, timeouts, retries, cooldowns and health checks, and manage the background service."
        actions={
          <>
            <Button variant="outline" size="sm" onClick={() => void loadSettings()} disabled={loading || saving}>
              <RefreshCw className={cn("h-3.5 w-3.5", loading && "animate-spin")} />
              Reload
            </Button>
            {dirty ? (
              <Button variant="outline" size="sm" onClick={handleReset} disabled={saving}>
                <RotateCcw className="h-3.5 w-3.5" />
                Discard changes
              </Button>
            ) : null}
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
          <Button variant="outline" size="sm" onClick={() => void loadSettings()}>
            Try again
          </Button>
        </div>
      ) : null}

      <form onSubmit={handleSave} className="space-y-4" noValidate>
        {loading && !form ? (
          <>
            <Skeleton className="h-[230px] rounded-xl" />
            <Skeleton className="h-[180px] rounded-xl" />
            <Skeleton className="h-[230px] rounded-xl" />
          </>
        ) : form ? (
          <>
            <SettingGroup
              icon={Gauge}
              title="Admission control"
              description="Local gateway limits enforced before any upstream call. They protect your provider account; they are not provider limits."
            >
              {admissionSpecs.map((spec) => (
                <NumberSetting
                  key={spec.key}
                  spec={spec}
                  value={form[spec.key]}
                  onChange={(v) => setField(spec.key, v)}
                  disabled={saving}
                />
              ))}
            </SettingGroup>

            <div className="grid gap-4 xl:grid-cols-2">
              <SettingGroup
                icon={Clock}
                title="Timeouts"
                description="Time budget for upstream attempts and retry sleeps. A read timeout returns 504 without retrying."
              >
                {timeoutSpecs.map((spec) => (
                  <NumberSetting
                    key={spec.key}
                    spec={spec}
                    value={form[spec.key]}
                    onChange={(v) => setField(spec.key, v)}
                    disabled={saving}
                  />
                ))}
              </SettingGroup>

              <SettingGroup
                icon={TimerReset}
                title="Cooldown"
                description="When a provider keeps returning 429 or 503 after all retries, the gateway pauses that provider instead of switching accounts."
              >
                {cooldownSpecs.map((spec) => (
                  <NumberSetting
                    key={spec.key}
                    spec={spec}
                    value={form[spec.key]}
                    onChange={(v) => setField(spec.key, v)}
                    disabled={saving}
                  />
                ))}
              </SettingGroup>
            </div>

            <SettingGroup
              icon={RefreshCw}
              title="Retries and backoff"
              description="Retries apply only to 429 and 503 responses on the same active account. Other errors are returned immediately."
            >
              {retrySpecs.map((spec) => (
                <NumberSetting
                  key={spec.key}
                  spec={spec}
                  value={form[spec.key]}
                  onChange={(v) => setField(spec.key, v)}
                  disabled={saving}
                />
              ))}
            </SettingGroup>

            <Card>
              <CardHeader className="pb-3">
                <CardTitle className="flex items-center gap-2 text-[13px]">
                  <HeartPulse className="h-4 w-4 text-emerald-300" />
                  Health checks
                </CardTitle>
                <p className="text-[11.5px] leading-relaxed text-muted-foreground">
                  Scheduled health checks send a real <code className="font-mono">max_tokens=1</code> request to the
                  active account only. They count as usage and appear in history. Off by default.
                </p>
              </CardHeader>
              <CardContent className="space-y-4">
                <div className="flex items-center justify-between gap-3 rounded-xl border border-white/[0.07] bg-white/[0.02] px-3.5 py-3">
                  <div>
                    <p className="text-[12.5px] font-medium text-slate-200">Scheduled health checks</p>
                    <p className="mt-0.5 text-[11px] text-muted-foreground">
                      {healthEnabled
                        ? `Runs every ${form.health_check_interval_seconds} seconds. The first check runs after one interval.`
                        : "Disabled (interval 0). Manual checks still work from Monitoring."}
                    </p>
                  </div>
                  <Switch
                    checked={healthEnabled}
                    disabled={saving}
                    onCheckedChange={(checked) => setField("health_check_interval_seconds", checked ? "300" : "0")}
                    aria-label="Scheduled health checks"
                  />
                </div>
                {healthEnabled ? (
                  <div className="max-w-xs">
                    <NumberSetting
                      spec={{
                        key: "health_check_interval_seconds",
                        label: "Health check interval",
                        hint: "Minimum 30 seconds; 0 disables the scheduler.",
                        unit: "seconds",
                        min: 30,
                        max: 86400,
                        integer: true,
                      }}
                      value={form.health_check_interval_seconds}
                      onChange={(v) => setField("health_check_interval_seconds", v)}
                      disabled={saving}
                    />
                  </div>
                ) : null}
              </CardContent>
            </Card>

            {fieldErrors.length > 0 ? (
              <div
                role="alert"
                className="rounded-lg border border-rose-400/25 bg-rose-500/[0.07] px-3.5 py-3 text-[12.5px] text-rose-200"
              >
                <p className="flex items-center gap-2 font-medium">
                  <CircleAlert className="h-4 w-4 text-rose-300" />
                  Fix these fields before saving:
                </p>
                <ul className="mt-1.5 list-disc space-y-0.5 pl-5">
                  {fieldErrors.map((msg) => (
                    <li key={msg}>{msg}</li>
                  ))}
                </ul>
              </div>
            ) : null}

            <div className="sticky bottom-4 z-20 flex flex-col items-stretch gap-3 rounded-xl border border-white/[0.09] bg-[#080d18]/90 px-4 py-3 shadow-[0_20px_50px_-18px_rgba(0,0,0,0.9)] backdrop-blur-xl sm:flex-row sm:items-center sm:justify-between">
              <p className="text-[11.5px] text-muted-foreground">
                {dirty ? (
                  <span className="inline-flex items-center gap-1.5 text-amber-200">
                    <TriangleAlert className="h-3.5 w-3.5" />
                    You have unsaved changes.
                  </span>
                ) : (
                  <span className="inline-flex items-center gap-1.5 text-emerald-300/90">
                    <CircleCheck className="h-3.5 w-3.5" />
                    All changes saved.
                  </span>
                )}
              </p>
              <div className="flex items-center gap-2">
                <Button type="button" variant="outline" onClick={handleReset} disabled={!dirty || saving}>
                  <RotateCcw className="h-3.5 w-3.5" />
                  Reset
                </Button>
                <Button type="submit" disabled={saving || !dirty}>
                  {saving ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Save className="h-3.5 w-3.5" />}
                  {saving ? "Saving…" : "Save settings"}
                </Button>
              </div>
            </div>
          </>
        ) : null}
      </form>

      {/* Service management */}
      <Card>
        <CardHeader className="flex-row items-start justify-between gap-3 pb-3">
          <div>
            <CardTitle className="flex items-center gap-2 text-[13px]">
              <Server className="h-4 w-4 text-cyan-300" />
              Background service
            </CardTitle>
            <p className="mt-1 text-[11.5px] leading-relaxed text-muted-foreground">
              The gateway runs as a systemd user service. LAN requests are blocked unless LAN access is on. Autostart at
              login is off unless you turn it on here.
            </p>
          </div>
          <Button variant="outline" size="sm" onClick={() => void loadService()}>
            <RefreshCw className="h-3.5 w-3.5" />
            Refresh
          </Button>
        </CardHeader>
        <CardContent className="space-y-4">
          {serviceError ? (
            <p className="flex items-start gap-2 rounded-lg border border-amber-400/20 bg-amber-400/[0.05] px-3 py-2 text-[11.5px] text-amber-100/90">
              <TriangleAlert className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-300" />
              {serviceError}
            </p>
          ) : null}
          {service ? (
            <>
              <div className="grid gap-2.5 sm:grid-cols-2 lg:grid-cols-4">
                <div className="panel-inset px-3 py-2.5">
                  <p className="text-[10px] font-semibold uppercase tracking-[0.1em] text-muted-foreground/70">Unit</p>
                  <p className="mt-1 truncate font-mono text-[11.5px] text-slate-100" title={service.unit_name}>
                    {service.unit_name}
                  </p>
                </div>
                <div className="panel-inset px-3 py-2.5">
                  <p className="text-[10px] font-semibold uppercase tracking-[0.1em] text-muted-foreground/70">Installed</p>
                  <div className="mt-1">
                    <StatusBadge
                      status={service.installed ? "active" : "inactive"}
                      label={service.installed ? "Installed" : "Not installed"}
                      tone={service.installed ? "success" : "muted"}
                    />
                  </div>
                </div>
                <div className="panel-inset px-3 py-2.5">
                  <p className="text-[10px] font-semibold uppercase tracking-[0.1em] text-muted-foreground/70">Running</p>
                  <div className="mt-1">
                    <StatusBadge
                      status={service.active ? "live" : "stopped"}
                      label={service.active ? "Active" : "Stopped"}
                      tone={service.active ? "success" : "warning"}
                      pulse={service.active}
                    />
                  </div>
                </div>
                <div className="panel-inset px-3 py-2.5">
                  <p className="text-[10px] font-semibold uppercase tracking-[0.1em] text-muted-foreground/70">Autostart</p>
                  <div className="mt-1">
                    <StatusBadge
                      status={service.autostart_enabled ? "enabled" : "disabled"}
                      label={service.autostart_enabled ? "Enabled" : "Disabled"}
                      tone={service.autostart_enabled ? "success" : "muted"}
                    />
                  </div>
                </div>
              </div>
              <div className="flex flex-col gap-3 rounded-xl border border-white/[0.07] bg-white/[0.02] px-3.5 py-3 sm:flex-row sm:items-center sm:justify-between">
                <div className="flex items-start gap-2.5">
                  <Power className="mt-0.5 h-4 w-4 shrink-0 text-cyan-300" />
                  <div>
                    <p className="text-[12.5px] font-medium text-slate-200">Start at login (autostart)</p>
                    <p className="mt-0.5 text-[11px] leading-relaxed text-muted-foreground">
                      {service.available
                        ? service.installed
                          ? `Toggles systemctl --user enable/disable ${SYSTEMD_UNIT}.`
                          : `Install the unit first (run install.sh) to enable ${SYSTEMD_UNIT}.`
                        : "systemctl --user is not available in this session."}
                    </p>
                  </div>
                </div>
                <div className="flex items-center gap-2">
                  {!service.installed && service.available ? <StatusBadge status="disabled" label="Unit missing" tone="warning" /> : null}
                  <Switch
                    checked={service.autostart_enabled}
                    onCheckedChange={(checked) => void handleAutostart(checked)}
                    disabled={!service.available || !service.installed || autostartBusy}
                    aria-label="Autostart at login"
                  />
                </div>
              </div>
              <p className="flex items-start gap-2 text-[11px] leading-relaxed text-muted-foreground/80">
                <ShieldCheck className="mt-0.5 h-3.5 w-3.5 shrink-0 text-emerald-400/80" />
                Service commands are fixed to this unit; the setting never runs arbitrary shell commands. Last checked{" "}
                {formatRelative(nowMs / 1000, nowMs)}.
              </p>
            </>
          ) : !serviceError ? (
            <Skeleton className="h-[120px] rounded-xl" />
          ) : null}
        </CardContent>
      </Card>

      <GatewayKeyCard />

      <LanAccessCard />

      <div className="panel-inset flex items-start gap-2.5 p-3.5 text-[11.5px] leading-relaxed text-muted-foreground">
        <Info className="mt-0.5 h-4 w-4 shrink-0 text-cyan-300/80" />
        <p>
          Settings are stored in the local SQLite database and validated on the server. Unknown keys, out-of-range
          values and unsafe combinations are rejected with a clear message. Provider API keys are never part of
          settings. Use the Login and gateway key card above to change the gateway key.
        </p>
      </div>
    </div>
  );
}

export default SettingsPage;
