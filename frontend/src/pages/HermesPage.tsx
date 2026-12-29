import * as React from "react";
import { Link } from "react-router-dom";
import {
  Bot,
  CheckCircle2,
  CircleAlert,
  Eye,
  EyeOff,
  FileCode2,
  FlaskConical,
  KeyRound,
  Link2,
  Loader2,
  RefreshCw,
  Server,
  ShieldCheck,
  Sparkles,
  Terminal,
  XCircle,
} from "lucide-react";
import { toast } from "sonner";
import { PageHeader } from "@/components/shared/PageHeader";
import { EmptyState } from "@/components/shared/EmptyState";
import { CopyButton } from "@/components/shared/CopyButton";
import { ConnectionBadge } from "@/components/shared/StatusBadge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { hermesApi, ollamaApi } from "@/lib/api";
import type { HermesInfo, TestResult } from "@/lib/types";
import { cn, formatMs, formatTokens, getErrorMessage } from "@/lib/utils";

const REVEAL_TIMEOUT_MS = 90_000;

const OLLAMA_BASE_URL = "http://127.0.0.1:11434";

export function HermesPage() {
  const [info, setInfo] = React.useState<HermesInfo | null>(null);
  const [loading, setLoading] = React.useState(true);
  const [error, setError] = React.useState<string | null>(null);
  const [gatewayKey, setGatewayKey] = React.useState<string | null>(null);
  const [revealing, setRevealing] = React.useState(false);
  const [testing, setTesting] = React.useState(false);
  const [testResult, setTestResult] = React.useState<TestResult | null>(null);
  const [ollama, setOllama] = React.useState<{ available: boolean; base_url: string; models: string[] } | null>(null);
  const [ollamaLoading, setOllamaLoading] = React.useState(false);
  const hideTimerRef = React.useRef<number | null>(null);

  const loadOllama = React.useCallback(async (signal?: AbortSignal) => {
    if (signal?.aborted) return;
    setOllamaLoading(true);
    try {
      const res = await ollamaApi.models(signal);
      if (signal?.aborted) return;
      setOllama({
        available: Boolean(res.available),
        base_url: res.openai_base_url || `${OLLAMA_BASE_URL}/v1`,
        models: (res.models ?? []).map((m) => m.name),
      });
    } catch {
      if (!signal?.aborted) setOllama({ available: false, base_url: `${OLLAMA_BASE_URL}/v1`, models: [] });
    } finally {
      if (!signal?.aborted) setOllamaLoading(false);
    }
  }, []);

  const load = React.useCallback(async (signal?: AbortSignal) => {
    try {
      const next = await hermesApi.get(signal);
      if (signal?.aborted) return;
      setInfo(next);
      setError(null);
    } catch (err) {
      if (signal?.aborted) return;
      setError(getErrorMessage(err, "Could not load Hermes integration details."));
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
    const controller = new AbortController();
    void loadOllama(controller.signal);
    return () => controller.abort();
  }, [loadOllama]);

  // Clear the revealed key from memory when the page unmounts.
  const hideKey = React.useCallback(() => {
    setGatewayKey(null);
    if (hideTimerRef.current !== null) {
      window.clearTimeout(hideTimerRef.current);
      hideTimerRef.current = null;
    }
  }, []);

  React.useEffect(() => hideKey, [hideKey]);

  const scheduleHide = () => {
    if (hideTimerRef.current !== null) window.clearTimeout(hideTimerRef.current);
    hideTimerRef.current = window.setTimeout(() => {
      setGatewayKey(null);
      hideTimerRef.current = null;
    }, REVEAL_TIMEOUT_MS);
  };

  const handleReveal = async () => {
    if (revealing) return;
    if (gatewayKey) {
      hideKey();
      return;
    }
    setRevealing(true);
    try {
      const res = await hermesApi.revealKey();
      setGatewayKey(res.gateway_key);
      scheduleHide();
    } catch (err) {
      toast.error("Could not reveal the gateway key", { description: getErrorMessage(err) });
    } finally {
      setRevealing(false);
    }
  };

  const handleTest = async () => {
    if (testing) return;
    setTesting(true);
    try {
      const result = await hermesApi.test();
      setTestResult(result);
      if (result.ok) {
        toast.success("Hermes connection test passed", {
          description: `The local gateway answered in ${formatMs(result.latency_ms)} via ${result.upstream_model ?? "the active account"}.`,
        });
      } else {
        toast.error("Hermes connection test failed", {
          description: result.error ?? `HTTP ${result.status}`,
        });
      }
      void load();
    } catch (err) {
      toast.error("Hermes connection test failed", { description: getErrorMessage(err) });
    } finally {
      setTesting(false);
    }
  };

  const baseUrl = info?.base_url ?? "http://127.0.0.1:4000/v1";
  const model = info?.model ?? "";
  const active = info?.active_account ?? null;
  const activeCount = info?.active_account_count ?? (active ? 1 : 0);

  const curlSnippet = `curl ${baseUrl}/chat/completions \\\n  -H "Authorization: Bearer $TOKENROUTER_GATEWAY_KEY" \\\n  -H "Content-Type: application/json" \\\n  -d '{\n    "model": "${model || "<active-model>"}",\n    "messages": [{"role": "user", "content": "Reply with OK."}]\n  }'`;

  const hermesEnvSnippet = `# ~/.hermes/.env  (add these lines yourself; this app never edits Hermes files)\nOPENAI_BASE_URL=${baseUrl}\nOPENAI_API_KEY=<paste the gateway key from this page>\nHERMES_MODEL=${model || "<active-model>"}`;

  const hermesYamlSnippet = `# Point Hermes at the local gateway. Back up ~/.hermes/config.yaml first.\nmodel:\n  default: ${model || "<active-model>"}\n  provider: custom\n  base_url: ${baseUrl}\napi_mode: chat_completions`;

  return (
    <div className="space-y-6">
      <PageHeader
        icon={Bot}
        eyebrow="Integrations"
        title="Hermes"
        description="Point Hermes Agent at this local OpenAI-compatible gateway, with an explicit gateway key reveal and a real test request."
        actions={
          <>
            <Button variant="outline" size="sm" onClick={() => void load()} disabled={loading}>
              <RefreshCw className={cn("h-3.5 w-3.5", loading && "animate-spin")} />
              Refresh
            </Button>
            <Button size="sm" onClick={() => void handleTest()} disabled={testing || loading}>
              {testing ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <FlaskConical className="h-3.5 w-3.5" />}
              {testing ? "Testing…" : "Test connection"}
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

      {loading && !info ? (
        <div className="grid gap-4 lg:grid-cols-2">
          <Skeleton className="h-[260px] rounded-xl" />
          <Skeleton className="h-[260px] rounded-xl" />
          <Skeleton className="h-[220px] rounded-xl lg:col-span-2" />
        </div>
      ) : (
        <>
          {/* Connection facts */}
          <div className="grid gap-4 lg:grid-cols-2">
            <Card className="overflow-hidden">
              <div aria-hidden="true" className="h-px w-full bg-gradient-to-r from-transparent via-cyan-400/70 to-violet-400/40" />
              <CardHeader className="pb-2">
                <CardTitle className="flex items-center gap-2 text-[13px]">
                  <Link2 className="h-4 w-4 text-cyan-300" />
                  Connection settings
                </CardTitle>
              </CardHeader>
              <CardContent className="space-y-4">
                <div>
                  <p className="section-label mb-1.5">Base URL</p>
                  <div className="flex items-center gap-2">
                    <code className="panel-inset block min-w-0 flex-1 truncate px-3 py-2.5 font-mono text-[13px] text-cyan-100">
                      {baseUrl}
                    </code>
                    <CopyButton value={baseUrl} iconOnly label="Copy base URL" toast="Base URL copied" variant="outline" className="h-10 w-10" />
                  </div>
                  <p className="mt-1.5 text-[11px] text-muted-foreground/80">
                    OpenAI-compatible endpoint on loopback only. Clients call{" "}
                    <code className="font-mono">/chat/completions</code> and <code className="font-mono">/models</code>{" "}
                    under this URL.
                  </p>
                </div>

                <div>
                  <p className="section-label mb-1.5">Model</p>
                  <div className="flex items-center gap-2">
                    <code className="panel-inset block min-w-0 flex-1 truncate px-3 py-2.5 font-mono text-[13px] text-slate-100">
                      {model || "No active model"}
                    </code>
                    <CopyButton value={model} iconOnly label="Copy model ID" toast="Model ID copied" variant="outline" disabled={!model} className="h-10 w-10" />
                  </div>
                  <p className="mt-1.5 text-[11px] text-muted-foreground/80">
                    {model ? "This is the active model ID from your local endpoint." : "Add a local Ollama model or an active account to show a model ID here."}
                  </p>
                </div>

                <div>
                  <div className="mb-1.5 flex items-center justify-between gap-2">
                    <p className="section-label">Gateway key</p>
                    <span className="inline-flex items-center gap-1 text-[10.5px] text-muted-foreground/70">
                      <ShieldCheck className="h-3 w-3 text-emerald-400/80" />
                      Local credential, never sent to providers
                    </span>
                  </div>
                  <div className="flex items-center gap-2">
                    <code
                      className={cn(
                        "panel-inset block min-w-0 flex-1 truncate px-3 py-2.5 font-mono text-[12.5px]",
                        gatewayKey ? "select-all text-amber-100" : "tracking-[0.12em] text-slate-300",
                      )}
                    >
                      {gatewayKey ?? info?.gateway_key_masked ?? "trcc_••••••••••••••••••••••••"}
                    </code>
                    <Button
                      variant="outline"
                      size="sm"
                      onClick={() => void handleReveal()}
                      disabled={revealing}
                      className="h-10"
                      aria-label={gatewayKey ? "Hide gateway key" : "Reveal gateway key"}
                    >
                      {revealing ? (
                        <Loader2 className="h-3.5 w-3.5 animate-spin" />
                      ) : gatewayKey ? (
                        <EyeOff className="h-3.5 w-3.5" />
                      ) : (
                        <Eye className="h-3.5 w-3.5" />
                      )}
                      {gatewayKey ? "Hide" : "Reveal"}
                    </Button>
                    <CopyButton
                      value={gatewayKey ?? ""}
                      iconOnly
                      label="Copy gateway key"
                      toast="Gateway key copied"
                      variant="outline"
                      disabled={!gatewayKey}
                      className="h-10 w-10"
                    />
                  </div>
                  <p className="mt-1.5 text-[11px] leading-relaxed text-muted-foreground/80">
                    {gatewayKey
                      ? "Revealed in memory only. It hides again after 90 seconds or when you leave this page."
                      : "Hidden by default. Select Reveal to load the key from the local key file for copying."}{" "}
                    Stored at <code className="font-mono">{info?.key_file ?? "~/.local/share/tokenrouter-command-center/gateway.key"}</code>.
                  </p>
                </div>
              </CardContent>
            </Card>

            {/* Active route + test */}
            <div className="space-y-4">
              <Card>
                <CardHeader className="pb-2">
                  <CardTitle className="flex items-center gap-2 text-[13px]">
                    <Server className="h-4 w-4 text-cyan-300" />
                    Active accounts
                  </CardTitle>
                </CardHeader>
                <CardContent>
                  {active ? (
                    <div className="space-y-3">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="min-w-0">
                          <p className="truncate text-[14px] font-semibold text-slate-50">{active.name}</p>
                          <p className="mt-0.5 truncate text-[11.5px] text-muted-foreground">
                            {active.provider} · <span className="font-mono">{active.model}</span>
                          </p>
                        </div>
                        <ConnectionBadge status={active.connection_status} />
                      </div>
                      <p className="truncate font-mono text-[11px] text-muted-foreground/80" title={active.base_url}>
                        {active.base_url}
                      </p>
                      <div className="flex flex-wrap items-center gap-2 text-[11px]">
                        <span className="rounded-md border border-emerald-400/25 bg-emerald-400/10 px-2 py-0.5 text-emerald-200">
                          Route is live
                        </span>
                        <span className="text-muted-foreground">
                          Test requests and Hermes calls are shared round-robin across{" "}
                          {activeCount > 1 ? `${activeCount} active accounts` : "the active accounts"}. One request
                          never switches accounts on 429 or 503.
                        </span>
                      </div>
                    </div>
                  ) : (
                    <EmptyState
                      compact
                      icon={Server}
                      title="No active account"
                      description="Hermes requests will fail with 503 no_active_account until you add an account and activate it. New enabled accounts join the active rotation automatically."
                      action={
                        <Button asChild size="sm">
                          <Link to="/accounts">Go to Accounts</Link>
                        </Button>
                      }
                    />
                  )}
                </CardContent>
              </Card>

              <Card>
                <CardHeader className="pb-2">
                  <CardTitle className="flex items-center gap-2 text-[13px]">
                    <Sparkles className="h-4 w-4 text-violet-300" />
                    Connection test
                  </CardTitle>
                </CardHeader>
                <CardContent className="space-y-3">
                  <p className="text-[11.5px] leading-relaxed text-muted-foreground">
                    Sends a short real chat completion through the local gateway using the{" "}
                    <code className="font-mono text-slate-300">{model || "active model"}</code> model. The request counts as usage and
                    appears in history as <span className="font-mono">hermes_test</span>.
                  </p>
                  <Button onClick={() => void handleTest()} disabled={testing || loading} className="w-full sm:w-auto">
                    {testing ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <FlaskConical className="h-3.5 w-3.5" />}
                    {testing ? "Sending test request…" : "Run Hermes test"}
                  </Button>

                  {testResult ? (
                    <div
                      role="status"
                      className={cn(
                        "flex items-start gap-2.5 rounded-lg border px-3.5 py-3 text-[12px] leading-relaxed",
                        testResult.ok
                          ? "border-emerald-400/25 bg-emerald-400/[0.06] text-emerald-100"
                          : "border-rose-400/25 bg-rose-500/[0.07] text-rose-100",
                      )}
                    >
                      {testResult.ok ? (
                        <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-emerald-300" />
                      ) : (
                        <XCircle className="mt-0.5 h-4 w-4 shrink-0 text-rose-300" />
                      )}
                      <div className="min-w-0 space-y-1">
                        <p className="font-medium">
                          {testResult.ok ? "Connection works" : "Connection failed"}
                          <span className="ml-2 font-mono text-[11px] font-normal opacity-80">
                            HTTP {testResult.status}
                          </span>
                          {typeof testResult.latency_ms === "number" ? (
                            <span className="ml-2 font-mono text-[11px] font-normal opacity-80">
                              {formatMs(testResult.latency_ms)}
                            </span>
                          ) : null}
                        </p>
                        {testResult.ok ? (
                          <>
                            <p className="text-[11.5px] opacity-85">
                              Model <span className="font-mono">{testResult.model ?? model}</span>
                              {testResult.upstream_model ? (
                                <>
                                  {" "}→ <span className="font-mono">{testResult.upstream_model}</span>
                                </>
                              ) : null}
                              {testResult.usage ? (
                                <>
                                  {" "}· {formatTokens(testResult.usage.prompt_tokens)} in /{" "}
                                  {formatTokens(testResult.usage.completion_tokens)} out
                                </>
                              ) : null}
                            </p>
                            {testResult.content ? (
                              <p className="break-words rounded-md border border-white/[0.07] bg-black/20 px-2.5 py-1.5 font-mono text-[11px] opacity-90">
                                {testResult.content.slice(0, 200)}
                              </p>
                            ) : null}
                          </>
                        ) : (
                          <p className="break-words text-[11.5px] opacity-90">
                            {testResult.error ?? "The request did not succeed."}
                            {testResult.error_code ? (
                              <span className="ml-1.5 font-mono text-[10.5px] opacity-75">
                                ({testResult.error_code})
                              </span>
                            ) : null}
                          </p>
                        )}
                      </div>
                    </div>
                  ) : null}
                </CardContent>
              </Card>
            </div>
          </div>

          {/* Ollama local endpoint (separate) */}
          <Card>
            <CardHeader className="pb-2">
              <CardTitle className="flex items-center gap-2 text-[13px]">
                <Sparkles className="h-4 w-4 text-violet-300" />
                Ollama local endpoint (separate)
              </CardTitle>
            </CardHeader>
            <CardContent className="space-y-3 text-[11.5px] leading-relaxed text-muted-foreground">
              {ollamaLoading ? (
                <Skeleton className="h-10 rounded-xl" />
              ) : ollama ? (
                <>
                  <div>
                    <p className="section-label mb-1">Base URL</p>
                    <code className="panel-inset block px-3 py-2.5 font-mono text-[12.5px] text-cyan-100">
                      {ollama.base_url}
                    </code>
                  </div>
                  <div>
                    <p className="section-label mb-1">Local models</p>
                    {ollama.models.length > 0 ? (
                      <ul className="space-y-1">
                        {ollama.models.map((name) => (
                          <li key={name} className="truncate font-mono text-[11.5px] text-slate-200">
                            {name}
                          </li>
                        ))}
                      </ul>
                    ) : (
                      <p>Ollama is reachable, but it has no installed models.</p>
                    )}
                  </div>
                  <p className="text-[10.5px] text-muted-foreground">
                    This is a separate endpoint from the local gateway base URL. No gateway key is needed for it. Use these model names directly.
                  </p>
                </>
              ) : null}
            </CardContent>
          </Card>

          {/* Snippets */}
          <div className="grid gap-4 xl:grid-cols-2">
            <Card>
              <CardHeader className="flex-row items-center justify-between gap-2 pb-2">
                <CardTitle className="flex items-center gap-2 text-[13px]">
                  <Terminal className="h-4 w-4 text-cyan-300" />
                  Test with curl
                </CardTitle>
                <CopyButton value={curlSnippet} label="Copy" toast="curl command copied" variant="ghost" size="sm" />
              </CardHeader>
              <CardContent>
                <pre className="panel-inset overflow-x-auto p-3.5 font-mono text-[11.5px] leading-relaxed text-slate-200">
                  <code>{curlSnippet}</code>
                </pre>
                <p className="mt-2 text-[11px] leading-relaxed text-muted-foreground/80">
                  Set <code className="font-mono">TOKENROUTER_GATEWAY_KEY</code> in your shell to the revealed gateway
                  key. The same key authenticates every <code className="font-mono">/v1/*</code> request.
                </p>
              </CardContent>
            </Card>

            <Card>
              <CardHeader className="flex-row items-center justify-between gap-2 pb-2">
                <CardTitle className="flex items-center gap-2 text-[13px]">
                  <FileCode2 className="h-4 w-4 text-violet-300" />
                  Hermes configuration guidance
                </CardTitle>
                <CopyButton
                  value={`${hermesEnvSnippet}\n\n${hermesYamlSnippet}`}
                  label="Copy"
                  toast="Hermes snippet copied"
                  variant="ghost"
                  size="sm"
                />
              </CardHeader>
              <CardContent className="space-y-3">
                <pre className="panel-inset overflow-x-auto p-3.5 font-mono text-[11.5px] leading-relaxed text-slate-200">
                  <code>{hermesEnvSnippet}</code>
                </pre>
                <pre className="panel-inset overflow-x-auto p-3.5 font-mono text-[11.5px] leading-relaxed text-slate-200">
                  <code>{hermesYamlSnippet}</code>
                </pre>
                <div className="flex items-start gap-2 rounded-lg border border-amber-400/20 bg-amber-400/[0.05] px-3 py-2 text-[11px] leading-relaxed text-amber-100/90">
                  <ShieldCheck className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-300" />
                  <p>
                    This app does not change Hermes files. Back up{" "}
                    <code className="font-mono">~/.hermes/config.yaml</code> and{" "}
                    <code className="font-mono">~/.hermes/.env</code> before you edit them, and keep the gateway key out
                    of shell history and screenshots.
                  </p>
                </div>
              </CardContent>
            </Card>
          </div>

          {/* Notes from the backend */}
          {info?.notes && info.notes.length > 0 ? (
            <div className="panel-inset p-4">
              <p className="section-label mb-2 flex items-center gap-1.5">
                <KeyRound className="h-3 w-3" /> Notes
              </p>
              <ul className="space-y-1.5 text-[11.5px] leading-relaxed text-muted-foreground">
                {info.notes.map((note, index) => (
                  <li key={index} className="flex items-start gap-2">
                    <span aria-hidden="true" className="mt-1.5 h-1 w-1 shrink-0 rounded-full bg-cyan-400/70" />
                    <span>{note}</span>
                  </li>
                ))}
              </ul>
            </div>
          ) : null}
        </>
      )}
    </div>
  );
}

export default HermesPage;
