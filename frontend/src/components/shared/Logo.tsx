import * as React from "react";
import { useId } from "react";
import { cn } from "@/lib/utils";

export interface LogoMarkProps extends React.SVGProps<SVGSVGElement> {
  /** Rendered pixel size (square). Defaults to 36. */
  size?: number;
}

/**
 * TokenRouter mark: a dark navy tile with three routed inputs converging on a
 * glowing hexagon gateway that forwards a single token. Original artwork; no
 * external assets. Gradient ids are unique per instance via `useId()`.
 */
export const LogoMark = React.forwardRef<SVGSVGElement, LogoMarkProps>(
  ({ size = 36, className, ...props }, ref) => {
    const rawId = useId();
    const uid = rawId.replace(/[^a-zA-Z0-9_-]/g, "");
    const tileId = `trcc-tile-${uid}`;
    const edgeId = `trcc-edge-${uid}`;
    const hexId = `trcc-hex-${uid}`;
    const glowId = `trcc-glow-${uid}`;
    return (
      <svg
        ref={ref}
        width={size}
        height={size}
        viewBox="0 0 48 48"
        fill="none"
        xmlns="http://www.w3.org/2000/svg"
        role="img"
        aria-label="TokenRouter"
        className={cn("shrink-0 drop-shadow-[0_4px_16px_rgba(34,211,238,0.28)]", className)}
        {...props}
      >
        <defs>
          <linearGradient id={tileId} x1="6" y1="4" x2="42" y2="44" gradientUnits="userSpaceOnUse">
            <stop offset="0" stopColor="#13263E" />
            <stop offset="0.55" stopColor="#0A1424" />
            <stop offset="1" stopColor="#05080F" />
          </linearGradient>
          <linearGradient id={edgeId} x1="4" y1="3" x2="44" y2="45" gradientUnits="userSpaceOnUse">
            <stop offset="0" stopColor="#67E8F9" stopOpacity="0.85" />
            <stop offset="0.5" stopColor="#22D3EE" stopOpacity="0.22" />
            <stop offset="1" stopColor="#A78BFA" stopOpacity="0.7" />
          </linearGradient>
          <linearGradient id={hexId} x1="24" y1="16" x2="37" y2="32" gradientUnits="userSpaceOnUse">
            <stop offset="0" stopColor="#67E8F9" />
            <stop offset="0.5" stopColor="#22D3EE" />
            <stop offset="1" stopColor="#818CF8" />
          </linearGradient>
          <radialGradient id={glowId} cx="0" cy="0" r="1" gradientUnits="userSpaceOnUse" gradientTransform="translate(30 24) rotate(90) scale(16)">
            <stop offset="0" stopColor="#22D3EE" stopOpacity="0.45" />
            <stop offset="1" stopColor="#22D3EE" stopOpacity="0" />
          </radialGradient>
        </defs>

        {/* Tile */}
        <rect x="1" y="1" width="46" height="46" rx="13" fill={`url(#${tileId})`} />
        <rect x="1" y="1" width="46" height="46" rx="13" stroke={`url(#${edgeId})`} strokeWidth="1.25" />
        <path d="M8 5.5H40" stroke="white" strokeOpacity="0.12" strokeWidth="1" strokeLinecap="round" />

        {/* Ambient glow behind gateway */}
        <circle cx="30" cy="24" r="16" fill={`url(#${glowId})`} />

        {/* Input nodes */}
        <circle cx="9.5" cy="13.5" r="2.1" fill="#67E8F9" />
        <circle cx="9.5" cy="24" r="2.3" fill="#22D3EE" />
        <circle cx="9.5" cy="34.5" r="2.1" fill="#A78BFA" />

        {/* Routed paths converging on the gateway */}
        <path
          d="M11.8 13.5C18 13.5 17.5 21.75 24 24"
          stroke="#67E8F9"
          strokeWidth="1.8"
          strokeLinecap="round"
          opacity="0.85"
        />
        <path d="M11.8 24H24" stroke="#22D3EE" strokeWidth="2" strokeLinecap="round" />
        <path
          d="M11.8 34.5C18 34.5 17.5 26.25 24 24"
          stroke="#A78BFA"
          strokeWidth="1.8"
          strokeLinecap="round"
          opacity="0.9"
        />

        {/* Hexagon gateway node */}
        <path
          d="M30.5 16.2L37.2 20.1V27.9L30.5 31.8L23.8 27.9V20.1L30.5 16.2Z"
          fill={`url(#${hexId})`}
          stroke="#05080F"
          strokeWidth="1.4"
          strokeLinejoin="round"
        />
        <path
          d="M28.6 21.1L32.6 24L28.6 26.9"
          stroke="#04111C"
          strokeWidth="2.3"
          strokeLinecap="round"
          strokeLinejoin="round"
        />

        {/* Forwarded output */}
        <path d="M37.2 24H43" stroke="#67E8F9" strokeWidth="2" strokeLinecap="round" />
        <path
          d="M40.6 21.8L43 24L40.6 26.2"
          stroke="#67E8F9"
          strokeWidth="1.8"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
      </svg>
    );
  },
);
LogoMark.displayName = "LogoMark";

export interface LogoProps {
  /** Overall scale. */
  size?: "sm" | "md" | "lg" | "xl";
  /** Hide the wordmark and render only the mark. */
  markOnly?: boolean;
  /** Show the "Command Center" subtitle line. */
  showSubtitle?: boolean;
  className?: string;
  markClassName?: string;
}

const LOGO_DIMENSIONS = {
  sm: { mark: 28, title: "text-sm", subtitle: "text-[8.5px]" },
  md: { mark: 34, title: "text-[15px]", subtitle: "text-[9px]" },
  lg: { mark: 44, title: "text-lg", subtitle: "text-[10px]" },
  xl: { mark: 60, title: "text-2xl", subtitle: "text-[11px]" },
} as const;

/** Brand lockup: LogoMark + "TokenRouter" wordmark and optional "Command Center" label. */
export function Logo({
  size = "md",
  markOnly = false,
  showSubtitle = true,
  className,
  markClassName,
}: LogoProps) {
  const dims = LOGO_DIMENSIONS[size];
  return (
    <div className={cn("flex items-center gap-2.5", className)}>
      <LogoMark size={dims.mark} className={markClassName} />
      {markOnly ? null : (
        <div className="flex min-w-0 flex-col leading-none">
          <span
            className={cn(
              "font-semibold tracking-[-0.02em] text-slate-50",
              dims.title,
            )}
          >
            Token<span className="text-cyan-300">Router</span>
          </span>
          {showSubtitle ? (
            <span
              className={cn(
                "mt-1 font-medium uppercase tracking-[0.22em] text-slate-500",
                dims.subtitle,
              )}
            >
              Command Center
            </span>
          ) : null}
        </div>
      )}
    </div>
  );
}

export default Logo;
