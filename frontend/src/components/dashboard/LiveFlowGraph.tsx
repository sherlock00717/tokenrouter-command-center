import * as React from "react";
import { Activity, CircleAlert, Cpu, Minus, Plus, RotateCcw, Server, X, Zap } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { historyApi, monitoringApi } from "@/lib/api";
import type {
  Account,
  AccountHealthMetrics,
  AccountMonitoring,
  ActiveRequestDetail,
  DashboardState,
  HistoryItem,
  LocalLlmActiveRequest,
  LocalLlmMonitoring,
  MonitoringData,
  ProxyMode,
  QueuedRequestDetail,
} from "@/lib/types";
import {
  cn,
  formatMs,
  formatNumber,
  formatPercent,
  formatRelative,
  formatTokens,
  truncate,
} from "@/lib/utils";

const WORLD_WIDTH = 1300;
const NODE_START_Y = 20;
const MAX_REQUEST_NODES = 8;
const MAX_LOCAL_MODELS = 6;
const ACTIVE_COOLDOWN_MS = 5000;

const REQUEST_X = 10;
const REQUEST_WIDTH = 205;
const REQUEST_HEIGHT = 62;
const REQUEST_SPACING = 70;

const TOKENROUTER_X = 265;
const TOKENROUTER_WIDTH = 210;
const TOKENROUTER_HEIGHT = 86;

const ROUTE_X = 530;
const ROUTE_WIDTH = 190;
const ROUTE_HEIGHT = 104;

const ACCOUNT_X = 775;
const ACCOUNT_WIDTH = 235;
const ACCOUNT_HEIGHT = 104;
const ACCOUNT_SPACING = 110;

const LOCAL_MODEL_HEIGHT = 86;
const LOCAL_MODEL_SPACING = 94;

const SERVER_X = 1075;
const SERVER_WIDTH = 210;
const SERVER_HEIGHT = 104;

const ROUTE_COLORS: Record<ProxyMode, string> = {
  direct: "#38bdf8",
  manual: "#22d3ee",
  pool: "#fbbf24",
  tor: "#a78bfa",
};

interface GraphNodeRow {
  label: string;
  value: string;
  pct?: number;
  bar?: string;
}

interface GraphNodeSpec {
  id: string;
  x: number;
  y: number;
  width: number;
  height: number;
  title: string;
  subtitle?: string;
  color: string;
  rows: GraphNodeRow[];
  bad?: boolean;
  active?: boolean;
  titleAttr?: string;
}

interface FlowEdge {
  id: string;
  x1: number;
  y1: number;
  x2: number;
  y2: number;
  color: string;
  bad: boolean;
  active: boolean;
  phase: number;
}

interface AccountVisual {
  label: string;
  color: string;
  bad: boolean;
}

interface AccountVisualNode {
  account: Account;
  mon: AccountMonitoring | undefined;
  visual: AccountVisual;
  node: GraphNodeSpec;
  centerY: number;
}

interface RouteGroup {
  key: string;
  label: string;
  mode: ProxyMode;
  provider: string;
  color: string;
  accounts: AccountVisualNode[];
  node: GraphNodeSpec;
  centerY: number;
}

interface LocalModelVisual {
  model: LocalLlmMonitoring["models"][number];
  node: GraphNodeSpec;
  centerY: number;
}

interface DirectAppVisual {
  name: string;
  count: number;
  node: GraphNodeSpec;
  centerY: number;
}

interface ServerVisualNode {
  key: string;
  title: string;
  provider: string;
  isLocal: boolean;
  node: GraphNodeSpec;
  centerY: number;
}

type RequestSelection =
  | { kind: "active"; detail: ActiveRequestDetail }
  | { kind: "queued"; detail: QueuedRequestDetail }
  | { kind: "local"; detail: LocalLlmActiveRequest }
  | { kind: "history"; item: HistoryItem };

interface RequestVisualNode {
  node: GraphNodeSpec;
  edgeId: string;
  bad: boolean;
  selection: RequestSelection;
}

interface AggregatedHealth {
  requests: number;
  successRate: number | null;
  errorRate: number | null;
  requestsPerMinute: number;
  tokensPerMinute: number;
  slowLatencyMs: number | null;
}

function aggregateAccountHealth(accounts: AccountVisualNode[]): AggregatedHealth | null {
  const metrics: AccountHealthMetrics[] = [];
  for (const entry of accounts) {
    const health = entry.mon?.health;
    if (health && health.requests > 0) metrics.push(health);
  }
  if (metrics.length === 0) return null;
  let requests = 0;
  let success = 0;
  let failed = 0;
  let tokens = 0;
  let slowLatency: number | null = null;
  for (const health of metrics) {
    requests += health.requests;
    success += health.successful_requests;
    failed += health.failed_requests;
    tokens += health.tokens;
    if (
      health.slow_latency_ms !== null &&
      (slowLatency === null || health.slow_latency_ms > slowLatency)
    ) {
      slowLatency = health.slow_latency_ms;
    }
  }
  const windowSeconds = metrics[0].window_seconds || 300;
  return {
    requests,
    successRate: requests > 0 ? (success / requests) * 100 : null,
    errorRate: requests > 0 ? (failed / requests) * 100 : null,
    requestsPerMinute: requests > 0 ? (requests * 60) / windowSeconds : 0,
    tokensPerMinute: requests > 0 ? (tokens * 60) / windowSeconds : 0,
    slowLatencyMs: slowLatency,
  };
}

function accountTitle(account: Account): string {
  return /^\d+$/.test(account.name) ? `Account ${account.name}` : account.name;
}

function accountVisual(account: Account, mon: AccountMonitoring | undefined): AccountVisual {
  if (mon?.hard_stop.active) {
    return { label: "Hard stop", color: "#fb7185", bad: true };
  }
  const status = (account.connection_status || "unknown").toLowerCase();
  if (status === "error") {
    return { label: "Error", color: "#fb7185", bad: true };
  }
  if (status === "rate_limited" || (mon?.provider_cooldown_remaining_seconds ?? 0) > 0) {
    return { label: "Rate limited", color: "#fbbf24", bad: false };
  }
  if (status === "connected") {
    return { label: "Connected", color: "#34d399", bad: false };
  }
  return { label: "Not tested", color: "#64748b", bad: false };
}

function routeLabel(account: Account): string {
  if (account.proxy_mode === "tor") return "Tor";
  if (account.proxy_mode === "pool") return "Proxy pool";
  if (account.proxy_mode === "manual") return account.proxy_display || "Manual proxy";
  return "Direct";
}

function isLocalAccount(account: Account): boolean {
  const provider = (account.provider || "").toLowerCase();
  const base = (account.base_url || "").toLowerCase();
  if (provider.includes("ollama") || provider.includes("local llm")) return true;
  if (base.includes("127.0.0.1") || base.includes("localhost") || base.includes(":11434")) {
    return true;
  }
  try {
    const parsed = new URL(account.base_url);
    const host = parsed.hostname.toLowerCase();
    return host === "127.0.0.1" || host === "localhost" || host === "::1" || host === "[::1]";
  } catch {
    return false;
  }
}

