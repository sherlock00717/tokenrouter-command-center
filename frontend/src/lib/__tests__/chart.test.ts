import { describe, expect, it } from "vitest";
import {
  BUCKET_SECONDS_BY_RANGE,
  bucketLabel,
  bucketSecondsForRange,
  formatChartTime,
  formatChartTooltipTime,
  formatCountTick,
  rangeLabel,
  rangeShortLabel,
  timeAxisTicks,
  withAlpha,
} from "../chart";

describe("chart range helpers", () => {
  it("labels the six supported ranges", () => {
    expect(rangeLabel(5)).toBe("Last 5 minutes");
    expect(rangeLabel(60)).toBe("Last hour");
    expect(rangeLabel(43200)).toBe("Last 30 days");
    expect(rangeShortLabel(1440)).toBe("24h");
    expect(rangeLabel(7)).toBe("Last 7 minutes");
  });

  it("uses the backend bucket widths for supported ranges", () => {
    expect(bucketSecondsForRange(5)).toBe(5);
    expect(bucketSecondsForRange(60)).toBe(60);
    expect(bucketSecondsForRange(1440)).toBe(900);
    expect(bucketSecondsForRange(43200)).toBe(21600);
    expect(BUCKET_SECONDS_BY_RANGE[10080]).toBe(7200);
    expect(bucketSecondsForRange(7)).toBeGreaterThan(0);
  });

  it("formats bucket labels", () => {
    expect(bucketLabel(5)).toBe("5s");
    expect(bucketLabel(60)).toBe("1m");
    expect(bucketLabel(7200)).toBe("2h");
    expect(bucketLabel(86400)).toBe("1d");
  });
});

describe("chart formatting", () => {
  it("converts hex colors with alpha to rgba", () => {
    expect(withAlpha("#22d3ee", 0.5)).toBe("rgba(34, 211, 238, 0.5)");
    expect(withAlpha("#fff", 0.1)).toBe("rgba(255, 255, 255, 0.1)");
    expect(withAlpha("not-a-color", 0.5)).toBe("not-a-color");
  });

  it("formats axis time by range granularity", () => {
    const ts = new Date(2026, 11, 25, 21, 5, 9).getTime() / 1000;
    expect(formatChartTime(ts, 5)).toMatch(/^21:05:09$/);
    expect(formatChartTime(ts, 60)).toMatch(/^21:05$/);
    expect(formatChartTime(ts, 1440)).toMatch(/^21:05$/);
    expect(formatChartTime(ts, 10080)).toBe("Dec 25");
    expect(formatChartTime(ts, 43200)).toBe("Dec 25");
    expect(formatChartTime(Number.NaN, 60)).toBe("");
  });

  it("formats richer tooltip timestamps", () => {
    const ts = new Date(2026, 11, 25, 21, 5, 9).getTime() / 1000;
    expect(formatChartTooltipTime(ts, 60)).toBe("21:05:09");
    expect(formatChartTooltipTime(ts, 1440)).toBe("Dec 25, 21:05:09");
    expect(formatChartTooltipTime(ts, 43200)).toBe("Dec 25, 2026 21:05:09");
  });

  it("picks evenly spaced axis ticks", () => {
    const points = Array.from({ length: 10 }, (_, i) => ({ ts: i * 10 }));
    expect(timeAxisTicks([], 5)).toEqual([]);
    expect(timeAxisTicks(points.slice(0, 4), 5)).toEqual([0, 10, 20, 30]);
    const ticks = timeAxisTicks(points, 5);
    expect(ticks).toHaveLength(5);
    expect(ticks[0]).toBe(0);
    expect(ticks[ticks.length - 1]).toBe(90);
    expect(new Set(ticks).size).toBe(ticks.length);
  });

  it("compacts count ticks", () => {
    expect(formatCountTick(0)).toBe("0");
    expect(formatCountTick(1500)).toBe("1.5K");
  });
});
