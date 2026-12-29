import { describe, expect, it } from "vitest";
import {
  clamp,
  compactNumber,
  filenameFromContentDisposition,
  formatCountdown,
  formatMs,
  formatNumber,
  formatPercent,
  formatRelative,
  formatTokens,
  formatUptime,
  getErrorMessage,
  localInputToIso,
  toDateTimeLocalValue,
  toEpochSeconds,
  truncate,
} from "../utils";

describe("number formatting", () => {
  it("formats grouped numbers and rejects non-finite input", () => {
    expect(formatNumber(12345.6)).toBe("12,345.6");
    expect(formatNumber(0)).toBe("0");
    expect(formatNumber(null)).toBe("—");
    expect(formatNumber(Number.NaN)).toBe("—");
  });

  it("compacts large values", () => {
    expect(compactNumber(950)).toBe("950");
    expect(compactNumber(1234)).toBe("1.23K");
    expect(compactNumber(1_234_567)).toBe("1.23M");
    expect(compactNumber(2_500_000_000)).toBe("2.5B");
    expect(compactNumber(undefined)).toBe("—");
  });

  it("formats tokens with exact small values and compact large values", () => {
    expect(formatTokens(999)).toBe("999");
    expect(formatTokens(12_400)).toBe("12.4K");
    expect(formatTokens(3_210_000)).toBe("3.21M");
    expect(formatTokens(12_400, { precise: true })).toBe("12,400");
    expect(formatTokens(null)).toBe("—");
  });

  it("formats percentages", () => {
    expect(formatPercent(99.42, 1)).toBe("99.4%");
    expect(formatPercent(null)).toBe("—");
  });
});

describe("duration formatting", () => {
  it("formats milliseconds across units", () => {
    expect(formatMs(0)).toBe("0 ms");
    expect(formatMs(0.4)).toBe("<1 ms");
    expect(formatMs(842.4)).toBe("842 ms");
    expect(formatMs(1234)).toBe("1.23 s");
    expect(formatMs(125_000)).toBe("2m 5s");
    expect(formatMs(null)).toBe("—");
  });

  it("formats relative time in the past and future", () => {
    const now = Date.UTC(2026, 11, 25, 12, 0, 0);
    const nowSec = now / 1000;
    expect(formatRelative(nowSec - 2, now)).toBe("just now");
    expect(formatRelative(nowSec - 12, now)).toBe("12s ago");
    expect(formatRelative(nowSec - 180, now)).toBe("3m ago");
    expect(formatRelative(nowSec - 7200, now)).toBe("2h ago");
    expect(formatRelative(nowSec - 3 * 86400, now)).toBe("3d ago");
    expect(formatRelative(nowSec + 30, now)).toBe("in 30s");
    expect(formatRelative(null, now)).toBe("—");
  });

  it("formats uptime", () => {
    expect(formatUptime(45)).toBe("45s");
    expect(formatUptime(125)).toBe("2m 05s");
    expect(formatUptime(3 * 3600 + 12 * 60)).toBe("3h 12m");
    expect(formatUptime(86400 + 4 * 3600 + 12 * 60)).toBe("1d 4h 12m");
    expect(formatUptime(-1)).toBe("—");
  });

  it("formats countdowns", () => {
    expect(formatCountdown(0)).toBe("0s");
    expect(formatCountdown(0.2)).toBe("1s");
    expect(formatCountdown(42)).toBe("42s");
    expect(formatCountdown(75)).toBe("1m 15s");
    expect(formatCountdown(120)).toBe("2m");
    expect(formatCountdown(3720)).toBe("1h 2m");
  });
});

describe("time helpers", () => {
  it("normalizes epoch seconds, milliseconds and ISO strings", () => {
    expect(toEpochSeconds(1_700_000_000)).toBe(1_700_000_000);
    expect(toEpochSeconds(1_700_000_000_000)).toBe(1_700_000_000);
    expect(toEpochSeconds("1700000000")).toBe(1_700_000_000);
    expect(toEpochSeconds("2023-11-14T22:13:20Z")).toBe(1_700_000_000);
    expect(toEpochSeconds("")).toBeNull();
    expect(toEpochSeconds("not-a-date")).toBeNull();
  });

  it("converts local datetime-local values to ISO and back", () => {
    const local = "2026-12-25T21:30";
    const iso = localInputToIso(local);
    expect(iso).toBe(new Date(local).toISOString());
    expect(localInputToIso("")).toBeUndefined();
    expect(toDateTimeLocalValue(null)).toBe("");
    expect(toDateTimeLocalValue(1_700_000_000)).toMatch(/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/);
  });
});

describe("misc helpers", () => {
  it("clamps numbers", () => {
    expect(clamp(5, 0, 10)).toBe(5);
    expect(clamp(-1, 0, 10)).toBe(0);
    expect(clamp(11, 0, 10)).toBe(10);
  });

  it("truncates long text", () => {
    expect(truncate("short", 10)).toBe("short");
    expect(truncate("abcdefghij", 5)).toBe("abcd…");
    expect(truncate(null)).toBe("");
  });

  it("extracts error messages", () => {
    expect(getErrorMessage(new Error("boom"))).toBe("boom");
    expect(getErrorMessage({ detail: "bad input" })).toBe("bad input");
    expect(getErrorMessage("oops")).toBe("oops");
    expect(getErrorMessage(null, "fallback")).toBe("fallback");
  });

  it("parses filenames from Content-Disposition", () => {
    expect(
      filenameFromContentDisposition('attachment; filename="history.csv"', "fallback.csv"),
    ).toBe("history.csv");
    expect(
      filenameFromContentDisposition(
        "attachment; filename*=UTF-8''tokenrouter%20history.json",
        "fallback.json",
      ),
    ).toBe("tokenrouter history.json");
    expect(filenameFromContentDisposition(null, "fallback.csv")).toBe("fallback.csv");
  });
});
