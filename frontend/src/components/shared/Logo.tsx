import * as React from "react";
import { useId } from "react";
import { cn } from "@/lib/utils";

export interface LogoMarkProps extends React.SVGProps<SVGSVGElement> {
  /** Rendered pixel size (square). Defaults to 36. */
  size?: number;
}

/**
 * TokenRouter mark: a pink-to-violet rounded tile with a white routing
 * asterisk, in the style of the OmniRoute brand mark. Original artwork; no
 * external assets. Gradient ids are unique per instance via `useId()`.
 */
export const LogoMark = React.forwardRef<SVGSVGElement, LogoMarkProps>(
  ({ size = 36, className, ...props }, ref) => {
    const rawId = useId();
    const uid = rawId.replace(/[^a-zA-Z0-9_-]/g, "");
    const tileId = `trcc-tile-${uid}`;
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
        className={cn("shrink-0 drop-shadow-[0_4px_14px_rgba(236,72,153,0.32)]", className)}
        {...props}
      >
        <defs>
          <linearGradient id={tileId} x1="4" y1="4" x2="44" y2="44" gradientUnits="userSpaceOnUse">
            <stop offset="0" stopColor="#F43F5E" />
            <stop offset="0.5" stopColor="#EC4899" />
            <stop offset="1" stopColor="#A855F7" />
          </linearGradient>
        </defs>

        {/* Tile */}
        <rect x="2" y="2" width="44" height="44" rx="12" fill={`url(#${tileId})`} />
        <rect x="2.5" y="2.5" width="43" height="43" rx="11.5" stroke="white" strokeOpacity="0.16" />

        {/* Routing asterisk / sparkle */}
        <g stroke="white" strokeWidth="3.2" strokeLinecap="round">
          <path d="M24 11V37" />
          <path d="M13.5 17.4L34.5 30.6" />
          <path d="M34.5 17.4L13.5 30.6" />
        </g>
        <circle cx="24" cy="24" r="4.6" fill="#0A0C12" fillOpacity="0.22" />
        <circle cx="24" cy="24" r="2.4" fill="white" />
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
            Token<span className="text-pink-300">Router</span>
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