function serverHost(raw: string): string {
  try {
    const parsed = new URL(raw);
    return `${parsed.hostname}${parsed.port ? `:${parsed.port}` : ""}`;
  } catch {
    return raw.replace(/^https?:\/\//, "").replace(/\/.*$/, "") || "unknown host";
  }
}

function usePrefersReducedMotion(): boolean {
  const [reduced, setReduced] = React.useState(false);
  React.useEffect(() => {
    const query = window.matchMedia("(prefers-reduced-motion: reduce)");
    const update = () => setReduced(query.matches);
    update();
    query.addEventListener("change", update);
    return () => query.removeEventListener("change", update);
  }, []);
  return reduced;
}

const activeRequestKey = (item: ActiveRequestDetail) => item.request_id;
const localRequestKey = (item: LocalLlmActiveRequest) => item.id;

function useCooldownList<T>(
  current: T[],
  keyOf: (item: T) => string | number,
  nowMs: number,
): T[] {
  const [held, setHeld] = React.useState<Array<{ item: T; lastSeen: number }>>([]);

  React.useEffect(() => {
    setHeld((previous) => {
      const next = new Map<string, { item: T; lastSeen: number }>();
      for (const entry of previous) {
        if (nowMs - entry.lastSeen <= ACTIVE_COOLDOWN_MS) {
          next.set(String(keyOf(entry.item)), entry);
        }
      }
      for (const item of current) {
        next.set(String(keyOf(item)), { item, lastSeen: nowMs });
      }
      return Array.from(next.values());
    });
  }, [current, keyOf, nowMs]);

  const result = React.useMemo(() => held.map((entry) => entry.item), [held]);
  return result;
}

function useLiveFlowData() {
  const [monitoring, setMonitoring] = React.useState<MonitoringData | null>(null);
  const [history, setHistory] = React.useState<HistoryItem[]>([]);

  React.useEffect(() => {
    let cancelled = false;
    const load = async () => {
      try {
        const [nextMonitoring, nextHistory] = await Promise.all([
          monitoringApi.get(),
          historyApi.list({ limit: 12 }),
        ]);
        if (cancelled) return;
        setMonitoring(nextMonitoring);
        setHistory(nextHistory.items);
      } catch {
        // Keep the previous snapshot; the next poll retries.
      }
    };
    void load();
    const interval = window.setInterval(() => void load(), 2000);
    return () => {
      cancelled = true;
      window.clearInterval(interval);
    };
  }, []);

  return { monitoring, history };
}

function GraphNode({
  node,
  onSelect,
  selected = false,
}: {
  node: GraphNodeSpec;
  onSelect?: () => void;
  selected?: boolean;
}) {
  const lightHeader = ["#fbbf24", "#34d399", "#38bdf8", "#22d3ee"].includes(node.color);
  return (
    <div
      role={onSelect ? "button" : undefined}
      tabIndex={onSelect ? 0 : undefined}
      onClick={onSelect}
      onKeyDown={(event) => {
        if (!onSelect) return;
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          onSelect();
        }
      }}
      className={cn(
        "absolute overflow-hidden rounded-lg border-2 bg-[#0d1420]/95 shadow-[0_10px_30px_-12px_rgba(0,0,0,0.85)]",
        onSelect &&
          "cursor-pointer transition-[filter] hover:brightness-110 focus:outline-none focus-visible:ring-2 focus-visible:ring-pink-300",
        selected && "ring-2 ring-pink-300 ring-offset-2 ring-offset-[#05080f]",
        node.bad && node.active && "animate-pulse shadow-[0_0_38px_rgba(244,63,94,0.38)]",
        node.bad && !node.active && "shadow-[0_0_18px_rgba(244,63,94,0.22)]",
      )}
      style={{
        left: node.x,
        top: node.y,
        width: node.width,
        height: node.height,
        borderColor: node.color,
      }}
      title={node.titleAttr}
    >
      <div
        className={cn(
          "flex h-[22px] items-center justify-between gap-2 px-2.5 text-[10.5px] font-semibold uppercase tracking-[0.08em]",
          lightHeader ? "text-slate-950" : "text-white",
        )}
        style={{ backgroundColor: node.color }}
      >
        <span className="truncate">{node.title}</span>
        {node.subtitle ? (
          <span className="max-w-[50%] shrink-0 truncate text-[9px] font-medium opacity-80">
            {node.subtitle}
          </span>
        ) : null}
      </div>
      <div className="space-y-[3px] px-2 py-1.5">
        {node.rows.map((row) => (
          <div
            key={row.label}
            className="relative flex items-center justify-between gap-2 overflow-hidden rounded px-1.5 py-[2px] text-[10px] leading-none"
          >
            {typeof row.pct === "number" ? (
              <span
                aria-hidden="true"
                className="absolute inset-y-0 left-0 rounded opacity-20"
                style={{
                  width: `${Math.max(0, Math.min(100, row.pct))}%`,
                  backgroundColor: row.bar ?? node.color,
                }}
              />
            ) : null}
            <span className="relative z-10 text-slate-400">{row.label}</span>
            <span className="relative z-10 truncate font-mono text-slate-100">{row.value}</span>
          </div>
        ))}
      </div>
    </div>
  );
}

function DetailField({
  label,
  value,
  title,
}: {
  label: string;
  value: React.ReactNode;
  title?: string;
}) {
  return (
    <div className="min-w-0">
      <p className="text-[10px] uppercase tracking-[0.08em] text-muted-foreground">{label}</p>
      <p className="mt-0.5 truncate font-mono text-[11.5px] text-slate-100" title={title}>
        {value}
      </p>
    </div>
  );
}

function RequestDetailPanel({
  selection,
  accounts,
  nowMs,
  onClose,
}: {
  selection: RequestSelection;
  accounts: Account[];
  nowMs: number;
  onClose: () => void;
}) {
  const accountId =
    selection.kind === "history"
      ? selection.item.account_id
      : selection.kind === "local"
        ? null
        : selection.detail.account_id;
  const account = accounts.find((entry) => entry.id === accountId);
  const route = account ? routeLabel(account) : "—";
  let routeDetail =
    account && account.proxy_mode !== "direct" && account.proxy_display
      ? `${route} · ${account.proxy_display}`
      : route;

  let requestId = 0;
  let titleText = "";
  let badgeText = "";
  let badgeTone = "border-cyan-400/30 bg-cyan-400/10 text-cyan-200";
  let model = "—";
  let clientName = "—";
  let accountName = "—";
  let provider = "—";
  let kind = "—";
  let started = "—";
  let duration = "—";
  let attempts = "—";
  let tokens = "—";
  let reason = "—";
  let error: string | null = null;

  if (selection.kind === "active") {
    const detail = selection.detail;
    requestId = detail.request_id;
    titleText = `Request #${detail.request_id}`;
    const attemptCount = detail.attempts ?? 1;
    badgeText = attemptCount > 1 ? `In flight · retry ${attemptCount}` : "In flight";
    badgeTone =
      attemptCount > 1
        ? "border-amber-400/30 bg-amber-400/10 text-amber-200"
        : "border-cyan-400/30 bg-cyan-400/10 text-cyan-200";
    model = detail.model || "—";
    clientName = detail.client || "local client";
    accountName = detail.account_name || account?.name || "—";
    provider = detail.provider || account?.provider || "—";
    kind = detail.kind || "—";
    started = formatRelative(detail.started_at, nowMs);
    duration = `${formatMs(detail.elapsed_ms)} running`;
    attempts = String(attemptCount);
  } else if (selection.kind === "queued") {
    const detail = selection.detail;
    requestId = detail.request_id;
    titleText = `Request #${detail.request_id}`;
    badgeText = "Waiting for capacity";
    badgeTone = "border-amber-400/30 bg-amber-400/10 text-amber-200";
    model = detail.model || "—";
    clientName = detail.client || "local client";
    accountName = detail.account_name || account?.name || "—";
    provider = detail.provider || account?.provider || "—";
    kind = detail.kind || "—";
    started = formatRelative(detail.started_at, nowMs);
    duration = `${formatMs(detail.waited_ms)} waited`;
    attempts = "—";
    reason = detail.reason || "waiting for capacity";
  } else if (selection.kind === "local") {
    const detail = selection.detail;
    requestId = detail.id;
    titleText = `Local request #${detail.id}`;
    badgeText = detail.stream ? "Local model · stream" : "Local model";
    badgeTone = "border-purple-400/30 bg-purple-400/10 text-purple-200";
    model = detail.model || "—";
    clientName = detail.client || "local client";
    accountName = "—";
    provider = "Local LLM";
    kind = "local";
    started = formatRelative(detail.started_at, nowMs);
    duration = `${formatMs(detail.elapsed_ms)} running`;
    attempts = "1";
    routeDetail = "Local gateway /local/v1";
  } else {
    const item = selection.item;
    requestId = item.id;
    titleText = `Request #${item.id}`;
    badgeText =
      item.status === 0
        ? "Network error"
        : item.success
          ? `HTTP ${item.status}`
          : `HTTP ${item.status} failed`;
    badgeTone = item.success
      ? "border-emerald-400/30 bg-emerald-400/10 text-emerald-200"
      : item.client_disconnected
        ? "border-amber-400/30 bg-amber-400/10 text-amber-200"
        : "border-rose-400/30 bg-rose-400/10 text-rose-200";
    model = item.model || "—";
    clientName = item.client || "local client";
    accountName = item.kind === "local" ? "—" : item.account_name || account?.name || "—";
    provider = item.provider || account?.provider || (item.kind === "local" ? "Local LLM" : "—");
    kind = item.kind || "—";
    started = formatRelative(item.timestamp, nowMs);
    duration = item.duration_ms !== null ? formatMs(item.duration_ms) : "—";
    attempts = `${item.attempts}${item.attempts > 1 ? " (retried)" : ""}`;
    tokens = `${formatNumber(item.total_tokens)} (${formatNumber(item.input_tokens)} in / ${formatNumber(item.output_tokens)} out)`;
    reason = "—";
    error = item.error;
    if (item.kind === "local") routeDetail = "Local gateway /local/v1";
  }

  return (
    <div className="border-t border-white/[0.06] bg-white/[0.02] p-4">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <p className="text-[12px] font-semibold text-slate-100">{titleText}</p>
            <span className={cn("rounded border px-1.5 py-0.5 font-mono text-[10px]", badgeTone)}>
              {badgeText}
            </span>
          </div>
          <p className="mt-1 text-[11px] text-muted-foreground">
            Request path, client app, account, route, attempts, and result. Request ID
            {requestId > 0 ? ` #${requestId}` : ""}.
          </p>
        </div>
        <button
          type="button"
          onClick={onClose}
          className="rounded p-1 text-muted-foreground transition-colors hover:bg-white/10 hover:text-white"
          aria-label="Close request details"
        >
          <X className="h-4 w-4" />
        </button>
      </div>
      <div className="mt-3 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <DetailField label="model" value={model} title={model} />
        <DetailField label="client" value={clientName} title={clientName} />
        <DetailField label="account" value={accountName} title={accountName} />
        <DetailField label="route" value={routeDetail} title={routeDetail} />
        <DetailField label="provider" value={provider} title={provider} />
        <DetailField label="kind" value={kind} title={kind} />
        <DetailField label="started" value={started} title={started} />
        <DetailField label="duration" value={duration} title={duration} />
        <DetailField label="attempts" value={attempts} title={attempts} />
        <DetailField label="tokens" value={tokens} title={tokens} />
        <DetailField label="wait reason" value={reason} title={reason} />
      </div>
      {error ? (
        <div className="mt-3 break-words rounded border border-rose-500/20 bg-rose-500/5 p-2 font-mono text-[11px] text-rose-200">
          {error}
        </div>
      ) : null}
    </div>
  );
}

