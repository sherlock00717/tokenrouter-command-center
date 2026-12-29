import * as React from "react";
import { Link } from "react-router-dom";
import {
  CircleAlert,
  CircleCheck,
  CircleX,
  Database,
  FlaskConical,
  Globe,
  HardDrive,
  KeyRound,
  Loader2,
  Pencil,
  Plus,
  Power,
  PowerOff,
  RefreshCw,
  Server,
  ShieldCheck,
  Trash2,
  TriangleAlert,
  Zap,
} from "lucide-react";
import { toast } from "sonner";
import { PageHeader } from "@/components/shared/PageHeader";
import { EmptyState } from "@/components/shared/EmptyState";
import { ConnectionBadge, StatusBadge } from "@/components/shared/StatusBadge";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import { accountsApi, ollamaApi } from "@/lib/api";
import type {
  Account,
  AccountCreateInput,
  AccountUpdateInput,
  OllamaModel,
  ProxyMode,
  TestResult,
} from "@/lib/types";
import {
  cn,
  formatMs,
  formatRelative,
  formatTokens,
  getErrorMessage,
  truncate,
} from "@/lib/utils";

const OLLAMA_PROVIDER = "Ollama (local)";
const OLLAMA_BASE_URL = "http://127.0.0.1:11434/v1";

function isOllamaProvider(provider: string): boolean {
  return provider.trim().toLowerCase().includes("ollama");
}

interface FormState {
  name: string;
  provider: string;
  base_url: string;
  model: string;
  api_key: string;
  proxy_mode: ProxyMode;
  proxy_url: string;
  enabled: boolean;
  quota_rpm: string;
  quota_tpm: string;
  daily_token_limit: string;
  monthly_token_limit: string;
  provider_rpm_limit: string;
  provider_tpm_limit: string;
  provider_limit_source: string;
}

const EMPTY_FORM: FormState = {
  name: "",
  provider: "",
  base_url: "",
  model: "",
  api_key: "",
  proxy_mode: "direct",
  proxy_url: "",
  enabled: true,
  quota_rpm: "",
  quota_tpm: "",
  daily_token_limit: "",
  monthly_token_limit: "",
  provider_rpm_limit: "",
  provider_tpm_limit: "",
  provider_limit_source: "",
};

function formFromAccount(account: Account): FormState {
  const num = (v: number | null | undefined) => (v === null || v === undefined ? "" : String(v));
  return {
    name: account.name,
    provider: account.provider,
    base_url: account.base_url,
    model: account.model,
    api_key: "",
    proxy_mode: account.proxy_mode ?? (account.proxy_enabled ? "manual" : "direct"),
    proxy_url: "",
    enabled: account.enabled,
    quota_rpm: num(account.quota_rpm),
    quota_tpm: num(account.quota_tpm),
    daily_token_limit: num(account.daily_token_limit),
    monthly_token_limit: num(account.monthly_token_limit),
    provider_rpm_limit: num(account.provider_rpm_limit),
    provider_tpm_limit: num(account.provider_tpm_limit),
    provider_limit_source: account.provider_limit_source ?? "",
  };
}


function proxySummary(account: Account): string {
  const mode = account.proxy_mode ?? (account.proxy_enabled ? "manual" : "direct");
  if (mode === "manual") {
    if (account.proxy_enabled && account.proxy_configured) return `Proxy: ${account.proxy_display}`;
    if (account.proxy_configured) return "Direct connection (proxy saved, off)";
    return "Direct connection";
  }
  if (mode === "pool") return "Proxy: auto pool (rotates on failure)";
  if (mode === "tor") return "Proxy: Tor routing";
  return account.proxy_configured ? "Direct connection (proxy saved, off)" : "Direct connection";
}

function parseOptionalInt(value: string, label: string): number | null {
  const trimmed = value.trim();
  if (!trimmed) return null;
  if (!/^\d+$/.test(trimmed)) {
    throw new Error(`${label} must be a whole number of 0 or more, or empty.`);
  }
  const parsed = Number(trimmed);
  if (!Number.isSafeInteger(parsed)) throw new Error(`${label} is too large.`);
  return parsed;
}

/* ------------------------------------------------------------------ */
/* Account form dialog                                                 */
/* ------------------------------------------------------------------ */

interface AccountDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  editing: Account | null;
  onSaved: () => void;
  preset?: "ollama" | null;
}

