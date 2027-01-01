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
    title: "Multi-Provider",
    description: "OpenAI, Anthropic, Google, and more through one endpoint.",
  },
  {
    icon: ShieldCheck,
    title: "Load Balancing",
    description: "Spread requests across active accounts automatically.",
  },
  {
    icon: Lock,
    title: "Usage Tracking",
    description: "Monitor requests, tokens, latency, and costs.",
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
      setLocalError("Enter your gateway key to continue.");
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
      {/* Ambient background glow */}
      <div aria-hidden="true" className="pointer-events-none absolute inset-0">
        <div className="absolute -left-40 -top-52 h-[560px] w-[560px] rounded-full bg-pink-500/[0.1] blur-[130px]" />
        <div className="absolute -right-44 top-0 h-[520px] w-[520px] rounded-full bg-violet-500/[0.1] blur-[140px]" />
      </div>

      <div className="relative mx-auto flex min-h-dvh w-full max-w-[1180px] flex-col items-center justify-center gap-12 px-5 py-10 sm:px-8 lg:flex-row lg:gap-16 xl:gap-24">
        {/* Left: sign-in */}
        <section className="w-full max-w-[430px]">
          <div className="mb-9 flex justify-center lg:justify-start">
            <Logo size="lg" showSubtitle={false} />
          </div>

          <h1 className="text-[28px] font-semibold leading-tight tracking-[-0.025em] text-slate-50">
            Sign in
          </h1>
          <p className="mt-2 text-[13.5px] text-muted-foreground">
            Enter your gateway key to continue
          </p>

          <form onSubmit={handleSubmit} noValidate className="mt-8">
            <div className="space-y-2">
              <Label htmlFor="gateway-key" className="text-[12.5px] text-slate-200">
                Gateway key
              </Label>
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
                  placeholder="Enter your gateway key to continue"
                  autoFocus
                  autoComplete="off"
                  autoCapitalize="off"
                  autoCorrect="off"
                  spellCheck={false}
                  disabled={submitting}
                  aria-invalid={displayError ? true : undefined}
                  aria-describedby={displayError ? "login-error" : undefined}
                  className="h-11 rounded-lg border-white/[0.1] bg-[#0d1017] pl-9 pr-11 font-mono text-base text-slate-100 placeholder:font-sans placeholder:text-muted-foreground/60 sm:text-[13px]"
                />
                <button
                  type="button"
                  onClick={() => setShowKey((visible) => !visible)}
                  aria-label={showKey ? "Hide gateway key" : "Show gateway key"}
                  aria-pressed={showKey}
                  disabled={submitting}
                  className="absolute right-1.5 top-1/2 flex h-8 w-8 -translate-y-1/2 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-white/[0.06] hover:text-slate-200 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-pink-400/40 disabled:opacity-50"
                >
                  {showKey ? (
                    <EyeOff className="h-4 w-4" aria-hidden="true" />
                  ) : (
                    <Eye className="h-4 w-4" aria-hidden="true" />
                  )}
                </button>
              </div>
              <p className="text-[11.5px] leading-relaxed text-muted-foreground/80">
                Stored in{" "}
                <code className="break-all font-mono text-[10.5px] text-slate-400">
                  {GATEWAY_KEY_FILE}
                </code>
              </p>
            </div>

            {displayError ? (
              <div
                id="login-error"
                role="alert"
                aria-live="assertive"
                className="mt-4 flex items-start gap-2.5 rounded-lg border border-rose-400/25 bg-rose-500/[0.08] px-3.5 py-3 text-[12.5px] leading-relaxed text-rose-200"
              >
                <CircleAlert className="mt-0.5 h-4 w-4 shrink-0 text-rose-300" aria-hidden="true" />
                <span>{displayError}</span>
              </div>
            ) : null}

            <Button
              type="submit"
              size="lg"
              disabled={submitting || key.trim().length === 0}
              className="mt-5 h-11 w-full rounded-lg text-[13.5px] font-semibold"
            >
              {submitting ? (
                <>
                  <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
                  Verifying key…
                </>
              ) : (
                <>
                  Continue
                  <ArrowRight className="h-4 w-4" aria-hidden="true" />
                </>
              )}
            </Button>
          </form>

          <div className="mt-5 flex items-start gap-2.5 rounded-lg border border-white/[0.07] bg-white/[0.02] px-3.5 py-3 text-[11.5px] leading-relaxed text-muted-foreground">
            <Terminal className="mt-0.5 h-3.5 w-3.5 shrink-0 text-pink-300" aria-hidden="true" />
            <div className="min-w-0 flex-1">
              <p>
                Read your key in a terminal:{" "}
                <code className="rounded bg-white/[0.05] px-1 py-0.5 font-mono text-[10.5px] text-slate-300">
                  {readCommand}
                </code>
              </p>
              <p className="mt-1 text-muted-foreground/70">
                Opening from the application menu signs you in automatically.
              </p>
            </div>
            <CopyButton
              value={readCommand}
              iconOnly
              label="Copy read command"
              copiedLabel="Copied"
              variant="ghost"
              size="icon-sm"
              toast="Command copied"
              className="shrink-0 text-muted-foreground hover:text-pink-200"
            />
          </div>

          <div className="mt-6 flex flex-wrap items-center justify-center gap-x-3 gap-y-1 text-[11px] text-muted-foreground/70 lg:justify-start">
            <span className="inline-flex items-center gap-1.5">
              <Lock className="h-3 w-3 text-emerald-400" aria-hidden="true" />
              Session cookie · HttpOnly
            </span>
            <span className="text-slate-700" aria-hidden="true">
              •
            </span>
            <span className="font-mono">127.0.0.1:4000</span>
          </div>
        </section>

        {/* Right: product highlights */}
        <section className="hidden w-full max-w-[460px] lg:block">
          <h2 className="text-[26px] font-semibold leading-tight tracking-[-0.025em] text-slate-50">
            Unified AI API Proxy
          </h2>
          <p className="mt-3 text-[13.5px] leading-relaxed text-muted-foreground">
            Route requests to multiple AI providers through a single local endpoint.
            Load balancing, automatic retries, and usage tracking built in.
          </p>

          <div className="mt-8 space-y-3">
            {FEATURES.map((feature) => {
              const Icon = feature.icon;
              return (
                <div
                  key={feature.title}
                  className="flex items-center gap-4 rounded-xl border border-white/[0.07] bg-[#11141c]/85 px-5 py-4"
                >
                  <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border border-pink-400/20 bg-pink-500/[0.12] text-pink-300">
                    <Icon className="h-4 w-4" aria-hidden="true" />
                  </span>
                  <div className="min-w-0">
                    <p className="text-[13.5px] font-semibold text-slate-100">{feature.title}</p>
                    <p className="mt-0.5 text-[12.5px] leading-relaxed text-muted-foreground">
                      {feature.description}
                    </p>
                  </div>
                </div>
              );
            })}
          </div>

          <div className="mt-8 flex items-center gap-2 text-[11.5px] text-muted-foreground/70">
            <Info className="h-3.5 w-3.5 text-pink-300/80" aria-hidden="true" />
            The gateway key is never stored in browser storage, URLs, or logs.
          </div>
        </section>
      </div>
    </div>
  );
}

export default LoginPage;