const FLOW_PALETTE = ["#d6ff8a", "#ff7d9c", "#7fe3ff"] as const;
const FLOW_FAULT = "#ff3b30";
const FLOW_FAULT_PARTICLE = "#ffb020";
const FLOW_GROW_MS = 1100;

/** Sample a cubic Bezier at t (0..1) for x or y. */
function bezierAt(p0: number, p1: number, p2: number, p3: number, t: number): number {
  const u = 1 - t;
  return u * u * u * p0 + 3 * u * u * t * p1 + 3 * u * t * t * p2 + t * t * t * p3;
}

function FlowWires({
  edges,
  width,
  height,
  reducedMotion,
}: {
  edges: FlowEdge[];
  width: number;
  height: number;
  reducedMotion: boolean;
}) {
  const canvasRef = React.useRef<HTMLCanvasElement>(null);
  const bornRef = React.useRef(new Map<string, number>());

  React.useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    const dpr = typeof window !== "undefined" ? Math.max(1, window.devicePixelRatio || 1) : 1;
    canvas.width = Math.max(1, Math.round(width * dpr));
    canvas.height = Math.max(1, Math.round(height * dpr));
    canvas.style.width = `${width}px`;
    canvas.style.height = `${height}px`;

    const now = performance.now();
    const activeIds = new Set(edges.map((edge) => edge.id));
    for (const id of Array.from(bornRef.current.keys())) {
      if (!activeIds.has(id)) bornRef.current.delete(id);
    }
    edges.forEach((edge, index) => {
      if (!bornRef.current.has(edge.id)) bornRef.current.set(edge.id, now + index * 70);
    });

    const draw = (frameNow: number) => {
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, width, height);
      ctx.lineCap = "round";

      edges.forEach((edge, edgeIndex) => {
        const born = bornRef.current.get(edge.id) ?? now;
        const grow = reducedMotion ? 1 : Math.min(1, Math.max(0, (frameNow - born) / FLOW_GROW_MS));
        const isBad = edge.bad;
        const color = isBad ? FLOW_FAULT : edge.color || FLOW_PALETTE[edgeIndex % FLOW_PALETTE.length];
        const phase = edge.phase;

        if (!edge.active) {
          const dx = Math.max(90, (edge.x2 - edge.x1) * 0.5);
          ctx.beginPath();
          ctx.moveTo(edge.x1, edge.y1);
          ctx.bezierCurveTo(edge.x1 + dx, edge.y1, edge.x2 - dx, edge.y2, edge.x2, edge.y2);
          ctx.strokeStyle = isBad ? `${FLOW_FAULT}66` : `${color}55`;
          ctx.lineWidth = 1.4;
          ctx.shadowBlur = 0;
          ctx.setLineDash([]);
          ctx.stroke();
          return;
        }

        for (let lane = -1; lane <= 1; lane += 1) {
          const x1 = edge.x1;
          const y1 = edge.y1 + lane * 14;
          const x2 = edge.x2;
          const y2 = edge.y2 + lane * 14;
          const dx = Math.max(90, (x2 - x1) * 0.5);
          const main = lane === 0;

          ctx.beginPath();
          ctx.moveTo(x1, y1);
          ctx.bezierCurveTo(x1 + dx, y1, x2 - dx, y2, x2, y2);
          ctx.strokeStyle = isBad
            ? `${FLOW_FAULT}${main ? "ee" : "66"}`
            : `${color}${main ? "ee" : "44"}`;
          ctx.lineWidth = main ? 2.6 : 1.2;
          ctx.shadowBlur = main ? 10 : 0;
          ctx.shadowColor = color;
          ctx.setLineDash([grow * 2600, 3200]);
          ctx.stroke();
          ctx.setLineDash([]);
          ctx.shadowBlur = 0;

          if (grow < 1) continue;

          const u = reducedMotion
            ? 0.5
            : (((frameNow - born) / 2800 + phase + lane * 0.31 + 1) % 1 + 1) % 1;
          const jitter = isBad ? 18 : 0;
          const px = bezierAt(x1, x1 + dx, x2 - dx, x2, u) + (Math.random() - 0.5) * jitter;
          const py = bezierAt(y1, y1, y2, y2, u) + (Math.random() - 0.5) * jitter;

          ctx.beginPath();
          ctx.arc(px, py, main ? 4.6 : 2.4, 0, Math.PI * 2);
          ctx.fillStyle = isBad ? FLOW_FAULT_PARTICLE : color;
          ctx.shadowBlur = main ? 12 : 4;
          ctx.shadowColor = isBad ? FLOW_FAULT_PARTICLE : color;
          ctx.fill();
          ctx.shadowBlur = 0;
        }
      });
    };

    if (reducedMotion) {
      draw(now);
      return;
    }

    let frame = 0;
    const tick = (frameNow: number) => {
      draw(frameNow);
      frame = window.requestAnimationFrame(tick);
    };
    frame = window.requestAnimationFrame(tick);
    return () => window.cancelAnimationFrame(frame);
  }, [edges, height, reducedMotion, width]);

  return (
    <canvas
      ref={canvasRef}
      className="pointer-events-none absolute left-0 top-0"
      aria-hidden="true"
    />
  );
}