function AccountDialog({ open, onOpenChange, editing, onSaved, preset = null }: AccountDialogProps) {
  const [form, setForm] = React.useState<FormState>(EMPTY_FORM);
  const [error, setError] = React.useState<string | null>(null);
  const [saving, setSaving] = React.useState(false);
  const [showKey, setShowKey] = React.useState(false);
  const [showProxy, setShowProxy] = React.useState(false);
  const [ollamaModels, setOllamaModels] = React.useState<OllamaModel[]>([]);
  const [ollamaLoading, setOllamaLoading] = React.useState(false);
  const [ollamaAvailable, setOllamaAvailable] = React.useState(false);
  const [ollamaError, setOllamaError] = React.useState<string | null>(null);
  const [ollamaBaseUrl, setOllamaBaseUrl] = React.useState(OLLAMA_BASE_URL);

  const loadOllamaModels = React.useCallback(async () => {
    setOllamaLoading(true);
    setOllamaError(null);
    try {
      const res = await ollamaApi.models();
      setOllamaModels(res.models ?? []);
      setOllamaAvailable(Boolean(res.available));
      setOllamaError(res.error ?? null);
      const detectedBase = res.openai_base_url || OLLAMA_BASE_URL;
      setOllamaBaseUrl(detectedBase);
      // Follow the host URL set on the Local AI page unless the user typed another URL.
      setForm((prev) =>
        isOllamaProvider(prev.provider) && (prev.base_url === "" || prev.base_url === OLLAMA_BASE_URL)
          ? { ...prev, base_url: detectedBase }
          : prev,
      );
    } catch (err) {
      setOllamaModels([]);
      setOllamaAvailable(false);
      setOllamaError(getErrorMessage(err, "Could not reach Ollama."));
    } finally {
      setOllamaLoading(false);
    }
  }, []);

  React.useEffect(() => {
    if (!open) return;
    const next =
      editing
        ? formFromAccount(editing)
        : preset === "ollama"
          ? {
              ...EMPTY_FORM,
              name: "Ollama local",
              provider: OLLAMA_PROVIDER,
              base_url: OLLAMA_BASE_URL,
            }
          : EMPTY_FORM;
    setForm(next);
    setError(null);
    setShowKey(false);
    setShowProxy(false);
    if (isOllamaProvider(next.provider)) {
      void loadOllamaModels();
    }
  }, [open, editing, preset, loadOllamaModels]);

  const set = <K extends keyof FormState>(key: K, value: FormState[K]) => {
    setForm((prev) => ({ ...prev, [key]: value }));
    if (error) setError(null);
  };

  const handleSubmit = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (saving) return;
    setError(null);

    const name = form.name.trim();
    const provider = form.provider.trim();
    const baseUrl = form.base_url.trim();
    const model = form.model.trim();
    if (!name) return setError("Enter an account name.");
    if (!provider) return setError("Enter a provider name.");
    if (!baseUrl) return setError("Enter the provider base URL (for example https://api.tokenrouter.com/v1).");
    if (!/^https?:\/\//i.test(baseUrl)) return setError("Base URL must start with https:// (or http:// for localhost).");
    if (!model) return setError("Enter the upstream model ID.");
    const apiKey = form.api_key.trim();
    if (!editing && !apiKey && !isOllamaProvider(provider)) return setError("Enter the provider API key.");
    const proxyUrl = form.proxy_url.trim();
    if (form.proxy_mode === "manual" && !proxyUrl && !(editing?.proxy_configured ?? false)) {
      return setError("Enter a proxy URL, or choose another connection route.");
    }
    if (proxyUrl && !/^(https?|socks5h?):\/\//i.test(proxyUrl)) {
      return setError("Proxy URL must start with http://, https://, socks5://, or socks5h://.");
    }

    let quotas: Pick<
      AccountUpdateInput,
      | "quota_rpm"
      | "quota_tpm"
      | "daily_token_limit"
      | "monthly_token_limit"
      | "provider_rpm_limit"
      | "provider_tpm_limit"
    >;
    try {
      quotas = {
        quota_rpm: parseOptionalInt(form.quota_rpm, "Per-account RPM limit"),
        quota_tpm: parseOptionalInt(form.quota_tpm, "Per-account TPM limit"),
        daily_token_limit: parseOptionalInt(form.daily_token_limit, "Daily token limit"),
        monthly_token_limit: parseOptionalInt(form.monthly_token_limit, "Monthly token limit"),
        provider_rpm_limit: parseOptionalInt(form.provider_rpm_limit, "Published RPM limit"),
        provider_tpm_limit: parseOptionalInt(form.provider_tpm_limit, "Published TPM limit"),
      };
    } catch (err) {
      return setError(getErrorMessage(err));
    }

    setSaving(true);
    try {
      if (editing) {
        const payload: AccountUpdateInput = {
          name,
          provider,
          base_url: baseUrl,
          model,
          enabled: form.enabled,
          provider_limit_source: form.provider_limit_source.trim(),
          proxy_enabled: form.proxy_mode !== "direct",
          proxy_mode: form.proxy_mode,
          ...quotas,
          ...(apiKey ? { api_key: apiKey } : {}),
          ...(proxyUrl ? { proxy_url: proxyUrl } : {}),
        };
        await accountsApi.update(editing.id, payload);
        toast.success("Account updated", {
          description: apiKey ? "The provider key was replaced and re-encrypted." : "Saved without changing the provider key.",
        });
      } else {
        const payload: AccountCreateInput = {
          name,
          provider,
          base_url: baseUrl,
          model,
          api_key: apiKey,
          enabled: form.enabled,
          provider_limit_source: form.provider_limit_source.trim(),
          proxy_enabled: form.proxy_mode !== "direct",
          proxy_mode: form.proxy_mode,
          ...quotas,
          ...(proxyUrl ? { proxy_url: proxyUrl } : {}),
        };
        const created = await accountsApi.create(payload);
        toast.success("Account added", {
          description: created.enabled
            ? `${created.name} joined the active rotation.`
            : `${created.name} was saved. Enable it to join the rotation.`,
        });
      }
      onSaved();
      onOpenChange(false);
    } catch (err) {
      setError(getErrorMessage(err, "Could not save the account."));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={(next) => (!saving ? onOpenChange(next) : undefined)}>
      <DialogContent className="max-w-2xl">
        <DialogHeader>
          <DialogTitle>
            {editing
              ? `Edit ${editing.name}`
              : isOllamaProvider(form.provider)
                ? "Add local model from Ollama"
                : "Add model endpoint"}
          </DialogTitle>
          <DialogDescription>
            {editing
              ? "Update connection details or limits. Leave the API key or proxy URL empty to keep the stored value."
              : isOllamaProvider(form.provider)
                ? "Add a local Ollama model. Ollama must run on this computer. No API key is needed."
                : "Connect one OpenAI-compatible model endpoint. Local endpoints need no API key. Keys and proxy URLs are encrypted at rest and never shown again."}
          </DialogDescription>
        </DialogHeader>

        <form onSubmit={handleSubmit} noValidate className="space-y-5">
          <div className="grid gap-4 sm:grid-cols-2">
            <div className="space-y-1.5">
              <Label htmlFor="acc-name">Account name</Label>
              <Input
                id="acc-name"
                value={form.name}
                onChange={(e) => set("name", e.target.value)}
                placeholder="My account"
                maxLength={80}
                autoFocus
                disabled={saving}
              />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="acc-provider">Provider</Label>
              <Input
                id="acc-provider"
                value={form.provider}
                onChange={(e) => set("provider", e.target.value)}
                placeholder="Leave empty for Local"
                maxLength={80}
                disabled={saving}
              />
            </div>
            <div className="space-y-1.5 sm:col-span-2">
              <Label htmlFor="acc-url">Base URL</Label>
              <Input
                id="acc-url"
                value={form.base_url}
                onChange={(e) => set("base_url", e.target.value)}
                placeholder="http://127.0.0.1:11434/v1"
                className="font-mono text-[12.5px]"
                autoComplete="off"
                spellCheck={false}
                disabled={saving}
              />
              <p className="text-[11px] leading-relaxed text-muted-foreground/80">
                OpenAI-compatible API root. The gateway calls <code className="font-mono">&lt;base URL&gt;/chat/completions</code>.
                Remote hosts must use https.
              </p>
            </div>
            <div className="space-y-1.5 sm:col-span-2">
              <Label htmlFor="acc-model">Upstream model ID</Label>
              <Input
                id="acc-model"
                value={form.model}
                onChange={(e) => set("model", e.target.value)}
                placeholder="Model ID"
                className="font-mono text-[12.5px]"
                autoComplete="off"
                spellCheck={false}
                disabled={saving}
              />
              <p className="text-[11px] leading-relaxed text-muted-foreground/80">
                Clients request this model ID. The gateway forwards it upstream.
              </p>
              {isOllamaProvider(form.provider) ? (
                <div className="space-y-2 rounded-xl border border-white/[0.07] bg-white/[0.02] p-3">
                  <div className="flex items-center justify-between gap-2">
                    <p className="text-[11.5px] font-medium text-slate-200">Local Ollama models</p>
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      onClick={() => void loadOllamaModels()}
                      disabled={ollamaLoading || saving}
                    >
                      {ollamaLoading ? (
                        <Loader2 className="h-3.5 w-3.5 animate-spin" />
                      ) : (
                        <RefreshCw className="h-3.5 w-3.5" />
                      )}
                      Check Ollama
                    </Button>
                  </div>
                  {ollamaLoading ? (
                    <p className="text-[11px] text-muted-foreground">
                      Looking for local models at {ollamaBaseUrl.replace(/\/v1$/, "")}…
                    </p>
                  ) : ollamaAvailable ? (
                    ollamaModels.length > 0 ? (
                      <>
                        <select
                          id="acc-ollama-model"
                          value={ollamaModels.some((m) => m.name === form.model) ? form.model : ""}
                          onChange={(e) => set("model", e.target.value)}
                          disabled={saving}
                          aria-label="Choose a local Ollama model"
                          className="h-9 w-full rounded-lg border border-white/[0.08] bg-white/[0.03] px-3 font-mono text-[12px] text-slate-100 outline-none transition-colors focus-visible:ring-2 focus-visible:ring-cyan-400/40 disabled:opacity-50"
                        >
                          <option value="">Choose a local model…</option>
                          {ollamaModels.map((model) => (
                            <option key={model.name} value={model.name}>
                              {model.name}
                              {model.parameter_size ? ` (${model.parameter_size})` : ""}
                            </option>
                          ))}
                        </select>
                        <p className="text-[11px] leading-relaxed text-muted-foreground/80">
                          Pick a model from Ollama, or type a model name above.
                        </p>
                      </>
                    ) : (
                      <p className="text-[11px] leading-relaxed text-muted-foreground/80">
                        Ollama is running, but it has no models. Pull one with{" "}
                        <code className="font-mono">ollama pull llama3.2</code>, then check again.
                      </p>
                    )
                  ) : (
                    <p className="text-[11px] leading-relaxed text-amber-200/90">
                      {ollamaError ?? "Ollama is not reachable. Start Ollama, then check again."} You can still type a
                      model name above.
                    </p>
                  )}
                  <p className="text-[11px] leading-relaxed text-muted-foreground/80">
                    Ollama runs on this computer, so no API key is needed. The gateway sends requests to{" "}
                    <code className="font-mono">{ollamaBaseUrl}/chat/completions</code>.
                  </p>
                </div>
              ) : null}
            </div>
            <div className="space-y-1.5 sm:col-span-2">
              <Label htmlFor="acc-key">
                {editing ? "Replace provider API key (optional)" : "Provider API key"}
              </Label>
              <div className="relative">
                <KeyRound className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground/60" />
                <Input
                  id="acc-key"
                  type={showKey ? "text" : "password"}
                  value={form.api_key}
                  onChange={(e) => set("api_key", e.target.value)}
                  placeholder={
                    editing
                      ? "Leave empty to keep the stored key"
                      : isOllamaProvider(form.provider)
                        ? "Not needed for local Ollama (optional)"
                        : "Paste the provider API key"
                  }
                  autoComplete="off"
                  autoCapitalize="off"
                  spellCheck={false}
                  disabled={saving}
                  className="pl-9 pr-16 font-mono text-[12.5px]"
                />
                <button
                  type="button"
                  onClick={() => setShowKey((v) => !v)}
                  className="absolute right-2 top-1/2 -translate-y-1/2 rounded px-2 py-1 text-[11px] text-muted-foreground hover:bg-white/[0.06] hover:text-slate-200"
                  tabIndex={-1}
                  aria-label={showKey ? "Hide provider key" : "Show provider key"}
                >
                  {showKey ? "Hide" : "Show"}
                </button>
              </div>
              <p className="flex items-start gap-1.5 text-[11px] leading-relaxed text-muted-foreground/80">
                <ShieldCheck className="mt-0.5 h-3.5 w-3.5 shrink-0 text-emerald-400/80" />
                Write-only: encrypted with a local key before it is stored. It is never returned by the API or shown
                in logs, exports, or the browser.
              </p>
            </div>
          </div>

          <div className="flex items-center justify-between gap-3 rounded-xl border border-white/[0.07] bg-white/[0.02] px-3.5 py-3">
            <div>
              <p className="text-[12.5px] font-medium text-slate-200">Enabled</p>
              <p className="mt-0.5 text-[11px] text-muted-foreground">
                Disabled accounts cannot serve traffic and lose the active state.
              </p>
            </div>
            <Switch
              checked={form.enabled}
              onCheckedChange={(v) => set("enabled", v)}
              disabled={saving}
              aria-label="Account enabled"
            />
          </div>

          <fieldset className="space-y-3 rounded-xl border border-white/[0.07] bg-white/[0.02] p-3.5">
            <legend className="px-1 text-[10.5px] font-semibold uppercase tracking-[0.12em] text-muted-foreground/75">
              Proxy — optional
            </legend>
            <div className="space-y-1.5">
              <Label htmlFor="acc-proxy-mode">Connection route</Label>
              <select
                id="acc-proxy-mode"
                value={form.proxy_mode}
                onChange={(e) => set("proxy_mode", e.target.value as ProxyMode)}
                disabled={saving}
                className="h-9 w-full rounded-lg border border-white/[0.08] bg-white/[0.03] px-3 text-[12.5px] text-slate-100 outline-none transition-colors focus-visible:ring-2 focus-visible:ring-cyan-400/40 disabled:opacity-50"
              >
                <option value="direct">Direct connection (no proxy)</option>
                <option value="manual">Manual proxy URL</option>
                <option value="pool">Auto pool (rotate on failure)</option>
                <option value="tor">Tor routing (127.0.0.1:9050)</option>
              </select>
              {form.proxy_mode === "direct" ? (
                <p className="text-[11px] leading-relaxed text-muted-foreground/80">
                  The gateway connects directly. This is the default.
                </p>
              ) : null}
              {form.proxy_mode === "pool" ? (
                <p className="text-[11px] leading-relaxed text-muted-foreground/80">
                  The gateway picks a proxy from the pool automatically and tries the next proxy when one fails.
                  Manage the list on the{" "}
                  <Link to="/proxies" className="text-cyan-300 underline-offset-2 hover:underline">
                    Proxy Pool
                  </Link>{" "}
                  page.
                </p>
              ) : null}
              {form.proxy_mode === "tor" ? (
                <p className="text-[11px] leading-relaxed text-muted-foreground/80">
                  All upstream requests for this account use the local Tor SOCKS endpoint. Tor must be running on
                  this computer.
                </p>
              ) : null}
            </div>
            {form.proxy_mode === "manual" ? (
              <div className="space-y-1.5">
                <Label htmlFor="acc-proxy-url">Proxy URL</Label>
                <div className="relative">
                  <Globe className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground/60" />
                  <Input
                    id="acc-proxy-url"
                    type={showProxy ? "text" : "password"}
                    value={form.proxy_url}
                    onChange={(e) => set("proxy_url", e.target.value)}
                    placeholder={editing?.proxy_configured ? "Leave empty to keep the stored proxy URL" : "http://proxy.example.com:8080"}
                    autoComplete="off"
                    autoCapitalize="off"
                    spellCheck={false}
                    disabled={saving}
                    className="pl-9 pr-16 font-mono text-[12.5px]"
                  />
                  <button
                    type="button"
                    onClick={() => setShowProxy((v) => !v)}
                    className="absolute right-2 top-1/2 -translate-y-1/2 rounded px-2 py-1 text-[11px] text-muted-foreground hover:bg-white/[0.06] hover:text-slate-200"
                    tabIndex={-1}
                    aria-label={showProxy ? "Hide proxy URL" : "Show proxy URL"}
                  >
                    {showProxy ? "Hide" : "Show"}
                  </button>
                </div>
                {editing?.proxy_configured ? (
                  <p className="text-[11px] leading-relaxed text-muted-foreground/80">
                    Saved proxy: <span className="font-mono text-slate-300">{editing.proxy_display}</span>. Leave the URL
                    empty to keep it; choose direct connection to stop using it.
                  </p>
                ) : null}
                <p className="flex items-start gap-1.5 text-[11px] leading-relaxed text-muted-foreground/80">
                  <ShieldCheck className="mt-0.5 h-3.5 w-3.5 shrink-0 text-emerald-400/80" />
                  Supports http://, https://, socks5://, and socks5h://. Proxy credentials are encrypted at rest and are
                  never returned by the API.
                </p>
              </div>
            ) : null}
          </fieldset>

          <fieldset className="space-y-3 rounded-xl border border-white/[0.07] bg-white/[0.02] p-3.5">
            <legend className="px-1 text-[10.5px] font-semibold uppercase tracking-[0.12em] text-muted-foreground/75">
              Hard stops — gateway-enforced
            </legend>
            <div className="grid gap-3 sm:grid-cols-2">
              <NumberField
                id="acc-quota-rpm"
                label="Requests / min"
                hint="0 or empty = no per-account RPM cap"
                value={form.quota_rpm}
                onChange={(v) => set("quota_rpm", v)}
                disabled={saving}
              />
              <NumberField
                id="acc-quota-tpm"
                label="Tokens / min"
                hint="0 or empty = no per-account TPM cap"
                value={form.quota_tpm}
                onChange={(v) => set("quota_tpm", v)}
                disabled={saving}
              />
              <NumberField
                id="acc-daily"
                label="Daily token limit"
                hint="Resets at 00:00 UTC"
                value={form.daily_token_limit}
                onChange={(v) => set("daily_token_limit", v)}
                disabled={saving}
              />
              <NumberField
                id="acc-monthly"
                label="Monthly token limit"
                hint="Resets at the start of each UTC month"
                value={form.monthly_token_limit}
                onChange={(v) => set("monthly_token_limit", v)}
                disabled={saving}
              />
            </div>
            <p className="text-[11px] leading-relaxed text-muted-foreground/70">
              When a hard stop is reached, the gateway returns 429 with the reset time. It never switches to another
              account automatically.
            </p>
          </fieldset>

          <fieldset className="space-y-3 rounded-xl border border-white/[0.07] bg-white/[0.02] p-3.5">
            <legend className="px-1 text-[10.5px] font-semibold uppercase tracking-[0.12em] text-muted-foreground/75">
              Provider-published limits — display only
            </legend>
            <div className="grid gap-3 sm:grid-cols-2">
              <NumberField
                id="acc-pub-rpm"
                label="Published RPM"
                hint="Only if your plan states it"
                value={form.provider_rpm_limit}
                onChange={(v) => set("provider_rpm_limit", v)}
                disabled={saving}
              />
              <NumberField
                id="acc-pub-tpm"
                label="Published TPM"
                hint="Only if your plan states it"
                value={form.provider_tpm_limit}
                onChange={(v) => set("provider_tpm_limit", v)}
                disabled={saving}
              />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="acc-pub-source">Source / note</Label>
              <Textarea
                id="acc-pub-source"
                value={form.provider_limit_source}
                onChange={(e) => set("provider_limit_source", e.target.value)}
                placeholder="Where these numbers come from, e.g. provider plan page, 2026-12-25"
                rows={2}
                maxLength={500}
                disabled={saving}
                className="min-h-[64px]"
              />
            </div>
            <p className="text-[11px] leading-relaxed text-muted-foreground/70">
              The console never invents or estimates provider limits. Leave these empty if the provider does not
              publish limits for your plan.
            </p>
          </fieldset>

          {error ? (
            <div
              role="alert"
              className="flex items-start gap-2.5 rounded-lg border border-rose-400/25 bg-rose-500/[0.08] px-3.5 py-3 text-[12.5px] leading-relaxed text-rose-200"
            >
              <CircleAlert className="mt-0.5 h-4 w-4 shrink-0 text-rose-300" />
              <span>{error}</span>
            </div>
          ) : null}

          <DialogFooter>
            <Button type="button" variant="outline" onClick={() => onOpenChange(false)} disabled={saving}>
              Cancel
            </Button>
            <Button type="submit" disabled={saving}>
              {saving ? <Loader2 className="h-4 w-4 animate-spin" /> : null}
              {editing ? "Save changes" : "Add account"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function NumberField({
  id,
  label,
  hint,
  value,
  onChange,
  disabled,
}: {
  id: string;
  label: string;
  hint: string;
  value: string;
  onChange: (value: string) => void;
  disabled?: boolean;
}) {
  return (
    <div className="space-y-1.5">
      <Label htmlFor={id}>{label}</Label>
      <Input
        id={id}
        inputMode="numeric"
        value={value}
        onChange={(e) => onChange(e.target.value.replace(/[^\d]/g, ""))}
        placeholder="No limit"
        disabled={disabled}
        className="mono-nums"
      />
      <p className="text-[10.5px] text-muted-foreground/70">{hint}</p>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Test result banner                                                  */
/* ------------------------------------------------------------------ */

function TestResultBanner({ result }: { result: TestResult }) {
  return (
    <div
      className={cn(
        "flex items-start gap-2.5 rounded-lg border px-3 py-2.5 text-[12px] leading-relaxed",
        result.ok
          ? "border-emerald-400/25 bg-emerald-400/[0.06] text-emerald-100"
          : "border-rose-400/25 bg-rose-500/[0.07] text-rose-100",
      )}
      role="status"
    >
      {result.ok ? (
        <CircleCheck className="mt-0.5 h-4 w-4 shrink-0 text-emerald-300" />
      ) : (
        <CircleX className="mt-0.5 h-4 w-4 shrink-0 text-rose-300" />
      )}
      <div className="min-w-0 space-y-0.5">
        <p className="font-medium">
          {result.ok ? "Test request succeeded" : "Test request failed"}
          <span className="ml-2 font-mono text-[11px] font-normal opacity-80">HTTP {result.status}</span>
          {typeof result.latency_ms === "number" ? (
            <span className="ml-2 font-mono text-[11px] font-normal opacity-80">{formatMs(result.latency_ms)}</span>
          ) : null}
        </p>
        {result.ok ? (
          <p className="text-[11.5px] opacity-85">
            Model <span className="font-mono">{result.model ?? "—"}</span>
            {result.upstream_model ? (
              <>
                {" "}→ <span className="font-mono">{result.upstream_model}</span>
              </>
            ) : null}
            {result.usage ? (
              <>
                {" "}· {formatTokens(result.usage.prompt_tokens)} in / {formatTokens(result.usage.completion_tokens)} out
              </>
            ) : null}
            {typeof result.attempts === "number" ? ` · ${result.attempts} attempt${result.attempts === 1 ? "" : "s"}` : ""}
          </p>
        ) : (
          <p className="break-words text-[11.5px] opacity-90">
            {result.error ?? "The provider did not return a valid response."}
            {result.error_code ? <span className="ml-1.5 font-mono text-[10.5px] opacity-75">({result.error_code})</span> : null}
          </p>
        )}
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Account card                                                        */
/* ------------------------------------------------------------------ */

interface AccountCardProps {
  account: Account;
  testResult: TestResult | null;
  testing: boolean;
  busy: boolean;
  nowMs: number;
  onEdit: () => void;
  onTest: () => void;
  onToggle: () => void;
  onActivate: () => void;
  onDeactivate: () => void;
  onDelete: () => void;
}

function AccountCard({
  account,
  testResult,
  testing,
  busy,
  nowMs,
  onEdit,
  onTest,
  onToggle,
  onActivate,
  onDeactivate,
  onDelete,
}: AccountCardProps) {
  const limitText = (value: number | null) => (value === null ? "—" : formatTokens(value));
  const rpmText = (value: number | null) => (value === null ? "—" : `${value.toLocaleString("en-US")}/min`);

  return (
    <Card
      className={cn(
        "overflow-hidden transition-colors",
        account.is_active && "border-cyan-400/30 shadow-[0_0_0_1px_rgba(34,211,238,0.08),0_24px_60px_-30px_rgba(34,211,238,0.35)]",
        !account.enabled && "opacity-80",
      )}
    >
      {account.is_active ? (
        <div aria-hidden="true" className="h-px w-full bg-gradient-to-r from-transparent via-cyan-400/80 to-transparent" />
      ) : null}
      <CardContent className="space-y-4 p-5">
        {/* Header row */}
        <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
          <div className="flex min-w-0 items-start gap-3">
            <div
              className={cn(
                "mt-0.5 flex h-10 w-10 shrink-0 items-center justify-center rounded-xl border",
                account.is_active
                  ? "border-cyan-400/30 bg-cyan-400/10 text-cyan-300"
                  : "border-white/[0.08] bg-white/[0.035] text-slate-400",
              )}
            >
              <Server className="h-5 w-5" />
            </div>
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-2">
                <h3 className="truncate text-[15px] font-semibold tracking-tight text-slate-50">{account.name}</h3>
                {account.is_active ? (
                  <Badge variant="default" className="gap-1">
                    <Zap className="h-3 w-3" />
                    In rotation
                  </Badge>
                ) : null}
                {!account.enabled ? <Badge variant="secondary">Disabled</Badge> : null}
              </div>
              <p className="mt-1 truncate text-[12px] text-muted-foreground">
                <span className="font-medium text-slate-300">{account.provider}</span>
                <span className="mx-1.5 text-slate-600">·</span>
                <span className="font-mono">{account.model}</span>
              </p>
              <p className="mt-0.5 truncate font-mono text-[11px] text-muted-foreground/75" title={account.base_url}>
                {account.base_url}
              </p>
              <p
                className="mt-0.5 truncate font-mono text-[11px] text-muted-foreground/75"
                title={account.proxy_mode === "manual" && account.proxy_configured ? account.proxy_display : undefined}
              >
                {proxySummary(account)}
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2 sm:justify-end">
            <ConnectionBadge status={account.connection_status} />
            <div className="flex items-center gap-1.5 rounded-lg border border-white/[0.07] bg-white/[0.02] px-2 py-1">
              <span className="text-[10.5px] text-muted-foreground">Enabled</span>
              <Switch
                checked={account.enabled}
                onCheckedChange={onToggle}
                disabled={busy}
                aria-label={account.enabled ? `Disable ${account.name}` : `Enable ${account.name}`}
              />
            </div>
          </div>
        </div>

        {/* Last error */}
        {account.last_error ? (
          <div className="flex items-start gap-2 rounded-lg border border-amber-400/20 bg-amber-400/[0.05] px-3 py-2 text-[11.5px] leading-relaxed text-amber-100/90">
            <TriangleAlert className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-300" />
            <span className="min-w-0 break-words">
              <span className="font-medium">Last error</span>
              {account.last_status ? <span className="ml-1.5 font-mono text-[10.5px] opacity-80">HTTP {account.last_status}</span> : null}
              {account.last_error_at ? <span className="ml-1.5 opacity-70">· {formatRelative(account.last_error_at, nowMs)}</span> : null}
              <span className="mt-0.5 block">{truncate(account.last_error, 260)}</span>
            </span>
          </div>
        ) : null}

        {/* Stats grid */}
        <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-4">
          <MiniStat label="Requests" value={account.request_count.toLocaleString("en-US")} sub={`${account.error_count} failed`} />
          <MiniStat
            label="Tokens"
            value={formatTokens(account.total_tokens)}
            sub={`${formatTokens(account.input_tokens)} in · ${formatTokens(account.output_tokens)} out`}
          />
          <MiniStat
            label="Last success"
            value={account.last_success_at ? formatRelative(account.last_success_at, nowMs) : "Never"}
            sub={account.last_latency_ms !== null ? formatMs(account.last_latency_ms) : "No latency yet"}
          />
          <MiniStat
            label="API key"
            value={<span className="font-mono text-[13px] tracking-[0.15em]">{account.api_key_masked}</span>}
            sub="Encrypted at rest"
          />
        </div>

        {/* Limits */}
        <div className="grid gap-2.5 sm:grid-cols-2">
          <div className="panel-inset p-3">
            <p className="section-label mb-2 flex items-center gap-1.5">
              <Database className="h-3 w-3" /> Configured hard stops
            </p>
            <dl className="grid grid-cols-2 gap-x-3 gap-y-1 text-[11.5px]">
              <LimitRow label="RPM" value={rpmText(account.quota_rpm)} />
              <LimitRow label="TPM" value={rpmText(account.quota_tpm)} />
              <LimitRow label="Daily" value={limitText(account.daily_token_limit)} />
              <LimitRow label="Monthly" value={limitText(account.monthly_token_limit)} />
            </dl>
          </div>
          <div className="panel-inset p-3">
            <p className="section-label mb-2">Provider-published (display only)</p>
            <dl className="grid grid-cols-2 gap-x-3 gap-y-1 text-[11.5px]">
              <LimitRow label="RPM" value={rpmText(account.provider_rpm_limit)} />
              <LimitRow label="TPM" value={rpmText(account.provider_tpm_limit)} />
            </dl>
            <p className="mt-1.5 truncate text-[10.5px] text-muted-foreground/70" title={account.provider_limit_source || undefined}>
              {account.provider_limit_source || "No source recorded — limits not estimated"}
            </p>
          </div>
        </div>

        {testResult ? <TestResultBanner result={testResult} /> : null}

        {/* Actions */}
        <div className="flex flex-wrap items-center gap-2 border-t border-white/[0.06] pt-4">
          {account.is_active ? (
            <Button variant="outline" size="sm" onClick={onDeactivate} disabled={busy}>
              <PowerOff className="h-3.5 w-3.5" />
              Deactivate
            </Button>
          ) : (
            <Button
              variant={account.enabled ? "default" : "outline"}
              size="sm"
              onClick={onActivate}
              disabled={busy || !account.enabled}
              title={!account.enabled ? "Enable the account before activating it." : "Add this account to the active rotation"}
            >
              <Power className="h-3.5 w-3.5" />
              Activate
            </Button>
          )}
          <Button variant="outline" size="sm" onClick={onTest} disabled={busy || testing}>
            {testing ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <FlaskConical className="h-3.5 w-3.5" />}
            {testing ? "Testing…" : "Test"}
          </Button>
          <Button variant="outline" size="sm" onClick={onEdit} disabled={busy || testing}>
            <Pencil className="h-3.5 w-3.5" />
            Edit
          </Button>
          <Button
            variant="ghost"
            size="sm"
            onClick={onDelete}
            disabled={busy || testing}
            className="ml-auto text-rose-300 hover:bg-rose-500/10 hover:text-rose-200"
          >
            <Trash2 className="h-3.5 w-3.5" />
            Delete
          </Button>
        </div>
      </CardContent>
    </Card>
  );
}

function MiniStat({
  label,
  value,
  sub,
}: {
  label: string;
  value: React.ReactNode;
  sub?: string;
}) {
  return (
    <div className="rounded-lg border border-white/[0.06] bg-white/[0.02] px-3 py-2.5">
      <p className="text-[10px] font-semibold uppercase tracking-[0.12em] text-muted-foreground/70">{label}</p>
      <p className="mono-nums mt-1 truncate text-[15px] font-semibold text-slate-100">{value}</p>
      {sub ? <p className="mt-0.5 truncate text-[10.5px] text-muted-foreground/75">{sub}</p> : null}
    </div>
  );
}

function LimitRow({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex items-center justify-between gap-2">
      <dt className="text-muted-foreground">{label}</dt>
      <dd className="mono-nums text-slate-200">{value}</dd>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Page                                                                */
/* ------------------------------------------------------------------ */

type ConfirmState =
  | { kind: "delete"; account: Account }
  | null;

export function AccountsPage() {
  const [accounts, setAccounts] = React.useState<Account[]>([]);
  const [loading, setLoading] = React.useState(true);
  const [error, setError] = React.useState<string | null>(null);
  const [dialogOpen, setDialogOpen] = React.useState(false);
  const [dialogPreset, setDialogPreset] = React.useState<"ollama" | null>(null);
  const [editing, setEditing] = React.useState<Account | null>(null);
  const [busyId, setBusyId] = React.useState<number | null>(null);
  const [testingIds, setTestingIds] = React.useState<Set<number>>(() => new Set());
  const [testResults, setTestResults] = React.useState<Record<number, TestResult>>({});
  const [confirm, setConfirm] = React.useState<ConfirmState>(null);
  const [nowMs, setNowMs] = React.useState(() => Date.now());

  const load = React.useCallback(async (signal?: AbortSignal) => {
    try {
      const next = await accountsApi.list(signal);
      setAccounts(next);
      setError(null);
    } catch (err) {
      if (signal?.aborted) return;
      setError(getErrorMessage(err, "Could not load accounts."));
    } finally {
      if (!signal?.aborted) setLoading(false);
    }
  }, []);

  React.useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    return () => controller.abort();
  }, [load]);

  React.useEffect(() => {
    const id = window.setInterval(() => setNowMs(Date.now()), 5000);
    return () => window.clearInterval(id);
  }, []);

  const activeAccounts = accounts.filter((a) => a.is_active && a.enabled);

  const openCreate = () => {
    setDialogPreset(null);
    setEditing(null);
    setDialogOpen(true);
  };
  const openOllamaCreate = () => {
    setDialogPreset("ollama");
    setEditing(null);
    setDialogOpen(true);
  };
  const openEdit = (account: Account) => {
    setDialogPreset(null);
    setEditing(account);
    setDialogOpen(true);
  };

  const handleToggle = async (account: Account) => {
    setBusyId(account.id);
    try {
      const updated = await accountsApi.toggle(account.id);
      setAccounts((prev) => prev.map((a) => (a.id === updated.id ? updated : a)));
      toast.success(updated.enabled ? `${updated.name} enabled` : `${updated.name} disabled`, {
        description: updated.enabled
          ? "Activate it to join the active rotation."
          : "The account left the active rotation and cannot serve traffic.",
      });
      void load();
    } catch (err) {
      toast.error("Could not update the account", { description: getErrorMessage(err) });
    } finally {
      setBusyId(null);
    }
  };

  const doActivate = async (account: Account) => {
    setBusyId(account.id);
    try {
      await accountsApi.activate(account.id);
      toast.success(`${account.name} added to the active rotation`, {
        description: "New requests are shared with the other active accounts in round-robin order.",
      });
      void load();
    } catch (err) {
      toast.error("Could not activate the account", { description: getErrorMessage(err) });
    } finally {
      setBusyId(null);
      setConfirm(null);
    }
  };

  const handleDeactivate = async (account: Account) => {
    setBusyId(account.id);
    try {
      await accountsApi.deactivate(account.id);
      const remaining = accounts.filter((a) => a.id !== account.id && a.is_active && a.enabled).length;
      toast.success(`${account.name} removed from the rotation`, {
        description:
          remaining > 0
            ? `${remaining} active account${remaining === 1 ? "" : "s"} still serve${remaining === 1 ? "s" : ""} requests.`
            : "The gateway returns 503 until another account is active.",
      });
      void load();
    } catch (err) {
      toast.error("Could not deactivate the account", { description: getErrorMessage(err) });
    } finally {
      setBusyId(null);
    }
  };

  const handleDelete = async (account: Account) => {
    setBusyId(account.id);
    try {
      await accountsApi.remove(account.id);
      toast.success(`${account.name} deleted`, { description: "Request history is kept." });
      setAccounts((prev) => prev.filter((a) => a.id !== account.id));
      setConfirm(null);
      void load();
    } catch (err) {
      toast.error("Could not delete the account", { description: getErrorMessage(err) });
    } finally {
      setBusyId(null);
    }
  };

  const handleTest = async (account: Account) => {
    if (testingIds.has(account.id)) return;
    setTestingIds((prev) => new Set(prev).add(account.id));
    try {
      const result = await accountsApi.test(account.id);
      setTestResults((prev) => ({ ...prev, [account.id]: result }));
      if (result.ok) {
        toast.success("Test request succeeded", {
          description: `${account.name} replied via ${result.upstream_model ?? account.model} in ${formatMs(result.latency_ms)}.`,
        });
      } else {
        toast.error("Test request failed", {
          description: result.error ?? `Upstream returned HTTP ${result.status}.`,
        });
      }
      void load();
    } catch (err) {
      toast.error("Test request failed", { description: getErrorMessage(err) });
    } finally {
      setTestingIds((prev) => {
        const next = new Set(prev);
        next.delete(account.id);
        return next;
      });
    }
  };

  const requestActivate = (account: Account) => {
    void doActivate(account);
  };

  return (
    <div className="space-y-6">
      <PageHeader
        icon={Server}
        eyebrow="Gateway"
        title="Accounts"
        description="Manage upstream provider accounts, quotas and the active account rotation. Provider API keys are write-only."
        actions={
          <>
            <Button variant="outline" size="sm" onClick={() => void load()} disabled={loading}>
              <RefreshCw className={cn("h-3.5 w-3.5", loading && "animate-spin")} />
              Refresh
            </Button>
            <Button variant="outline" size="sm" onClick={openOllamaCreate}>
              <HardDrive className="h-3.5 w-3.5" />
              Add local model
            </Button>
            <Button size="sm" onClick={openCreate}>
              <Plus className="h-3.5 w-3.5" />
              Add account
            </Button>
          </>
        }
      >
        {accounts.length > 0 ? (
          <div className="flex flex-wrap items-center gap-2 text-[11.5px] text-muted-foreground">
            <StatusBadge
              status={activeAccounts.length > 0 ? "active" : "inactive"}
              label={
                activeAccounts.length > 0
                  ? `${activeAccounts.length} active account${activeAccounts.length === 1 ? "" : "s"} in rotation`
                  : "No active accounts"
              }
              tone={activeAccounts.length > 0 ? "success" : "warning"}
            />
            <span>
              {accounts.length} account{accounts.length === 1 ? "" : "s"} · {accounts.filter((a) => a.enabled).length} enabled
            </span>
            {activeAccounts.length === 0 ? (
              <span className="text-amber-300/90">
                Gateway requests return 503 until you activate an enabled account.
              </span>
            ) : null}
          </div>
        ) : null}
      </PageHeader>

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

      {loading && accounts.length === 0 ? (
        <div className="space-y-4">
          {Array.from({ length: 2 }).map((_, i) => (
            <Skeleton key={i} className="h-[320px] rounded-xl" />
          ))}
        </div>
      ) : accounts.length === 0 ? (
        <EmptyState
          icon={Server}
          title="No model endpoints yet"
          description="Local Ollama models are added automatically when Ollama is running. You can also add any OpenAI-compatible endpoint. Keys are encrypted before they touch disk, and every new enabled endpoint joins the active rotation automatically."
          action={
            <Button onClick={openCreate}>
              <Plus className="h-4 w-4" />
              Add your first account
            </Button>
          }
        />
      ) : (
        <div className="space-y-4">
          {accounts.map((account) => (
            <AccountCard
              key={account.id}
              account={account}
              testResult={testResults[account.id] ?? null}
              testing={testingIds.has(account.id)}
              busy={busyId === account.id}
              nowMs={nowMs}
              onEdit={() => openEdit(account)}
              onTest={() => void handleTest(account)}
              onToggle={() => void handleToggle(account)}
              onActivate={() => requestActivate(account)}
              onDeactivate={() => void handleDeactivate(account)}
              onDelete={() => setConfirm({ kind: "delete", account })}
            />
          ))}
        </div>
      )}

      <div className="panel-inset flex items-start gap-2.5 p-3.5 text-[11.5px] leading-relaxed text-muted-foreground">
        <ShieldCheck className="mt-0.5 h-4 w-4 shrink-0 text-emerald-400/80" />
        <p>
          Requests are spread round-robin across all active enabled accounts. If an account is over a daily or monthly
          hard stop, the gateway picks the next active account before the request. One request retries only on its
          selected account and never fails over mid-request. Test requests use the selected account once and count as
          usage.
        </p>
      </div>

      <AccountDialog
        open={dialogOpen}
        onOpenChange={setDialogOpen}
        editing={editing}
        preset={dialogPreset}
        onSaved={() => void load()}
      />

      {/* Delete confirm */}
      <AlertDialog open={confirm?.kind === "delete"} onOpenChange={(open) => (!open ? setConfirm(null) : undefined)}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Delete this account?</AlertDialogTitle>
            <AlertDialogDescription>
              {confirm?.kind === "delete" ? (
                <>
                  <span className="font-medium text-slate-200">{confirm.account.name}</span> and its encrypted API
                  key will be removed permanently. Request history stays, but the account link is cleared.
                  {confirm.account.is_active
                    ? activeAccounts.some((a) => a.id !== confirm.account.id)
                      ? " It is removed from the active rotation; other active accounts keep serving requests."
                      : " It is the only active account — gateway requests will fail until another account is activated."
                    : ""}
                </>
              ) : null}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Keep account</AlertDialogCancel>
            <AlertDialogAction
              variant="destructive"
              onClick={() => {
                if (confirm?.kind === "delete") void handleDelete(confirm.account);
              }}
            >
              <Trash2 className="h-4 w-4" />
              Delete account
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}

export default AccountsPage;
