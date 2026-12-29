import { clsx, type ClassValue } from "clsx";
import { twMerge } from "tailwind-merge";

/** Tailwind-aware className combiner (shadcn/ui convention). */
export function cn(...inputs: ClassValue[]): string {
  return twMerge(clsx(inputs));
}

const DASH = "—";

function isFiniteNumber(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

/** Grouped integer/decimal formatting, e.g. 12345.6 -> "12,345.6". */
export function formatNumber(
  value: number | null | undefined,
  options: Intl.NumberFormatOptions = {},
): string {
  if (!isFiniteNumber(value)) return DASH;
  return new Intl.NumberFormat("en-US", {
    maximumFractionDigits: 2,
    ...options,
  }).format(value);
}

/**
 * Compact human formatting: 950 -> "950", 1234 -> "1.23K",
 * 1_234_567 -> "1.23M", 2_500_000_000 -> "2.5B".
 */
export function compactNumber(
  value: number | null | undefined,
  digits = 2,
): string {
  if (!isFiniteNumber(value)) return DASH;
  const abs = Math.abs(value);
  if (abs < 1000) {
    return formatNumber(value, { maximumFractionDigits: Math.max(digits, 0) });
  }
  const units = [
    { limit: 1e12, suffix: "T" },
    { limit: 1e9, suffix: "B" },
    { limit: 1e6, suffix: "M" },
    { limit: 1e3, suffix: "K" },
  ] as const;
  for (const { limit, suffix } of units) {
    if (abs >= limit) {
      const scaled = value / limit;
      const decimals = Math.abs(scaled) >= 100 ? Math.min(digits, 1) : digits;
      const text = scaled
        .toFixed(decimals)
        .replace(/\.0+$/, "")
        .replace(/(\.\d*?)0+$/, "$1");
      return `${text}${suffix}`;
    }
  }
  return formatNumber(value);
}

/**
 * Token counts. Under 1,000 renders exact grouped numbers, larger values use
 * compact notation ("12.4K", "3.21M") unless `precise` is requested.
 */
export function formatTokens(
  value: number | null | undefined,
  options: { precise?: boolean; digits?: number } = {},
): string {
  if (!isFiniteNumber(value)) return DASH;
  const { precise = false, digits = 2 } = options;
  if (precise || Math.abs(value) < 1000) {
    return formatNumber(value, { maximumFractionDigits: precise ? 0 : 2 });
  }
  return compactNumber(value, digits);
}

/** Latency / duration in milliseconds: 842 -> "842 ms", 1234 -> "1.23 s". */
export function formatMs(
  value: number | null | undefined,
  digits = 2,
): string {
  if (!isFiniteNumber(value)) return DASH;
  const abs = Math.abs(value);
  if (abs === 0) return "0 ms";
  if (abs < 1) return "<1 ms";
  if (abs < 1000) return `${Math.round(value)} ms`;
  if (abs < 60_000) return `${(value / 1000).toFixed(digits)} s`;
  const minutes = Math.floor(abs / 60_000);
  const seconds = Math.round((abs % 60_000) / 1000);
  return `${minutes}m ${seconds}s`;
}

/**
 * Relative time from an epoch timestamp in seconds.
 * "just now", "12s ago", "3m ago", "2h ago", "4d ago", or "in 12s".
 */
export function formatRelative(
  epochSeconds: number | null | undefined,
  nowMs: number = Date.now(),
): string {
  if (!isFiniteNumber(epochSeconds) || epochSeconds <= 0) return DASH;
  const diffMs = nowMs - epochSeconds * 1000;
  const future = diffMs < 0;
  const abs = Math.abs(diffMs);
  const seconds = Math.floor(abs / 1000);
  if (seconds < 5) return future ? "in a moment" : "just now";
  const format = (n: number, unit: string) => {
    const rounded = Math.floor(n);
    const label = `${rounded}${unit}`;
    return future ? `in ${label}` : `${label} ago`;
  };
  if (seconds < 60) return format(seconds, "s");
  const minutes = seconds / 60;
  if (minutes < 60) return format(minutes, "m");
  const hours = minutes / 60;
  if (hours < 24) return format(hours, "h");
  const days = hours / 24;
  if (days < 30) return format(days, "d");
  const months = days / 30.44;
  if (months < 12) return format(months, "mo");
  return format(days / 365.25, "y");
}

/** Absolute local date+time from epoch seconds, e.g. "Dec 25, 2026, 20:58:12". */
export function formatDateTime(
  epochSeconds: number | null | undefined,
  options: Intl.DateTimeFormatOptions = {},
): string {
  if (!isFiniteNumber(epochSeconds) || epochSeconds <= 0) return DASH;
  return new Intl.DateTimeFormat(undefined, {
    month: "short",
    day: "numeric",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    ...options,
  }).format(new Date(epochSeconds * 1000));
}

/** Local clock time from epoch seconds, e.g. "20:58:12". */
export function formatTime(
  epochSeconds: number | null | undefined,
  options: Intl.DateTimeFormatOptions = {},
): string {
  if (!isFiniteNumber(epochSeconds) || epochSeconds <= 0) return DASH;
  return new Intl.DateTimeFormat(undefined, {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    ...options,
  }).format(new Date(epochSeconds * 1000));
}

/** Local date from epoch seconds, e.g. "Dec 25, 2026". */
export function formatDate(
  epochSeconds: number | null | undefined,
  options: Intl.DateTimeFormatOptions = {},
): string {
  if (!isFiniteNumber(epochSeconds) || epochSeconds <= 0) return DASH;
  return new Intl.DateTimeFormat(undefined, {
    month: "short",
    day: "numeric",
    year: "numeric",
    ...options,
  }).format(new Date(epochSeconds * 1000));
}

/** Process uptime from seconds: "3d 4h 12m", "4h 12m", "12m 05s", "45s". */
export function formatUptime(
  totalSeconds: number | null | undefined,
): string {
  if (!isFiniteNumber(totalSeconds) || totalSeconds < 0) return DASH;
  const s = Math.floor(totalSeconds);
  const days = Math.floor(s / 86_400);
  const hours = Math.floor((s % 86_400) / 3600);
  const minutes = Math.floor((s % 3600) / 60);
  const seconds = s % 60;
  if (days > 0) return `${days}d ${hours}h ${minutes}m`;
  if (hours > 0) return `${hours}h ${minutes}m`;
  if (minutes > 0) return `${minutes}m ${String(seconds).padStart(2, "0")}s`;
  return `${seconds}s`;
}

/** Byte sizes: 1536 -> "1.5 KB" (binary units, 1024). */
export function formatBytes(
  bytes: number | null | undefined,
  decimals = 1,
): string {
  if (!isFiniteNumber(bytes)) return DASH;
  if (bytes === 0) return "0 B";
  const units = ["B", "KB", "MB", "GB", "TB"];
  const exponent = Math.min(
    Math.floor(Math.log(Math.abs(bytes)) / Math.log(1024)),
    units.length - 1,
  );
  const value = bytes / 1024 ** exponent;
  const fixed = exponent === 0 ? 0 : decimals;
  return `${value.toFixed(fixed)} ${units[exponent]}`;
}

/** Percentage with optional null passthrough: 0.9942 -> "99.4%" if ratio, or use with percent value. */
export function formatPercent(
  value: number | null | undefined,
  digits = 1,
): string {
  if (!isFiniteNumber(value)) return DASH;
  return `${value.toFixed(digits)}%`;
}

/** Countdown seconds: 75 -> "1m 15s", 42 -> "42s". */
export function formatCountdown(totalSeconds: number | null | undefined): string {
  if (!isFiniteNumber(totalSeconds) || totalSeconds <= 0) return "0s";
  const s = Math.ceil(totalSeconds);
  if (s < 60) return `${s}s`;
  const minutes = Math.floor(s / 60);
  const seconds = s % 60;
  if (minutes < 60) return seconds ? `${minutes}m ${seconds}s` : `${minutes}m`;
  const hours = Math.floor(minutes / 60);
  return `${hours}h ${minutes % 60}m`;
}

/** Normalize a timestamp that may be epoch seconds, epoch milliseconds, or ISO text -> epoch seconds. */
export function toEpochSeconds(
  value: number | string | null | undefined,
): number | null {
  if (value === null || value === undefined || value === "") return null;
  if (typeof value === "number") {
    if (!Number.isFinite(value)) return null;
    return value > 1e12 ? value / 1000 : value;
  }
  const numeric = Number(value);
  if (Number.isFinite(numeric) && /^\d+(\.\d+)?$/.test(value.trim())) {
    return numeric > 1e12 ? numeric / 1000 : numeric;
  }
  const parsed = Date.parse(value);
  return Number.isNaN(parsed) ? null : parsed / 1000;
}

/** Extract a concise human message from unknown thrown values. */
export function getErrorMessage(
  error: unknown,
  fallback = "Something went wrong. Please try again.",
): string {
  if (error instanceof Error && error.message) return error.message;
  if (typeof error === "string" && error.trim()) return error;
  if (error && typeof error === "object" && "detail" in error) {
    const detail = (error as { detail?: unknown }).detail;
    if (typeof detail === "string" && detail.trim()) return detail;
  }
  return fallback;
}

/** Copy text to the clipboard with a fallback for non-secure contexts. */
export async function copyText(text: string): Promise<boolean> {
  try {
    if (typeof navigator !== "undefined" && navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    // Fall through to the legacy path (permissions, focus issues, etc.).
  }
  try {
    if (typeof document === "undefined") return false;
    const textarea = document.createElement("textarea");
    textarea.value = text;
    textarea.setAttribute("readonly", "");
    textarea.style.position = "fixed";
    textarea.style.top = "0";
    textarea.style.left = "-9999px";
    textarea.style.opacity = "0";
    document.body.appendChild(textarea);
    textarea.focus();
    textarea.select();
    const ok = document.execCommand("copy");
    document.body.removeChild(textarea);
    return ok;
  } catch {
    return false;
  }
}

/** Trigger a browser download for a Blob. */
export function downloadBlob(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.rel = "noopener";
  document.body.appendChild(link);
  link.click();
  link.remove();
  // Give the browser a tick to pick up the download before revoking.
  window.setTimeout(() => URL.revokeObjectURL(url), 1500);
}

/** Parse a filename from a Content-Disposition header. */
export function filenameFromContentDisposition(
  header: string | null,
  fallback: string,
): string {
  if (!header) return fallback;
  const utf8 = /filename\*\s*=\s*UTF-8''([^;]+)/i.exec(header);
  if (utf8?.[1]) {
    try {
      return decodeURIComponent(utf8[1].trim().replace(/^"|"$/g, ""));
    } catch {
      // ignore malformed encoding
    }
  }
  const plain = /filename\s*=\s*"?([^";]+)"?/i.exec(header);
  return plain?.[1]?.trim() || fallback;
}

/** Clamp a number into [min, max]. */
export function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value));
}

/** Shorten a long error/URL for compact table cells while preserving the full value in `title`. */
export function truncate(text: string | null | undefined, max = 80): string {
  if (!text) return "";
  if (text.length <= max) return text;
  return `${text.slice(0, Math.max(0, max - 1))}…`;
}

/** Convert epoch seconds to a `datetime-local` input value in local time. */
export function toDateTimeLocalValue(epochSeconds: number | null | undefined): string {
  if (!isFiniteNumber(epochSeconds)) return "";
  return toLocalInputValue(new Date(epochSeconds * 1000));
}

/** Convert a Date to the `YYYY-MM-DDTHH:mm` string expected by datetime-local inputs. */
export function toLocalInputValue(date: Date): string {
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

/** Convert a `datetime-local` input value (local time) to an ISO-8601 string with timezone offset. */
export function localInputToIso(value: string): string | undefined {
  if (!value) return undefined;
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return undefined;
  return date.toISOString();
}
