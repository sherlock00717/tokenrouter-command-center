import { ShieldCheck } from "lucide-react";
import { LogoMark } from "@/components/shared/Logo";
import { GATEWAY_BASE_URL } from "@/lib/constants";

export interface SplashScreenProps {
  /** Status line under the progress bar. */
  message?: string;
}

/**
 * Full-screen boot splash shown while AuthContext checks /auth/me or exchanges
 * a launcher ticket. Purely decorative; no secrets are displayed.
 */
export function SplashScreen({ message = "Establishing secure local session" }: SplashScreenProps) {
  return (
    <div className="relative flex min-h-dvh flex-col items-center justify-center overflow-hidden px-6">
      {/* Ambient background */}
      <div aria-hidden="true" className="pointer-events-none absolute inset-0">
        <div className="absolute inset-0 bg-grid opacity-60 [mask-image:radial-gradient(ellipse_60%_55%_at_50%_45%,black,transparent)]" />
        <div className="absolute left-1/2 top-1/2 h-[520px] w-[520px] -translate-x-1/2 -translate-y-1/2 rounded-full bg-pink-500/[0.09] blur-[110px]" />
        <div className="absolute left-[58%] top-[42%] h-[360px] w-[360px] rounded-full bg-violet-500/[0.09] blur-[100px]" />
      </div>

      <div className="relative flex flex-col items-center text-center">
        {/* Animated mark */}
        <div className="relative mb-8 flex h-28 w-28 items-center justify-center">
          <div className="absolute -inset-5 rounded-full border border-dashed border-pink-400/15 animate-spin-slow" />
          <svg
            className="absolute -inset-1 h-[120px] w-[120px] animate-spin"
            viewBox="0 0 120 120"
            fill="none"
            aria-hidden="true"
          >
            <defs>
              <linearGradient id="splash-arc" x1="0" y1="0" x2="120" y2="120" gradientUnits="userSpaceOnUse">
                <stop offset="0" stopColor="#ec4899" />
                <stop offset="0.6" stopColor="#C084FC" stopOpacity="0.6" />
                <stop offset="1" stopColor="#a78bfa" stopOpacity="0" />
              </linearGradient>
            </defs>
            <circle
              cx="60"
              cy="60"
              r="54"
              stroke="url(#splash-arc)"
              strokeWidth="2"
              strokeLinecap="round"
              strokeDasharray="88 252"
            />
          </svg>
          <div className="absolute inset-0 rounded-[30px] bg-pink-400/[0.12] blur-2xl" />
          <LogoMark size={76} className="relative" />
        </div>

        <h1 className="text-xl font-semibold tracking-[-0.02em] text-slate-50 sm:text-2xl">
          Token<span className="text-pink-300">Router</span> Command Center
        </h1>
        <p className="mt-2 font-mono text-[10.5px] uppercase tracking-[0.24em] text-slate-500">
          Local AI Routing Gateway
        </p>

        <div className="mt-8 h-1 w-56 overflow-hidden rounded-full bg-white/[0.06]">
          <div className="h-full w-1/2 animate-progress-indeterminate rounded-full bg-gradient-to-r from-pink-400 via-pink-300 to-violet-400" />
        </div>
        <p className="mt-4 flex items-center gap-2 text-xs text-muted-foreground" role="status" aria-live="polite">
          <span className="relative flex h-1.5 w-1.5">
            <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-pink-400 opacity-60" />
            <span className="relative inline-flex h-1.5 w-1.5 rounded-full bg-pink-400" />
          </span>
          {message}…
        </p>
      </div>

      <div className="absolute inset-x-0 bottom-8 flex justify-center px-6">
        <div className="inline-flex items-center gap-2 rounded-full border border-white/[0.07] bg-white/[0.025] px-3 py-1.5 text-[11px] text-muted-foreground backdrop-blur">
          <ShieldCheck className="h-3.5 w-3.5 text-emerald-400" aria-hidden="true" />
          <span>Loopback only</span>
          <span className="text-slate-600">·</span>
          <span className="font-mono text-[10.5px] text-slate-400">{GATEWAY_BASE_URL.replace("http://", "")}</span>
        </div>
      </div>
    </div>
  );
}

export default SplashScreen;
