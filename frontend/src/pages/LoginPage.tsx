import * as React from "react";
import { Navigate, useLocation } from "react-router-dom";
import {
  ArrowRight,
  CircleAlert,
  Eye,
  EyeOff,
  Info,
  KeyRound,
  Loader2,
  Lock,
  ShieldCheck,
  Terminal,
  Waypoints,
} from "lucide-react";
import { toast } from "sonner";
import { Card } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { CopyButton } from "@/components/shared/CopyButton";
import { Logo } from "@/components/shared/Logo";
import { useAuth } from "@/context/AuthContext";
import { GATEWAY_KEY_FILE } from "@/lib/constants";

function resolveRedirectTarget(state: unknown): string {
  const raw =
    state && typeof state === "object" && "from" in state
      ? (state as { from?: unknown }).from
      : undefined;
  let candidate = "";
  if (typeof raw === "string") {
    candidate = raw;
  } else if (raw && typeof raw === "object" && "pathname" in raw) {
    candidate = String((raw as { pathname?: unknown }).pathname ?? "");
  }
  if (
    candidate.startsWith("/") &&
    !candidate.startsWith("//") &&
    !candidate.startsWith("/login") &&
    !candidate.startsWith("/auth")
  ) {
    return candidate;
  }
  return "/";
}

const FEATURES = [
  {
    icon: Waypoints,
    title: "Round-robin across active accounts",
    description:
      "Requests spread across every active enabled account. No mid-request failover, no quota pooling.",
  },
  {
    icon: ShieldCheck,
    title: "Provider keys stay write-only",
    description:
      "Upstream keys are encrypted at rest and never shown again after you save them.",
  },
  {
    icon: Lock,
    title: "Loopback only",
    description:
      "The gateway binds to 127.0.0.1. Nothing is exposed to your network or the internet.",
  },
] as const;

/**
 * Direct-visit sign-in screen. Launcher visits exchange a one-time ticket
 * automatically (`/auth?ticket=…`); everyone else unlocks the console with the
 * local gateway key, which is verified server-side and never persisted here.
 */