export function LiveFlowGraph({ state, nowMs }: { state: DashboardState; nowMs: number }) {
  const { monitoring, history } = useLiveFlowData();
  const reducedMotion = usePrefersReducedMotion();
  const wrapRef = React.useRef<HTMLDivElement>(null);
  const [wrapWidth, setWrapWidth] = React.useState(0);
  const [selected, setSelected] = React.useState<{
    nodeId: string;
    selection: RequestSelection;
  } | null>(null);
  const [zoom, setZoom] = React.useState(1);
  const [pan, setPan] = React.useState({ x: 0, y: 0 });
  const [dragging, setDragging] = React.useState(false);
  const dragRef = React.useRef<{
    pointerId: number;
    startX: number;
    startY: number;
    panX: number;
    panY: number;
    moved: boolean;
  } | null>(null);
  const suppressClickRef = React.useRef(false);

  React.useEffect(() => {
    const element = wrapRef.current;
    if (!element) return;
    const update = () => setWrapWidth(element.clientWidth);
    update();
    const observer = new ResizeObserver(update);
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  const activeAccounts = React.useMemo(
    () => (state.accounts ?? []).filter((account) => account.enabled && account.is_active),
    [state.accounts],
  );

  const monitoringById = React.useMemo(
    () => new Map((monitoring?.accounts ?? []).map((account) => [account.id, account] as const)),
    [monitoring],
  );

  const activeRequestRaw = React.useMemo(
    () =>
      (monitoring?.active_request_details ?? [])
        .slice()
        .sort((a, b) => a.started_at - b.started_at),
    [monitoring],
  );
  const activeRequestDetails = useCooldownList(activeRequestRaw, activeRequestKey, nowMs);

  const queuedRequestDetails = React.useMemo(
    () =>
      (monitoring?.queued_request_details ?? [])
        .slice()
        .sort((a, b) => a.queued_at - b.queued_at),
    [monitoring],
  );

  const localLlm = monitoring?.local_llm;
  const localActiveRaw = React.useMemo(
    () =>
      (localLlm?.active_request_details ?? [])
        .slice()
        .sort((a, b) => a.started_at - b.started_at),
    [localLlm],
  );
  const localActiveRequests = useCooldownList(localActiveRaw, localRequestKey, nowMs);

  const activeDetailsByAccount = React.useMemo(() => {
    const map = new Map<number, ActiveRequestDetail[]>();
    for (const detail of activeRequestDetails) {
      if (detail.account_id === null) continue;
      const list = map.get(detail.account_id) ?? [];
      list.push(detail);
      map.set(detail.account_id, list);
    }
    return map;
  }, [activeRequestDetails]);

  const queuedDetailsByAccount = React.useMemo(() => {
    const map = new Map<number, QueuedRequestDetail[]>();
    for (const detail of queuedRequestDetails) {
      if (detail.account_id === null) continue;
      const list = map.get(detail.account_id) ?? [];
      list.push(detail);
      map.set(detail.account_id, list);
    }
    return map;
  }, [queuedRequestDetails]);

  const activeUpstreamAccountIds = React.useMemo(() => {
    const set = new Set<number>();
    for (const detail of activeRequestDetails) {
      if (detail.account_id !== null) set.add(detail.account_id);
    }
    for (const [accountId, mon] of monitoringById.entries()) {
      if ((mon.active_requests ?? 0) > 0) set.add(accountId);
    }
    return set;
  }, [activeRequestDetails, monitoringById]);

  const recentClientNames = React.useMemo(() => {
    const seen = new Set<string>();
    const add = (value: string | undefined) => {
      const text = (value || "").trim();
      if (text) seen.add(text);
    };
    for (const detail of activeRequestDetails) add(detail.client);
    for (const detail of localActiveRequests) add(detail.client);
    for (const detail of queuedRequestDetails) add(detail.client);
    return Array.from(seen).slice(0, 8);
  }, [activeRequestDetails, localActiveRequests, queuedRequestDetails]);

  const localClientNames = React.useMemo(() => {
    const seen = new Set<string>();
    for (const client of localLlm?.clients ?? []) {
      if (client.name) seen.add(client.name);
    }
    for (const detail of localActiveRequests) {
      if (detail.client) seen.add(detail.client);
    }
    return Array.from(seen).slice(0, 8);
  }, [localLlm, localActiveRequests]);

  const accountVisuals = React.useMemo<AccountVisualNode[]>(() => {
    return activeAccounts.map((account, index) => {
      const mon = monitoringById.get(account.id);
      const visual = accountVisual(account, mon);
      const activeForAccount = activeDetailsByAccount.get(account.id) ?? [];
      const queuedForAccount = queuedDetailsByAccount.get(account.id) ?? [];
      const health = mon?.health;
      const hasHealth = Boolean(health && health.requests > 0);
      const activeIds = activeForAccount.map((detail) => `#${detail.request_id}`);
      const activeSummary =
        activeIds.length === 0
          ? ""
          : activeIds.length <= 2
            ? activeIds.join(" ")
            : `${activeIds.slice(0, 2).join(" ")} +${activeIds.length - 2}`;
      const queuedSummary = queuedForAccount.length > 0 ? `${queuedForAccount.length} wait` : "";
      const requestSummary = [activeSummary, queuedSummary].filter(Boolean).join(" · ") || "—";
      const retryCount = activeForAccount.filter((detail) => (detail.attempts ?? 1) > 1).length;
      const rateLabel = hasHealth
        ? `${formatNumber(health!.requests_per_minute, { maximumFractionDigits: 1 })}/m`
        : null;
      const statusValue = rateLabel ? `${visual.label} · ${rateLabel}` : visual.label;
      const healthLabel =
        hasHealth && health
          ? `${formatPercent(health.success_rate, 0)} ok · ${formatPercent(health.error_rate, 0)} err`
          : "—";
      const flowLabel =
        hasHealth && health
          ? `${formatTokens(health.tokens_per_minute)}/m · ${
              health.slow_latency_ms !== null ? formatMs(health.slow_latency_ms) : "—"
            }`
          : "—";
      const y = NODE_START_Y + index * ACCOUNT_SPACING;
      const node: GraphNodeSpec = {
        id: `account-${account.id}`,
        x: ACCOUNT_X,
        y,
        width: ACCOUNT_WIDTH,
        height: ACCOUNT_HEIGHT,
        title: accountTitle(account),
        subtitle: isLocalAccount(account) ? `Local · ${routeLabel(account)}` : routeLabel(account),
        color: visual.color,
        bad: visual.bad,
        active: activeUpstreamAccountIds.has(account.id),
        titleAttr:
          [
            routeLabel(account),
            account.proxy_display,
            isLocalAccount(account) ? `local server ${serverHost(account.base_url)}` : "",
            activeIds.length > 0 ? `active: ${activeIds.join(", ")}` : "",
            queuedForAccount.length > 0
              ? `queued: ${queuedForAccount
                  .map((detail) => `#${detail.request_id} (${detail.reason})`)
                  .join(", ")}`
              : "",
            retryCount > 0 ? `retrying: ${retryCount}` : "",
            hasHealth && health
              ? `5m health: ${formatPercent(health.success_rate, 0)} ok, ${formatPercent(
                  health.error_rate,
                  0,
                )} err, ${formatTokens(health.tokens_per_minute)} tok/m, slow ${
                  health.slow_latency_ms !== null ? formatMs(health.slow_latency_ms) : "—"
                }`
              : "",
            account.last_error ?? mon?.last_error,
          ]
            .filter(Boolean)
            .join(" · ") || undefined,
        rows: [
          { label: "status", value: statusValue },
          {
            label: "requests",
            value: requestSummary,
            pct: activeForAccount.length > 0 || queuedForAccount.length > 0 ? 100 : undefined,
            bar: queuedForAccount.length > 0 && activeForAccount.length === 0 ? "#fbbf24" : "#22d3ee",
          },
          {
            label: "health",
            value: healthLabel,
            pct:
              hasHealth && health?.success_rate !== null && health?.success_rate !== undefined
                ? health.success_rate
                : undefined,
            bar: visual.color,
          },
          {
            label: "flow",
            value: flowLabel,
          },
        ],
      };
      return { account, mon, visual, node, centerY: y + ACCOUNT_HEIGHT / 2 };
    });
  }, [activeAccounts, activeDetailsByAccount, queuedDetailsByAccount, monitoringById, activeUpstreamAccountIds]);

  const routeGroups = React.useMemo<RouteGroup[]>(() => {
    const map = new Map<
      string,
      {
        key: string;
        label: string;
        mode: ProxyMode;
        provider: string;
        color: string;
        accounts: AccountVisualNode[];
      }
    >();
    for (const entry of accountVisuals) {
      const { account } = entry;
      const label = routeLabel(account);
      const key = `${account.provider}|${account.proxy_mode}|${label}`;
      let group = map.get(key);
      if (!group) {
        group = {
          key,
          label,
          mode: account.proxy_mode,
          provider: account.provider,
          color: ROUTE_COLORS[account.proxy_mode] ?? "#64748b",
          accounts: [],
        };
        map.set(key, group);
      }
      group.accounts.push(entry);
    }

    const sorted = Array.from(map.values())
      .map((group) => {
        const average =
          group.accounts.reduce((sum, entry) => sum + entry.centerY, 0) /
          Math.max(1, group.accounts.length);
        return { group, y: average - ROUTE_HEIGHT / 2 };
      })
      .sort((a, b) => a.y - b.y);

    let previousBottom = Number.NEGATIVE_INFINITY;
    return sorted.map(({ group, y: preferredY }) => {
      const y = Math.max(NODE_START_Y, preferredY, previousBottom + 18);
      previousBottom = y + ROUTE_HEIGHT;
      const centerY = y + ROUTE_HEIGHT / 2;
      const hasError = group.accounts.some((entry) => entry.visual.bad);
      const hasRate = group.accounts.some((entry) => entry.visual.label === "Rate limited");
      const statusLabel = hasError ? "Error" : hasRate ? "Limited" : "Healthy";
      const statusColor = hasError ? "#fb7185" : hasRate ? "#fbbf24" : "#34d399";
      const health = aggregateAccountHealth(group.accounts);
      const healthLabel =
        health && health.requests > 0
          ? `${formatPercent(health.successRate, 0)} ok · ${formatPercent(health.errorRate, 0)} err`
          : "—";
      const rateLabel =
        health && health.requests > 0
          ? `${formatNumber(health.requestsPerMinute, { maximumFractionDigits: 1 })}/m · ${formatTokens(
              health.tokensPerMinute,
            )}/m · ${health.slowLatencyMs !== null ? formatMs(health.slowLatencyMs) : "—"}`
          : "—";
      const node: GraphNodeSpec = {
        id: `route-${group.key}`,
        x: ROUTE_X,
        y,
        width: ROUTE_WIDTH,
        height: ROUTE_HEIGHT,
        title: group.label,
        subtitle: group.provider,
        color: group.color,
        bad: hasError,
        active: group.accounts.some((entry) => activeUpstreamAccountIds.has(entry.account.id)),
        titleAttr:
          [
            group.label,
            statusLabel,
            health && health.requests > 0
              ? `5m health: ${formatPercent(health.successRate, 0)} ok, ${formatPercent(
                  health.errorRate,
                  0,
                )} err, ${formatNumber(health.requestsPerMinute, {
                  maximumFractionDigits: 1,
                })} req/m, ${formatTokens(health.tokensPerMinute)} tok/m, slow ${
                  health.slowLatencyMs !== null ? formatMs(health.slowLatencyMs) : "—"
                }`
              : "",
          ]
            .filter(Boolean)
            .join(" · ") || undefined,
        rows: [
          { label: "accounts", value: formatNumber(group.accounts.length) },
          {
            label: "status",
            value: statusLabel,
            pct: hasError ? 100 : hasRate ? 60 : 100,
            bar: statusColor,
          },
          {
            label: "health",
            value: healthLabel,
            pct: health?.successRate ?? undefined,
            bar: "#34d399",
          },
          {
            label: "rate",
            value: rateLabel,
          },
        ],
      };
      return {
        key: group.key,
        label: group.label,
        mode: group.mode,
        provider: group.provider,
        color: group.color,
        accounts: group.accounts,
        node,
        centerY,
      };
    });
  }, [accountVisuals, activeUpstreamAccountIds]);

  const accountsBottom = React.useMemo(() => {
    if (accountVisuals.length === 0) return NODE_START_Y;
    return NODE_START_Y + (accountVisuals.length - 1) * ACCOUNT_SPACING + ACCOUNT_HEIGHT;
  }, [accountVisuals.length]);

  const localModels = React.useMemo<LocalModelVisual[]>(() => {
    const models = (localLlm?.models ?? []).slice(0, MAX_LOCAL_MODELS);
    if (models.length === 0) return [];
    const startY = accountVisuals.length > 0 ? accountsBottom + 28 : NODE_START_Y;
    return models.map((model, index) => {
      const y = startY + index * LOCAL_MODEL_SPACING;
      const color = model.available ? "#a78bfa" : "#64748b";
      const active =
        model.active_requests > 0 ||
        localActiveRequests.some((detail) => detail.model === model.name);
      const node: GraphNodeSpec = {
        id: `local-model-${model.name}`,
        x: ACCOUNT_X,
        y,
        width: ACCOUNT_WIDTH,
        height: LOCAL_MODEL_HEIGHT,
        title: truncate(model.name, 24),
        subtitle: "Local model",
        color,
        bad: false,
        active,
        titleAttr: `${model.name} · ${model.available ? "available" : "unavailable"} · active ${
          model.active_requests
        } · 5m ${model.requests_5m} requests`,
        rows: [
          { label: "status", value: model.available ? "Available" : "Unavailable" },
          {
            label: "active",
            value: formatNumber(model.active_requests),
            pct: model.active_requests > 0 ? 100 : undefined,
            bar: "#a78bfa",
          },
          {
            label: "recent",
            value:
              model.requests_5m > 0
                ? `${formatNumber(model.requests_5m)}/5m · ${formatPercent(model.success_rate, 0)} ok`
                : "No requests",
          },
        ],
      };
      return { model, node, centerY: y + LOCAL_MODEL_HEIGHT / 2 };
    });
  }, [localLlm, accountVisuals.length, accountsBottom, localActiveRequests]);

  const localGatewayNode = React.useMemo<GraphNodeSpec | null>(() => {
    const hasLocalGateway =
      Boolean(localLlm) &&
      ((localLlm?.models ?? []).length > 0 ||
        (localLlm?.active_requests ?? 0) > 0 ||
        (localLlm?.clients ?? []).length > 0);
    if (!localLlm || !hasLocalGateway) return null;
    const center =
      localModels.length > 0
        ? localModels.reduce((sum, model) => sum + model.centerY, 0) / localModels.length
        : accountsBottom + 28;
    const height = 86;
    const y = Math.max(NODE_START_Y, center - height / 2);
    const clientsText =
      localClientNames.length > 0 ? truncate(localClientNames.slice(0, 2).join(", "), 20) : "—";
    const activeNow =
      localActiveRequests.length > 0 || (localLlm.active_requests ?? 0) > 0;
    return {
      id: "local-gateway",
      x: ROUTE_X,
      y,
      width: ROUTE_WIDTH,
      height,
      title: "Local gateway",
      subtitle: "/local/v1",
      color: "#c084fc",
      active: activeNow,
      rows: [
        {
          label: "active",
          value: `${formatNumber(localLlm.active_requests)} live`,
          pct: localLlm.active_requests > 0 ? 100 : undefined,
          bar: "#c084fc",
        },
        { label: "models", value: formatNumber(localLlm.models.length) },
        { label: "clients", value: clientsText },
      ],
      titleAttr:
        localClientNames.length > 0
          ? `Local gateway /local/v1 · clients: ${localClientNames.join(", ")}`
          : "Local gateway /local/v1",
    };
  }, [localLlm, localModels, localClientNames, accountsBottom, localActiveRequests]);

  const activeRequestNodes = React.useMemo<RequestVisualNode[]>(() => {
    const slots = activeRequestDetails.slice(0, MAX_REQUEST_NODES);
    return slots.map((detail, index) => {
      const attemptCount = detail.attempts ?? 1;
      const retrying = attemptCount > 1;
      const color = retrying ? "#fbbf24" : "#22d3ee";
      const client = detail.client || "local client";
      const node: GraphNodeSpec = {
        id: `live-${detail.request_id}`,
        x: REQUEST_X,
        y: NODE_START_Y + index * REQUEST_SPACING,
        width: REQUEST_WIDTH,
        height: REQUEST_HEIGHT,
        title: `${retrying ? "RETRY" : "LIVE"} #${detail.request_id}`,
        subtitle: truncate(client, 16),
        color,
        active: true,
        titleAttr: `${detail.model} · client ${client} · running ${formatMs(detail.elapsed_ms)} · attempt ${attemptCount}`,
        rows: [
          { label: "model", value: truncate(detail.model, 24) },
          {
            label: "running",
            value: `${formatMs(detail.elapsed_ms)}${retrying ? ` · try ${attemptCount}` : ""}`,
          },
        ],
      };
      return {
        node,
        edgeId: `live-${detail.request_id}`,
        bad: false,
        selection: { kind: "active", detail },
      };
    });
  }, [activeRequestDetails]);

  const localActiveRequestNodes = React.useMemo<RequestVisualNode[]>(() => {
    const offset = activeRequestNodes.length;
    const slots = localActiveRequests.slice(0, Math.max(0, MAX_REQUEST_NODES - offset));
    return slots.map((detail, index) => {
      const client = detail.client || "local client";
      const node: GraphNodeSpec = {
        id: `local-${detail.id}`,
        x: REQUEST_X,
        y: NODE_START_Y + (offset + index) * REQUEST_SPACING,
        width: REQUEST_WIDTH,
        height: REQUEST_HEIGHT,
        title: `LOCAL #${detail.id}`,
        subtitle: truncate(client, 16),
        color: "#c084fc",
        active: true,
        titleAttr: `${detail.model} · client ${client} · local ${formatMs(detail.elapsed_ms)}`,
        rows: [
          { label: "model", value: truncate(detail.model, 24) },
          { label: "local", value: `${formatMs(detail.elapsed_ms)}${detail.stream ? " · stream" : ""}` },
        ],
      };
      return {
        node,
        edgeId: `local-${detail.id}`,
        bad: false,
        selection: { kind: "local", detail },
      };
    });
  }, [localActiveRequests, activeRequestNodes.length]);

  const queuedRequestNodes = React.useMemo<RequestVisualNode[]>(() => {
    const offset = activeRequestNodes.length + localActiveRequestNodes.length;
    const slots = queuedRequestDetails.slice(0, Math.max(0, MAX_REQUEST_NODES - offset));
    return slots.map((detail, index) => {
      const client = detail.client || "local client";
      const node: GraphNodeSpec = {
        id: `queued-${detail.request_id}`,
        x: REQUEST_X,
        y: NODE_START_Y + (offset + index) * REQUEST_SPACING,
        width: REQUEST_WIDTH,
        height: REQUEST_HEIGHT,
        title: `WAIT #${detail.request_id}`,
        subtitle: truncate(client, 16),
        color: "#fbbf24",
        active: true,
        titleAttr: `${detail.model} · client ${client} · waiting ${formatMs(detail.waited_ms)} · ${detail.reason}`,
        rows: [
          { label: "model", value: truncate(detail.model, 24) },
          {
            label: "wait",
            value: `${formatMs(detail.waited_ms)} · ${truncate(detail.reason, 14)}`,
          },
        ],
      };
      return {
        node,
        edgeId: `queued-${detail.request_id}`,
        bad: false,
        selection: { kind: "queued", detail },
      };
    });
  }, [queuedRequestDetails, activeRequestNodes.length, localActiveRequestNodes.length]);

  const requestNodes = React.useMemo(
    () => [...activeRequestNodes, ...localActiveRequestNodes, ...queuedRequestNodes],
    [activeRequestNodes, localActiveRequestNodes, queuedRequestNodes],
  );

  const connections = localLlm?.connections;
  const directAppNodes = React.useMemo<DirectAppVisual[]>(() => {
    if (!connections) return [];
    const apps: { name: string; count: number }[] = [];
    for (const app of connections.other_apps) {
      if (app.count > 0) apps.push({ name: app.name, count: app.count });
    }
    if (connections.remote_count > 0) {
      apps.push({ name: "remote device", count: connections.remote_count });
    }
    if (connections.unknown_count > 0) {
      apps.push({ name: "unknown app", count: connections.unknown_count });
    }
    if (apps.length === 0) return [];
    const baseY =
      NODE_START_Y +
      requestNodes.length * REQUEST_SPACING +
      (requestNodes.length > 0 ? 18 : 0);
    return apps.slice(0, 4).map((app, index) => {
      const y = baseY + index * REQUEST_SPACING;
      const node: GraphNodeSpec = {
        id: `direct-app-${app.name}`,
        x: REQUEST_X,
        y,
        width: REQUEST_WIDTH,
        height: REQUEST_HEIGHT,
        title: `APP ${truncate(app.name, 17)}`,
        subtitle: "Direct",
        color: "#fbbf24",
        bad: false,
        active: app.count > 0,
        titleAttr: `Direct Ollama connection from ${app.name} (not through TokenRouter)`,
        rows: [
          { label: "direct", value: `${formatNumber(app.count)} live`, pct: 100, bar: "#fbbf24" },
          { label: "path", value: "not via TR" },
        ],
      };
      return { name: app.name, count: app.count, node, centerY: y + REQUEST_HEIGHT / 2 };
    });
  }, [connections, requestNodes.length]);

  const tokenRouterNode = React.useMemo<GraphNodeSpec>(() => {
    const centers: number[] = [];
    for (const route of routeGroups) centers.push(route.centerY);
    if (localGatewayNode) centers.push(localGatewayNode.y + localGatewayNode.height / 2);
    const preferredCenter =
      centers.length > 0
        ? centers.reduce((sum, value) => sum + value, 0) / centers.length
        : NODE_START_Y + TOKENROUTER_HEIGHT / 2;
    const y = Math.max(NODE_START_Y, preferredCenter - TOKENROUTER_HEIGHT / 2);
    const clientPreview =
      recentClientNames.length > 0 ? truncate(recentClientNames.slice(0, 2).join(", "), 22) : "—";
    return {
      id: "tokenrouter",
      x: TOKENROUTER_X,
      y,
      width: TOKENROUTER_WIDTH,
      height: TOKENROUTER_HEIGHT,
      title: "TokenRouter",
      subtitle: "gateway",
      color: "#f472b6",
      active:
        activeRequestDetails.length > 0 ||
        localActiveRequests.length > 0 ||
        queuedRequestDetails.length > 0,
      rows: [
        {
          label: "/v1",
          value: `${formatNumber(activeRequestDetails.length)} live · ${formatNumber(
            queuedRequestDetails.length,
          )} wait`,
          pct: activeRequestDetails.length > 0 ? 100 : undefined,
          bar: "#22d3ee",
        },
        {
          label: "/local",
          value: `${formatNumber(localActiveRequests.length)} live`,
          pct: localActiveRequests.length > 0 ? 100 : undefined,
          bar: "#c084fc",
        },
        { label: "clients", value: clientPreview },
      ],
      titleAttr:
        recentClientNames.length > 0
          ? `TokenRouter clients: ${recentClientNames.join(", ")}`
          : "TokenRouter gateway",
    };
  }, [routeGroups, localGatewayNode, recentClientNames, activeRequestDetails.length, localActiveRequests.length, queuedRequestDetails.length]);

  const localAccounts = React.useMemo(
    () => activeAccounts.filter((account) => isLocalAccount(account)),
    [activeAccounts],
  );

  const hasLocalServer =
    localAccounts.length > 0 ||
    localModels.length > 0 ||
    localActiveRequests.length > 0 ||
    (connections?.total ?? 0) > 0;

  const serverNodes = React.useMemo<ServerVisualNode[]>(() => {
    const entries: {
      key: string;
      title: string;
      subtitle: string;
      provider: string;
      isLocal: boolean;
      centerY: number;
      node: GraphNodeSpec;
    }[] = [];

    const providerMap = new Map<string, AccountVisualNode[]>();
    for (const entry of accountVisuals) {
      if (isLocalAccount(entry.account)) continue;
      const list = providerMap.get(entry.account.provider) ?? [];
      list.push(entry);
      providerMap.set(entry.account.provider, list);
    }
    for (const [provider, accounts] of providerMap.entries()) {
      const centerY =
        accounts.reduce((sum, entry) => sum + entry.centerY, 0) / Math.max(1, accounts.length);
      const hostNames: string[] = [];
      for (const entry of accounts) {
        const host = serverHost(entry.account.base_url || "");
        if (!hostNames.includes(host)) hostNames.push(host);
      }
      const health = aggregateAccountHealth(accounts);
      const activeCount = accounts.reduce(
        (sum, entry) => sum + (entry.mon?.active_requests ?? 0),
        0,
      );
      const hostLabel =
        hostNames.length === 0
          ? "—"
          : hostNames.length === 1
            ? hostNames[0]
            : `${hostNames[0]} +${hostNames.length - 1}`;
      const activeNow = accounts.some((entry) => activeUpstreamAccountIds.has(entry.account.id));
      entries.push({
        key: `provider:${provider}`,
        title: provider,
        subtitle: "server",
        provider,
        isLocal: false,
        centerY,
        node: {
          id: `server-provider-${provider}`,
          x: SERVER_X,
          y: 0,
          width: SERVER_WIDTH,
          height: SERVER_HEIGHT,
          title: truncate(provider, 18),
          subtitle: "server",
          color: "#34d399",
          active: activeNow,
          rows: [
            { label: "host", value: truncate(hostLabel, 20) },
            { label: "accounts", value: formatNumber(accounts.length) },
            {
              label: "active",
              value: formatNumber(activeCount),
              pct: activeCount > 0 ? 100 : undefined,
              bar: "#34d399",
            },
            {
              label: "health",
              value:
                health && health.requests > 0
                  ? `${formatPercent(health.successRate, 0)} ok · ${formatPercent(health.errorRate, 0)} err`
                  : "—",
            },
          ],
          titleAttr: `${provider} server · ${hostNames.join(", ") || "unknown host"}`,
        },
      });
    }

    if (hasLocalServer) {
      const sources: number[] = [];
      for (const entry of accountVisuals) {
        if (isLocalAccount(entry.account)) sources.push(entry.centerY);
      }
      for (const model of localModels) sources.push(model.centerY);
      for (const app of directAppNodes) sources.push(app.centerY);
      const centerY =
        sources.length > 0
          ? sources.reduce((sum, value) => sum + value, 0) / sources.length
          : NODE_START_Y + SERVER_HEIGHT / 2;
      const ollamaUrl =
        localLlm?.ollama_url ||
        localAccounts[0]?.base_url ||
        "http://127.0.0.1:11434";
      const hostLabel = serverHost(ollamaUrl);
      const otherCount = (connections?.other_count ?? 0) + (connections?.remote_count ?? 0);
      const otherNames = (connections?.other_apps ?? []).map((app) => app.name);
      if ((connections?.remote_count ?? 0) > 0) otherNames.push("remote device");
      if ((connections?.unknown_count ?? 0) > 0) otherNames.push("unknown app");
      const localActiveNow =
        accountVisuals.some(
          (entry) => isLocalAccount(entry.account) && activeUpstreamAccountIds.has(entry.account.id),
        ) ||
        localModels.some((model) => model.node.active) ||
        directAppNodes.length > 0;
      entries.push({
        key: "local",
        title: "Ollama",
        subtitle: "local server",
        provider: "Ollama",
        isLocal: true,
        centerY,
        node: {
          id: "server-local-ollama",
          x: SERVER_X,
          y: 0,
          width: SERVER_WIDTH,
          height: SERVER_HEIGHT,
          title: "Ollama",
          subtitle: "local server",
          color: "#2dd4bf",
          active: localActiveNow,
          rows: [
            { label: "host", value: truncate(hostLabel, 20) },
            {
              label: "live",
              value: connections?.available ? `${formatNumber(connections.total)} links` : "—",
            },
            {
              label: "via TR",
              value: connections?.available ? formatNumber(connections.via_token_router) : "—",
              pct: connections?.via_token_router ? 100 : undefined,
              bar: "#2dd4bf",
            },
            {
              label: "other",
              value: connections?.available ? formatNumber(otherCount) : "—",
              pct: otherCount > 0 ? 100 : undefined,
              bar: "#fbbf24",
            },
          ],
          titleAttr:
            otherNames.length > 0
              ? `Ollama at ${hostLabel} · other apps: ${otherNames.join(", ")}`
              : `Ollama at ${hostLabel}`,
        },
      });
    }

    const sorted = entries.sort((a, b) => a.centerY - b.centerY);
    let previousBottom = Number.NEGATIVE_INFINITY;
    return sorted.map((entry) => {
      const y = Math.max(
        NODE_START_Y,
        entry.centerY - SERVER_HEIGHT / 2,
        previousBottom + 18,
      );
      previousBottom = y + SERVER_HEIGHT;
      const node: GraphNodeSpec = { ...entry.node, y };
      return {
        key: entry.key,
        title: entry.title,
        provider: entry.provider,
        isLocal: entry.isLocal,
        node,
        centerY: y + SERVER_HEIGHT / 2,
      };
    });
  }, [
    accountVisuals,
    localModels,
    directAppNodes,
    hasLocalServer,
    localLlm,
    localAccounts,
    connections,
    activeUpstreamAccountIds,
  ]);

  const serverByKey = React.useMemo(() => {
    const map = new Map<string, ServerVisualNode>();
    for (const server of serverNodes) map.set(server.key, server);
    return map;
  }, [serverNodes]);

  const worldHeight = React.useMemo(() => {
    let bottom = 300;
    for (const request of requestNodes) bottom = Math.max(bottom, request.node.y + request.node.height);
    for (const app of directAppNodes) bottom = Math.max(bottom, app.node.y + app.node.height);
    for (const entry of accountVisuals) bottom = Math.max(bottom, entry.node.y + entry.node.height);
    for (const route of routeGroups) bottom = Math.max(bottom, route.node.y + route.node.height);
    bottom = Math.max(bottom, tokenRouterNode.y + tokenRouterNode.height);
    if (localGatewayNode) bottom = Math.max(bottom, localGatewayNode.y + localGatewayNode.height);
    for (const model of localModels) bottom = Math.max(bottom, model.node.y + model.node.height);
    for (const server of serverNodes) bottom = Math.max(bottom, server.node.y + server.node.height);
    return bottom + 30;
  }, [
    requestNodes,
    directAppNodes,
    accountVisuals,
    routeGroups,
    tokenRouterNode,
    localGatewayNode,
    localModels,
    serverNodes,
  ]);

  const edges = React.useMemo<FlowEdge[]>(() => {
    const list: FlowEdge[] = [];
    let phaseIndex = 0;
    const addEdge = (
      id: string,
      x1: number,
      y1: number,
      x2: number,
      y2: number,
      color: string,
      bad: boolean,
      active: boolean,
    ) => {
      list.push({ id, x1, y1, x2, y2, color, bad, active, phase: (phaseIndex * 0.17) % 1 });
      phaseIndex += 1;
    };
    const localActiveNow =
      localActiveRequests.length > 0 || (localLlm?.active_requests ?? 0) > 0;
    const modelActive = (name: string, activeCount: number) =>
      activeCount > 0 || localActiveRequests.some((detail) => detail.model === name);

    for (const request of requestNodes) {
      addEdge(
        request.edgeId,
        REQUEST_X + REQUEST_WIDTH,
        request.node.y + REQUEST_HEIGHT / 2,
        TOKENROUTER_X,
        tokenRouterNode.y + TOKENROUTER_HEIGHT / 2,
        request.node.color,
        request.bad,
        true,
      );
    }

    for (const route of routeGroups) {
      addEdge(
        `tr-route-${route.key}`,
        TOKENROUTER_X + TOKENROUTER_WIDTH,
        tokenRouterNode.y + TOKENROUTER_HEIGHT / 2,
        ROUTE_X,
        route.node.y + ROUTE_HEIGHT / 2,
        route.color,
        route.accounts.some((entry) => entry.visual.bad),
        route.accounts.some((entry) => activeUpstreamAccountIds.has(entry.account.id)),
      );
    }

    if (localGatewayNode) {
      addEdge(
        "tr-local-gateway",
        TOKENROUTER_X + TOKENROUTER_WIDTH,
        tokenRouterNode.y + TOKENROUTER_HEIGHT / 2,
        ROUTE_X,
        localGatewayNode.y + localGatewayNode.height / 2,
        "#c084fc",
        false,
        localActiveNow,
      );
    }

    for (const route of routeGroups) {
      for (const account of route.accounts) {
        addEdge(
          `route-account-${account.account.id}`,
          ROUTE_X + ROUTE_WIDTH,
          route.node.y + ROUTE_HEIGHT / 2,
          ACCOUNT_X,
          account.node.y + ACCOUNT_HEIGHT / 2,
          account.visual.color,
          account.visual.bad,
          activeUpstreamAccountIds.has(account.account.id),
        );
      }
    }

    if (localGatewayNode) {
      for (const model of localModels) {
        addEdge(
          `local-gateway-model-${model.model.name}`,
          ROUTE_X + ROUTE_WIDTH,
          localGatewayNode.y + localGatewayNode.height / 2,
          ACCOUNT_X,
          model.node.y + LOCAL_MODEL_HEIGHT / 2,
          model.node.color,
          false,
          modelActive(model.model.name, model.model.active_requests),
        );
      }
    }

    for (const account of accountVisuals) {
      const serverKey = isLocalAccount(account.account)
        ? "local"
        : `provider:${account.account.provider}`;
      const server = serverByKey.get(serverKey);
      if (!server) continue;
      addEdge(
        `account-server-${account.account.id}`,
        ACCOUNT_X + ACCOUNT_WIDTH,
        account.node.y + ACCOUNT_HEIGHT / 2,
        SERVER_X,
        server.node.y + SERVER_HEIGHT / 2,
        account.visual.color,
        account.visual.bad,
        activeUpstreamAccountIds.has(account.account.id),
      );
    }

    const localServer = serverByKey.get("local");
    if (localServer) {
      for (const model of localModels) {
        addEdge(
          `model-server-${model.model.name}`,
          ACCOUNT_X + ACCOUNT_WIDTH,
          model.node.y + LOCAL_MODEL_HEIGHT / 2,
          SERVER_X,
          localServer.node.y + SERVER_HEIGHT / 2,
          model.node.color,
          false,
          modelActive(model.model.name, model.model.active_requests),
        );
      }
      for (const app of directAppNodes) {
        addEdge(
          `app-server-${app.name}`,
          REQUEST_X + REQUEST_WIDTH,
          app.node.y + REQUEST_HEIGHT / 2,
          SERVER_X,
          localServer.node.y + SERVER_HEIGHT / 2,
          "#fbbf24",
          false,
          app.count > 0,
        );
      }
    }

    return list;
  }, [
    requestNodes,
    tokenRouterNode,
    routeGroups,
    localGatewayNode,
    localModels,
    accountVisuals,
    serverByKey,
    directAppNodes,
    activeUpstreamAccountIds,
    localActiveRequests,
    localLlm,
  ]);

  const errorLines = React.useMemo(() => {
    const lines: {
      id: string;
      text: string;
      time: number | null;
      tone: "danger" | "warning";
    }[] = [];
    for (const item of history) {
      if (!item.success) {
        const source = item.kind === "local" ? "Local LLM" : item.account_name ?? "—";
        lines.push({
          id: `req-${item.id}`,
          text: `${source} · ${item.status === 0 ? "network" : `HTTP ${item.status}`} · ${truncate(item.error ?? "Request failed", 56)}`,
          time: item.timestamp,
          tone: item.client_disconnected ? "warning" : "danger",
        });
        if (lines.length >= 5) break;
      }
    }
    for (const entry of accountVisuals) {
      if (entry.visual.bad && lines.length < 5) {
        lines.push({
          id: `acct-${entry.account.id}`,
          text: `${accountTitle(entry.account)} · ${truncate(entry.account.last_error ?? entry.visual.label, 64)}`,
          time: entry.account.last_error_at,
          tone: "danger",
        });
      }
    }
    return lines;
  }, [history, accountVisuals]);

  const baseScale = wrapWidth > 0 ? wrapWidth / WORLD_WIDTH : 1;
  const scale = Math.max(0.35, Math.min(2.6, baseScale * zoom));
  const contentWidth = WORLD_WIDTH * scale;
  const contentHeight = worldHeight * scale;
  const viewportHeight = Math.max(320, worldHeight * baseScale);
  const panMarginX = Math.max(180, wrapWidth * 0.35);
  const panMarginY = Math.max(140, viewportHeight * 0.35);
  const minPanX = Math.min(0, wrapWidth - contentWidth) - panMarginX;
  const maxPanX = panMarginX;
  const minPanY = Math.min(0, viewportHeight - contentHeight) - panMarginY;
  const maxPanY = panMarginY;

  React.useEffect(() => {
    setPan((previous) => {
      const x = Math.min(maxPanX, Math.max(minPanX, previous.x));
      const y = Math.min(maxPanY, Math.max(minPanY, previous.y));
      return x === previous.x && y === previous.y ? previous : { x, y };
    });
  }, [minPanX, maxPanX, minPanY, maxPanY]);

  const handlePointerDown = (event: React.PointerEvent<HTMLDivElement>) => {
    if (event.button !== 0 || event.pointerType === "touch") return;
    suppressClickRef.current = false;
    dragRef.current = {
      pointerId: event.pointerId,
      startX: event.clientX,
      startY: event.clientY,
      panX: pan.x,
      panY: pan.y,
      moved: false,
    };
  };

  const handlePointerMove = (event: React.PointerEvent<HTMLDivElement>) => {
    const drag = dragRef.current;
    if (!drag || drag.pointerId !== event.pointerId) return;
    const dx = event.clientX - drag.startX;
    const dy = event.clientY - drag.startY;
    if (!drag.moved && Math.hypot(dx, dy) < 4) return;
    if (!drag.moved) {
      drag.moved = true;
      event.currentTarget.setPointerCapture(event.pointerId);
    }
    if (!dragging) setDragging(true);
    setPan({
      x: Math.min(maxPanX, Math.max(minPanX, drag.panX + dx)),
      y: Math.min(maxPanY, Math.max(minPanY, drag.panY + dy)),
    });
  };

  const finishDrag = (event: React.PointerEvent<HTMLDivElement>) => {
    const drag = dragRef.current;
    if (!drag || drag.pointerId !== event.pointerId) return;
    dragRef.current = null;
    setDragging(false);
    if (drag.moved) suppressClickRef.current = true;
    if (event.currentTarget.hasPointerCapture(event.pointerId)) {
      event.currentTarget.releasePointerCapture(event.pointerId);
    }
  };

  const handleClickCapture = (event: React.MouseEvent<HTMLDivElement>) => {
    if (!suppressClickRef.current) return;
    suppressClickRef.current = false;
    event.preventDefault();
    event.stopPropagation();
  };

  return (
    <Card className="overflow-hidden">
      <CardHeader className="flex flex-col gap-3 border-b border-white/[0.06] pb-4 sm:flex-row sm:items-center sm:justify-between">
        <div className="min-w-0">
          <CardTitle className="flex items-center gap-2 text-[13px]">
            <Activity className="h-4 w-4 text-pink-300" />
            Live account flow
          </CardTitle>
          <p className="mt-1 text-[11.5px] text-muted-foreground">
            Requests go to TokenRouter, then to a route and account, or to the local gateway and a
            local model, and finally to the server. Direct Ollama clients bypass TokenRouter. Click
            a request node to inspect it. Hold left click and drag to move the graph.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2 text-[11px] text-muted-foreground">
          <Badge variant="default" className="gap-1.5">
            <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-emerald-400" />
            Live
          </Badge>
          <span>Active {formatNumber(Math.max(state.queue.active, activeRequestDetails.length))}</span>
          <span>Queued {formatNumber(state.queue.queued)}</span>
          <span>
            Local {formatNumber(Math.max(localLlm?.active_requests ?? 0, localActiveRequests.length))}
          </span>
          <span>RPM {formatNumber(state.stats.current_rpm)}</span>
          <span>
            Success{" "}
            {state.stats.success_rate === null
              ? "—"
              : formatPercent(state.stats.success_rate, 1)}
          </span>
          <div className="flex items-center gap-1 rounded-md border border-white/10 bg-white/[0.03] px-1 py-0.5 text-slate-200">
            <button
              type="button"
              onClick={() => setZoom((value) => Math.max(0.5, value / 1.2))}
              className="rounded p-1 transition-colors hover:bg-white/10"
              aria-label="Zoom out"
              title="Zoom out"
            >
              <Minus className="h-3.5 w-3.5" />
            </button>
            <span className="min-w-[38px] text-center font-mono text-[10.5px]">
              {Math.round(scale * 100)}%
            </span>
            <button
              type="button"
              onClick={() => setZoom((value) => Math.min(2.5, value * 1.2))}
              className="rounded p-1 transition-colors hover:bg-white/10"
              aria-label="Zoom in"
              title="Zoom in"
            >
              <Plus className="h-3.5 w-3.5" />
            </button>
            <button
              type="button"
              onClick={() => {
                setZoom(1);
                setPan({ x: 0, y: 0 });
              }}
              className="rounded p-1 transition-colors hover:bg-white/10"
              aria-label="Fit graph to width"
              title="Fit to width"
            >
              <RotateCcw className="h-3.5 w-3.5" />
            </button>
          </div>
        </div>
      </CardHeader>
      <CardContent className="p-0">
        {activeAccounts.length === 0 &&
        localModels.length === 0 &&
        localActiveRequests.length === 0 &&
        (connections?.total ?? 0) === 0 ? (
          <div className="p-6 text-sm text-muted-foreground">
            No active accounts or local LLMs. Add an account, start Ollama, or start the local AI
            setup to see live flow.
          </div>
        ) : (
          <>
            <div
              ref={wrapRef}
              className={cn(
                "relative w-full overflow-hidden bg-grid",
                dragging ? "cursor-grabbing select-none" : "cursor-grab",
              )}
              style={{ height: viewportHeight }}
              onPointerDown={handlePointerDown}
              onPointerMove={handlePointerMove}
              onPointerUp={finishDrag}
              onPointerCancel={finishDrag}
              onClickCapture={handleClickCapture}
            >
              <div
                className="relative origin-top-left will-change-transform"
                style={{
                  width: contentWidth,
                  height: contentHeight,
                  transform: `translate3d(${pan.x}px, ${pan.y}px, 0)`,
                }}
              >
                <div
                  className="absolute left-0 top-0 origin-top-left"
                  style={{
                    width: WORLD_WIDTH,
                    height: worldHeight,
                    transform: `scale(${scale})`,
                  }}
                >
                  <FlowWires
                    edges={edges}
                    width={WORLD_WIDTH}
                    height={worldHeight}
                    reducedMotion={reducedMotion}
                  />
                  {directAppNodes.map(({ node }) => (
                    <GraphNode key={node.id} node={node} />
                  ))}
                  {requestNodes.map(({ node, selection }) => (
                    <GraphNode
                      key={node.id}
                      node={node}
                      selected={selected?.nodeId === node.id}
                      onSelect={() => setSelected({ nodeId: node.id, selection })}
                    />
                  ))}
                  <GraphNode node={tokenRouterNode} />
                  {routeGroups.map(({ node }) => (
                    <GraphNode key={node.id} node={node} />
                  ))}
                  {localGatewayNode ? <GraphNode node={localGatewayNode} /> : null}
                  {accountVisuals.map(({ node }) => (
                    <GraphNode key={node.id} node={node} />
                  ))}
                  {localModels.map(({ node }) => (
                    <GraphNode key={node.id} node={node} />
                  ))}
                  {serverNodes.map(({ node }) => (
                    <GraphNode key={node.id} node={node} />
                  ))}
                </div>
              </div>
            </div>

            {selected ? (
              <RequestDetailPanel
                selection={selected.selection}
                accounts={state.accounts ?? []}
                nowMs={nowMs}
                onClose={() => setSelected(null)}
              />
            ) : null}

            <div className="grid gap-0 border-t border-white/[0.06] md:grid-cols-3">
              <div className="border-b border-white/[0.06] p-3 md:border-b-0 md:border-r">
                <p className="section-label flex items-center gap-1.5">
                  <Zap className="h-3.5 w-3.5" />
                  Live requests
                </p>
                <div className="mt-2 space-y-1 font-mono text-[11px]">
                  {activeRequestDetails.length === 0 &&
                  localActiveRequests.length === 0 &&
                  queuedRequestDetails.length === 0 ? (
                    <p className="text-muted-foreground">Waiting for live requests.</p>
                  ) : (
                    <>
                      {activeRequestDetails.slice(0, 5).map((detail) => (
                        <div
                          key={`active-${detail.request_id}`}
                          className="flex items-center justify-between gap-2"
                        >
                          <span className="truncate text-cyan-200" title={detail.model}>
                            #{detail.request_id} → {detail.account_name || "—"}
                          </span>
                          <span className="shrink-0 text-cyan-300">
                            running {formatMs(detail.elapsed_ms)}
                            {(detail.attempts ?? 1) > 1 ? ` · try ${detail.attempts}` : ""}
                          </span>
                        </div>
                      ))}
                      {localActiveRequests
                        .slice(0, Math.max(0, 5 - activeRequestDetails.length))
                        .map((detail) => (
                          <div
                            key={`local-${detail.id}`}
                            className="flex items-center justify-between gap-2"
                          >
                            <span className="truncate text-purple-200" title={detail.model}>
                              LOCAL #{detail.id} → {detail.model}
                            </span>
                            <span className="shrink-0 text-purple-300">
                              running {formatMs(detail.elapsed_ms)}
                            </span>
                          </div>
                        ))}
                      {queuedRequestDetails
                        .slice(
                          0,
                          Math.max(0, 5 - activeRequestDetails.length - localActiveRequests.length),
                        )
                        .map((detail) => (
                          <div
                            key={`queued-${detail.request_id}`}
                            className="flex items-center justify-between gap-2"
                          >
                            <span
                              className="truncate text-amber-200"
                              title={`${detail.model} · ${detail.reason}`}
                            >
                              #{detail.request_id} → {detail.account_name || "—"} · wait
                            </span>
                            <span className="shrink-0 text-amber-300">
                              {formatMs(detail.waited_ms)}
                            </span>
                          </div>
                        ))}
                    </>
                  )}
                </div>
              </div>

              <div className="border-b border-white/[0.06] p-3 md:border-b-0 md:border-r">
                <p className="section-label flex items-center gap-1.5">
                  <Server className="h-3.5 w-3.5" />
                  Routes and local models
                </p>
                <div className="mt-2 space-y-1 font-mono text-[11px]">
                  {routeGroups.map((route) => (
                    <div key={route.key} className="flex items-center justify-between gap-2">
                      <span className="truncate text-slate-300" title={route.label}>
                        {route.label}
                      </span>
                      <span className="shrink-0 text-muted-foreground">
                        {route.accounts.length} acct{route.accounts.length === 1 ? "" : "s"}
                      </span>
                    </div>
                  ))}
                  {localModels.map(({ model }) => (
                    <div
                      key={model.name}
                      className="flex items-center justify-between gap-2"
                    >
                      <span className="truncate text-purple-200" title={model.name}>
                        <Cpu className="mr-1 inline h-3 w-3" />
                        {model.name}
                      </span>
                      <span className="shrink-0 text-muted-foreground">
                        {model.active_requests} live
                      </span>
                    </div>
                  ))}
                  {routeGroups.length === 0 && localModels.length === 0 ? (
                    <p className="text-muted-foreground">No routes or local models.</p>
                  ) : null}
                </div>
              </div>

              <div className="p-3">
                <p className="section-label flex items-center gap-1.5">
                  <CircleAlert className="h-3.5 w-3.5" />
                  Recent errors
                </p>
                <div className="mt-2 space-y-1 font-mono text-[11px]">
                  {errorLines.length === 0 ? (
                    <p className="text-muted-foreground">No recent errors.</p>
                  ) : (
                    errorLines.map((line) => (
                      <div key={line.id} className="flex items-start justify-between gap-2">
                        <span
                          className={cn(
                            "min-w-0 truncate",
                            line.tone === "warning" ? "text-amber-300" : "text-rose-300",
                          )}
                          title={line.text}
                        >
                          {line.text}
                        </span>
                        <span className="shrink-0 text-muted-foreground">
                          {line.time !== null ? formatRelative(line.time, nowMs) : "—"}
                        </span>
                      </div>
                    ))
                  )}
                </div>
              </div>
            </div>
          </>
        )}
      </CardContent>
    </Card>
  );
}

export default LiveFlowGraph;