export function LoginPage() {
  const location = useLocation();
  const { login, error: authError, clearError, isAuthenticated } = useAuth();
  const [key, setKey] = React.useState("");
  const [showKey, setShowKey] = React.useState(false);
  const [submitting, setSubmitting] = React.useState(false);
  const [localError, setLocalError] = React.useState<string | null>(null);
  const inputRef = React.useRef<HTMLInputElement>(null);

  const from = resolveRedirectTarget(location.state);
  const displayError = localError ?? authError;
  const readCommand = `cat ${GATEWAY_KEY_FILE}`;

  const handleChange = (event: React.ChangeEvent<HTMLInputElement>) => {
    setKey(event.target.value);
    if (localError) setLocalError(null);
    if (authError) clearError();
  };

  const handleSubmit = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (submitting) return;
    const trimmed = key.trim();
    if (!trimmed) {
      setLocalError("Enter your gateway key to unlock the console.");
      inputRef.current?.focus();
      return;
    }
    setSubmitting(true);
    setLocalError(null);
    clearError();
    try {
      await login(trimmed);
      // Drop the secret from component memory as soon as the session exists.
      setKey("");
      setShowKey(false);
      toast.success("Console unlocked");
    } catch {
      // AuthContext holds the normalized message (e.g. "Invalid gateway key").
      setShowKey(false);
      inputRef.current?.focus();
    } finally {
      setSubmitting(false);
    }
  };

  if (isAuthenticated) {
    return <Navigate to={from} replace />;
  }

  return (
    <div className="relative min-h-dvh overflow-hidden">
      {/* Ambient background */}
      <div aria-hidden="true" className="pointer-events-none absolute inset-0">
        <div className="absolute -left-40 -top-48 h-[600px] w-[600px] rounded-full bg-cyan-500/[0.1] blur-[130px]" />
        <div className="absolute -right-44 top-1/4 h-[560px] w-[560px] rounded-full bg-violet-500/[0.1] blur-[140px]" />
        <div className="absolute bottom-[-200px] left-1/3 h-[420px] w-[420px] rounded-full bg-sky-500/[0.06] blur-[120px]" />
        <div className="absolute inset-0 bg-grid opacity-50 [mask-image:radial-gradient(ellipse_75%_60%_at_50%_0%,black,transparent)]" />
      </div>

      <div className="relative mx-auto flex min-h-dvh w-full max-w-[1360px] flex-col lg:flex-row">
        {/* Left showcase (desktop) */}
        <section className="relative hidden w-[48%] max-w-[620px] shrink-0 flex-col justify-between px-10 py-10 lg:flex xl:px-14 xl:py-12">
          <Logo size="lg" />

          <div className="my-10 max-w-[480px]">
            <div className="mb-5 inline-flex items-center gap-2 rounded-full border border-cyan-400/20 bg-cyan-400/[0.07] px-3 py-1 text-[11px] font-medium text-cyan-200">
              <span className="relative flex h-1.5 w-1.5">
                <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-cyan-400 opacity-60" />
                <span className="relative inline-flex h-1.5 w-1.5 rounded-full bg-cyan-400" />
              </span>
              Local control plane
            </div>
            <h1 className="text-[36px] font-semibold leading-[1.08] tracking-[-0.035em] text-slate-50 xl:text-[42px]">
              One private console for{" "}
              <span className="text-gradient">every token you route.</span>
            </h1>
            <p className="mt-4 text-[14.5px] leading-relaxed text-muted-foreground">
              TokenRouter Command Center is your local AI routing gateway: connect upstream
              providers, control exactly which account serves traffic, and watch requests,
              tokens, and latency in real time.
            </p>

            <ul className="mt-8 space-y-4">
              {FEATURES.map((feature) => {
                const Icon = feature.icon;
                return (
                  <li key={feature.title} className="flex items-start gap-3.5">
                    <div className="icon-tile mt-0.5 h-8 w-8 rounded-lg">
                      <Icon className="h-4 w-4" aria-hidden="true" />
                    </div>
                    <div>
                      <p className="text-[13px] font-medium text-slate-100">{feature.title}</p>
                      <p className="mt-0.5 text-[12.5px] leading-relaxed text-muted-foreground">
                        {feature.description}
                      </p>
                    </div>
                  </li>
                );
              })}
            </ul>
          </div>

          <div className="panel-inset overflow-hidden">
            <div className="flex items-center justify-between gap-2 border-b border-white/[0.06] px-3.5 py-2">
              <span className="flex items-center gap-1.5 text-[10.5px] font-semibold uppercase tracking-[0.14em] text-muted-foreground/80">
                <Terminal className="h-3.5 w-3.5 text-cyan-300" aria-hidden="true" />
                Read your gateway key
              </span>
              <CopyButton
                value={readCommand}
                label="Copy command"
                copiedLabel="Copied"
                variant="ghost"
                size="sm"
                toast="Command copied"
                className="h-7 px-2 text-[11px] text-muted-foreground hover:text-cyan-200"
              />
            </div>
            <div className="px-3.5 py-3 font-mono text-[11.5px] leading-relaxed">
              <div className="break-all text-slate-200">
                <span className="mr-2 select-none text-emerald-400">$</span>
                {readCommand}
              </div>
              <div className="mt-1 pl-4 text-cyan-300/75">trcc_••••••••••••••••••••••••••••</div>
            </div>
          </div>
        </section>

        {/* Right: sign-in card */}
        <section className="flex flex-1 flex-col items-center justify-center px-5 py-10 sm:px-8 lg:py-12">
          <div className="w-full max-w-[440px]">
            <div className="mb-8 flex justify-center lg:hidden">
              <Logo size="lg" />
            </div>

            <Card className="overflow-hidden rounded-2xl border-white/[0.1] bg-[#080d18]/80 shadow-[0_36px_100px_-36px_rgba(0,0,0,0.95)]">
              <div
                aria-hidden="true"
                className="h-px w-full bg-gradient-to-r from-transparent via-cyan-400/70 to-violet-400/40"
              />
              <div className="p-6 sm:p-8">
                <div className="mb-6">
                  <div className="mb-4 flex h-10 w-10 items-center justify-center rounded-xl border border-cyan-400/25 bg-cyan-400/10 text-cyan-300 shadow-[0_0_24px_-8px_rgba(34,211,238,0.65)]">
                    <KeyRound className="h-5 w-5" aria-hidden="true" />
                  </div>
                  <h2 className="text-xl font-semibold tracking-[-0.02em] text-slate-50">
                    Unlock the console
                  </h2>
                  <p className="mt-1.5 text-[13px] leading-relaxed text-muted-foreground">
                    Enter your local gateway key to start an authenticated dashboard session.
                  </p>
                </div>

                <div className="mb-6 flex items-start gap-2.5 rounded-xl border border-cyan-400/[0.14] bg-cyan-400/[0.05] px-3.5 py-3 text-[12px] leading-relaxed text-slate-300">
                  <Info className="mt-0.5 h-3.5 w-3.5 shrink-0 text-cyan-300" aria-hidden="true" />
                  <p>
                    Opening from the{" "}
                    <span className="font-medium text-cyan-100">application menu</span> signs you
                    in automatically. You only need the key when visiting the console directly.
                  </p>
                </div>

                <form onSubmit={handleSubmit} noValidate className="space-y-4">
                  <div className="space-y-2">
                    <div className="flex items-center justify-between gap-2">
                      <Label htmlFor="gateway-key">Gateway key</Label>
                      <span className="font-mono text-[10px] uppercase tracking-[0.12em] text-muted-foreground/60">
                        trcc_…
                      </span>
                    </div>
                    <div className="relative">
                      <KeyRound
                        className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground/60"
                        aria-hidden="true"
                      />
                      <Input
                        ref={inputRef}
                        id="gateway-key"
                        name="gateway-key"
                        type={showKey ? "text" : "password"}
                        value={key}
                        onChange={handleChange}
                        placeholder="Paste your gateway key"
                        autoFocus
                        autoComplete="off"
                        autoCapitalize="off"
                        autoCorrect="off"
                        spellCheck={false}
                        disabled={submitting}
                        aria-invalid={displayError ? true : undefined}
                        aria-describedby={displayError ? "login-error" : undefined}
                        className="h-11 pl-9 pr-11 font-mono text-base sm:text-[13px]"
                      />
                      <button
                        type="button"
                        onClick={() => setShowKey((visible) => !visible)}
                        aria-label={showKey ? "Hide gateway key" : "Show gateway key"}
                        aria-pressed={showKey}
                        disabled={submitting}
                        className="absolute right-1.5 top-1/2 flex h-8 w-8 -translate-y-1/2 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-white/[0.06] hover:text-slate-200 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-cyan-400/40 disabled:opacity-50"
                      >
                        {showKey ? (
                          <EyeOff className="h-4 w-4" aria-hidden="true" />
                        ) : (
                          <Eye className="h-4 w-4" aria-hidden="true" />
                        )}
                      </button>
                    </div>
                  </div>

                  {displayError ? (
                    <div
                      id="login-error"
                      role="alert"
                      aria-live="assertive"
                      className="flex items-start gap-2.5 rounded-lg border border-rose-400/25 bg-rose-500/[0.08] px-3.5 py-3 text-[12.5px] leading-relaxed text-rose-200"
                    >
                      <CircleAlert
                        className="mt-0.5 h-4 w-4 shrink-0 text-rose-300"
                        aria-hidden="true"
                      />
                      <span>{displayError}</span>
                    </div>
                  ) : null}

                  <Button
                    type="submit"
                    size="lg"
                    disabled={submitting || key.trim().length === 0}
                    className="h-11 w-full text-[13.5px] font-semibold"
                  >
                    {submitting ? (
                      <>
                        <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
                        Verifying key…
                      </>
                    ) : (
                      <>
                        Unlock console
                        <ArrowRight className="h-4 w-4" aria-hidden="true" />
                      </>
                    )}
                  </Button>
                </form>

                <div className="mt-6 rounded-xl border border-white/[0.07] bg-white/[0.025] p-3.5">
                  <div className="flex items-start justify-between gap-3">
                    <div className="min-w-0">
                      <p className="flex items-center gap-1.5 text-[11.5px] font-medium text-slate-200">
                        <Terminal className="h-3.5 w-3.5 text-cyan-300" aria-hidden="true" />
                        Where is my key?
                      </p>
                      <p className="mt-1 text-[11.5px] leading-relaxed text-muted-foreground">
                        Stored on disk, readable only by your user:
                      </p>
                      <code className="mt-1.5 block break-all font-mono text-[11px] leading-relaxed text-slate-300">
                        {GATEWAY_KEY_FILE}
                      </code>
                    </div>
                    <CopyButton
                      value={readCommand}
                      iconOnly
                      label="Copy read command"
                      copiedLabel="Copied"
                      variant="ghost"
                      size="icon-sm"
                      toast="Command copied"
                      className="shrink-0 text-muted-foreground hover:text-cyan-200"
                    />
                  </div>
                  <p className="mt-3 border-t border-white/[0.05] pt-2.5 text-[11px] leading-relaxed text-muted-foreground/75">
                    In a terminal, run{" "}
                    <code className="rounded bg-white/[0.05] px-1 py-0.5 font-mono text-[10.5px] text-slate-300">
                      {readCommand}
                    </code>{" "}
                    and paste the key above.
                  </p>
                </div>
              </div>
            </Card>

            <div className="mt-5 flex flex-col items-center gap-2 text-center">
              <div className="flex flex-wrap items-center justify-center gap-x-3 gap-y-1 text-[11px] text-muted-foreground/75">
                <span className="inline-flex items-center gap-1.5">
                  <Lock className="h-3 w-3 text-emerald-400" aria-hidden="true" />
                  Session cookie · HttpOnly
                </span>
                <span className="text-slate-700" aria-hidden="true">
                  •
                </span>
                <span className="font-mono">127.0.0.1:4000</span>
              </div>
              <p className="text-[10.5px] leading-relaxed text-muted-foreground/55">
                The gateway key is never stored in browser storage, URLs, or logs.
              </p>
            </div>
          </div>
        </section>
      </div>
    </div>
  );
}

export default LoginPage;
