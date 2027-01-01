import * as React from "react";
import { Link } from "react-router-dom";
import {
  ArrowLeft,
  ArrowRight,
  CircleAlert,
  CircleCheck,
  Download,
  Eye,
  FileJson,
  FileSpreadsheet,
  FilterX,
  History as HistoryIcon,
  Loader2,
  RefreshCw,
  Search,
  XCircle,
} from "lucide-react";
import { toast } from "sonner";
import { PageHeader } from "@/components/shared/PageHeader";
import { EmptyState } from "@/components/shared/EmptyState";
import { StatusBadge } from "@/components/shared/StatusBadge";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { historyApi } from "@/lib/api";
import type { ExportFormat, HistoryFacets, HistoryItem, HistoryQuery } from "@/lib/types";
import {
  cn,
  downloadBlob,
  formatDateTime,
  formatMs,
  formatRelative,
  formatTokens,
  getErrorMessage,
  localInputToIso,
  truncate,
} from "@/lib/utils";

const PAGE_SIZE = 25;
const ALL = "__all__";

interface FilterState {
  provider: string;
  model: string;
  kind: string;
  status: string;
  outcome: string; // "all" | "success" | "failed"
  start: string; // datetime-local
  end: string; // datetime-local
}

const EMPTY_FILTERS: FilterState = {
  provider: ALL,
  model: ALL,
  kind: ALL,
  status: ALL,
  outcome: "all",
  start: "",
  end: "",
};

function kindLabel(kind: string): string {
  switch (kind) {
    case "gateway":
      return "Gateway";
    case "hermes_test":
      return "Hermes test";
    case "test":
      return "Account test";
    case "health":
      return "Health check";
    default:
      return kind;
  }
}

function kindTone(kind: string): "violet" | "default" | "success" | "secondary" {
  switch (kind) {
    case "gateway":
      return "default";
    case "hermes_test":
      return "violet";
    case "test":
      return "default";
    case "health":
      return "success";
    default:
      return "secondary";
  }
}

function statusBadgeClass(status: number, success: boolean): string {
  if (success) return "border-emerald-400/25 bg-emerald-400/10 text-emerald-200";
  if (status === 429) return "border-amber-400/25 bg-amber-400/10 text-amber-200";
  if (status >= 500) return "border-rose-400/25 bg-rose-400/10 text-rose-200";
  if (status >= 400) return "border-orange-400/25 bg-orange-400/10 text-orange-200";
  return "border-white/[0.1] bg-white/[0.04] text-slate-300";
}

function filtersToQuery(filters: FilterState): HistoryQuery {
  const query: HistoryQuery = {};
  if (filters.provider !== ALL) query.provider = filters.provider;
  if (filters.model !== ALL) query.model = filters.model;
  if (filters.kind !== ALL) query.kind = filters.kind;
  if (filters.status !== ALL) query.status = Number(filters.status);
  if (filters.outcome === "failed") query.failed = true;
  if (filters.outcome === "success") query.failed = false;
  if (filters.start) {
    const iso = localInputToIso(filters.start);
    if (iso) query.start = iso;
  }
  if (filters.end) {
    const iso = localInputToIso(filters.end);
    if (iso) query.end = iso;
  }
  return query;
}

/* ------------------------------------------------------------------ */
/* Detail dialog                                                       */
/* ------------------------------------------------------------------ */

function DetailRow({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="grid grid-cols-[140px_1fr] gap-3 border-b border-white/[0.05] py-2 text-[12.5px] last:border-0">
      <dt className="text-muted-foreground">{label}</dt>
      <dd className="min-w-0 break-words text-slate-100">{children}</dd>
    </div>
  );
}

function RequestDetailDialog({
  item,
  onOpenChange,
}: {
  item: HistoryItem | null;
  onOpenChange: (open: boolean) => void;
}) {
  if (!item) return null;
  const statusLabel = item.client_disconnected ? "Client disconnected (499)" : `HTTP ${item.status}`;
  return (
    <Dialog open={Boolean(item)} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-xl">
        <DialogHeader>
          <DialogTitle className="flex flex-wrap items-center gap-2">
            Request #{item.id}
            <span
              className={cn(
                "inline-flex items-center rounded-full border px-2 py-0.5 font-mono text-[11px] font-medium",
                statusBadgeClass(item.status, item.success),
              )}
            >
              {statusLabel}
            </span>
            {item.success ? (
              <span className="inline-flex items-center gap-1 text-[12px] font-medium text-emerald-300">
                <CircleCheck className="h-3.5 w-3.5" /> Success
              </span>
            ) : (
              <span className="inline-flex items-center gap-1 text-[12px] font-medium text-rose-300">
                <XCircle className="h-3.5 w-3.5" /> Failed
              </span>
            )}
          </DialogTitle>
          <DialogDescription>
            Metadata only. Prompts and completions are never stored by the gateway.
          </DialogDescription>
        </DialogHeader>

        <dl className="-mt-1">
          <DetailRow label="Timestamp">
            {formatDateTime(item.timestamp)}{" "}
            <span className="text-muted-foreground">({formatRelative(item.timestamp)})</span>
          </DetailRow>
          <DetailRow label="Kind">
            <Badge variant={kindTone(item.kind)}>{kindLabel(item.kind)}</Badge>
          </DetailRow>
          <DetailRow label="Model">
            <span className="font-mono text-[12px]">{item.model}</span>
            {item.upstream_model && item.upstream_model !== item.model ? (
              <span className="ml-2 font-mono text-[11.5px] text-muted-foreground">
                → {item.upstream_model}
              </span>
            ) : null}
          </DetailRow>
          <DetailRow label="Provider">{item.provider ?? "—"}</DetailRow>
          <DetailRow label="Account">
            {item.account_name ?? "Deleted account"}{" "}
            <span className="font-mono text-[11px] text-muted-foreground">
              ({item.account_identifier})
            </span>
          </DetailRow>
          <DetailRow label="Duration">
            {item.duration_ms !== null ? formatMs(item.duration_ms) : "—"}
          </DetailRow>
          <DetailRow label="Tokens">
            <span className="mono-nums">
              {formatTokens(item.input_tokens, { precise: true })} in ·{" "}
              {formatTokens(item.output_tokens, { precise: true })} out ·{" "}
              {formatTokens(item.total_tokens, { precise: true })} total
            </span>
          </DetailRow>
          <DetailRow label="Upstream attempts">{item.attempts}</DetailRow>
          {item.error_code || item.error ? (
            <DetailRow label="Error">
              {item.error_code ? (
                <code className="mr-1.5 rounded bg-white/[0.05] px-1.5 py-0.5 font-mono text-[11px] text-rose-200">
                  {item.error_code}
                </code>
              ) : null}
              <span className="text-rose-100/90">{item.error ?? ""}</span>
            </DetailRow>
          ) : null}
        </dl>
      </DialogContent>
    </Dialog>
  );
}

/* ------------------------------------------------------------------ */
/* Page                                                                */
/* ------------------------------------------------------------------ */

export function HistoryPage() {
  const [filters, setFilters] = React.useState<FilterState>(EMPTY_FILTERS);
  const [items, setItems] = React.useState<HistoryItem[]>([]);
  const [total, setTotal] = React.useState(0);
  const [facets, setFacets] = React.useState<HistoryFacets>({ providers: [], models: [], kinds: [], statuses: [] });
  const [offset, setOffset] = React.useState(0);
  const [loading, setLoading] = React.useState(true);
  const [error, setError] = React.useState<string | null>(null);
  const [exporting, setExporting] = React.useState<ExportFormat | null>(null);
  const [selected, setSelected] = React.useState<HistoryItem | null>(null);
  const [nowMs, setNowMs] = React.useState(() => Date.now());

  const query = React.useMemo(() => filtersToQuery(filters), [filters]);
  const queryKey = JSON.stringify(query);

  // Reset to first page when filters change.
  React.useEffect(() => {
    setOffset(0);
  }, [queryKey]);

  React.useEffect(() => {
    const id = window.setInterval(() => setNowMs(Date.now()), 15000);
    return () => window.clearInterval(id);
  }, []);

  React.useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    historyApi
      .list({ ...query, limit: PAGE_SIZE, offset }, controller.signal)
      .then((res) => {
        if (controller.signal.aborted) return;
        setItems(res.items);
        setTotal(res.total);
        setError(null);
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted) return;
        setError(getErrorMessage(err, "Could not load request history."));
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [queryKey, offset]);

  React.useEffect(() => {
    const controller = new AbortController();
    historyApi
      .facets(controller.signal)
      .then((res) => {
        if (!controller.signal.aborted) setFacets(res);
      })
      .catch(() => {
        /* facets are a convenience; ignore failures */
      });
    return () => controller.abort();
  }, [total]);

  const reload = () => {
    setLoading(true);
    historyApi
      .list({ ...query, limit: PAGE_SIZE, offset })
      .then((res) => {
        setItems(res.items);
        setTotal(res.total);
        setError(null);
      })
      .catch((err: unknown) => setError(getErrorMessage(err, "Could not load request history.")))
      .finally(() => setLoading(false));
  };

  const setFilter = <K extends keyof FilterState>(key: K, value: FilterState[K]) => {
    setFilters((prev) => ({ ...prev, [key]: value }));
  };

  const hasActiveFilters = React.useMemo(
    () =>
      filters.provider !== ALL ||
      filters.model !== ALL ||
      filters.kind !== ALL ||
      filters.status !== ALL ||
      filters.outcome !== "all" ||
      filters.start !== "" ||
      filters.end !== "",
    [filters],
  );

  const handleExport = async (format: ExportFormat) => {
    if (exporting) return;
    setExporting(format);
    try {
      const result = await historyApi.export(query, format);
      downloadBlob(result.blob, result.filename);
      toast.success(`${format.toUpperCase()} export downloaded`, {
        description: `${result.filename} · ${hasActiveFilters ? "filtered view" : "all completed requests"}`,
      });
    } catch (err) {
      toast.error("Export failed", { description: getErrorMessage(err) });
    } finally {
      setExporting(null);
    }
  };

  const page = Math.floor(offset / PAGE_SIZE) + 1;
  const pageCount = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const rangeStart = total === 0 ? 0 : offset + 1;
  const rangeEnd = Math.min(offset + items.length, total);

  return (
    <div className="space-y-5">
      <PageHeader
        icon={HistoryIcon}
        eyebrow="Traffic"
        title="Request History"
        description="Browse completed request metadata — never prompts or completions — filter by outcome, and export CSV or JSON."
        actions={
          <>
            <Button variant="outline" size="sm" onClick={reload} disabled={loading}>
              <RefreshCw className={cn("h-3.5 w-3.5", loading && "animate-spin")} />
              Refresh
            </Button>
            <Button
              variant="outline"
              size="sm"
              onClick={() => void handleExport("csv")}
              disabled={exporting !== null}
            >
              {exporting === "csv" ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <FileSpreadsheet className="h-3.5 w-3.5" />
              )}
              Export CSV
            </Button>
            <Button
              variant="outline"
              size="sm"
              onClick={() => void handleExport("json")}
              disabled={exporting !== null}
            >
              {exporting === "json" ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <FileJson className="h-3.5 w-3.5" />
              )}
              Export JSON
            </Button>
          </>
        }
      />

      {/* Filters */}
      <Card>
        <CardContent className="space-y-3 p-4">
          <div className="flex items-center justify-between gap-2">
            <p className="section-label flex items-center gap-1.5">
              <Search className="h-3 w-3" /> Filters
            </p>
            {hasActiveFilters ? (
              <Button variant="ghost" size="sm" onClick={() => setFilters(EMPTY_FILTERS)} className="h-7 px-2 text-[11px]">
                <FilterX className="h-3 w-3" />
                Clear filters
              </Button>
            ) : null}
          </div>
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4 xl:grid-cols-6">
            <div className="space-y-1.5">
              <Label htmlFor="hist-provider">Provider</Label>
              <Select value={filters.provider} onValueChange={(v) => setFilter("provider", v)}>
                <SelectTrigger id="hist-provider">
                  <SelectValue placeholder="All providers" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value={ALL}>All providers</SelectItem>
                  {facets.providers.map((p) => (
                    <SelectItem key={p} value={p}>
                      {p}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="hist-model">Model</Label>
              <Select value={filters.model} onValueChange={(v) => setFilter("model", v)}>
                <SelectTrigger id="hist-model">
                  <SelectValue placeholder="All models" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value={ALL}>All models</SelectItem>
                  {facets.models.map((m) => (
                    <SelectItem key={m} value={m}>
                      <span className="font-mono text-[12px]">{m}</span>
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="hist-kind">Kind</Label>
              <Select value={filters.kind} onValueChange={(v) => setFilter("kind", v)}>
                <SelectTrigger id="hist-kind">
                  <SelectValue placeholder="All kinds" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value={ALL}>All kinds</SelectItem>
                  {facets.kinds.map((k) => (
                    <SelectItem key={k} value={k}>
                      {kindLabel(k)}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="hist-status">HTTP status</Label>
              <Select value={filters.status} onValueChange={(v) => setFilter("status", v)}>
                <SelectTrigger id="hist-status">
                  <SelectValue placeholder="Any status" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value={ALL}>Any status</SelectItem>
                  {facets.statuses.map((s) => (
                    <SelectItem key={s} value={String(s)}>
                      <span className="font-mono text-[12px]">{s === 0 ? "0 (error)" : `HTTP ${s}`}</span>
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="hist-outcome">Outcome</Label>
              <Select value={filters.outcome} onValueChange={(v) => setFilter("outcome", v)}>
                <SelectTrigger id="hist-outcome">
                  <SelectValue placeholder="Any outcome" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="all">All outcomes</SelectItem>
                  <SelectItem value="success">Successful only</SelectItem>
                  <SelectItem value="failed">Failed only</SelectItem>
                </SelectContent>
              </Select>
            </div>
            <div className="grid grid-cols-2 gap-2 sm:col-span-2 lg:col-span-1">
              <div className="space-y-1.5">
                <Label htmlFor="hist-start">From</Label>
                <Input
                  id="hist-start"
                  type="datetime-local"
                  value={filters.start}
                  onChange={(e) => setFilter("start", e.target.value)}
                  className="px-2 text-[11.5px]"
                />
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="hist-end">To</Label>
                <Input
                  id="hist-end"
                  type="datetime-local"
                  value={filters.end}
                  onChange={(e) => setFilter("end", e.target.value)}
                  className="px-2 text-[11.5px]"
                />
              </div>
            </div>
          </div>
        </CardContent>
      </Card>

      {error ? (
        <div
          role="alert"
          className="flex flex-col items-start gap-3 rounded-xl border border-rose-400/25 bg-rose-500/[0.06] px-4 py-3 sm:flex-row sm:items-center sm:justify-between"
        >
          <div className="flex items-start gap-2.5 text-[12.5px] text-rose-200">
            <CircleAlert className="mt-0.5 h-4 w-4 shrink-0 text-rose-300" />
            <span>{error}</span>
          </div>
          <Button variant="outline" size="sm" onClick={reload}>
            Try again
          </Button>
        </div>
      ) : null}

      {/* Table */}
      <Card className="overflow-hidden">
        {loading && items.length === 0 ? (
          <div className="space-y-2 p-4">
            {Array.from({ length: 8 }).map((_, i) => (
              <Skeleton key={i} className="h-10 rounded-lg" />
            ))}
          </div>
        ) : items.length === 0 ? (
          <div className="p-4">
            <EmptyState
              compact
              icon={HistoryIcon}
              title={hasActiveFilters ? "No requests match these filters" : "No completed requests yet"}
              description={
                hasActiveFilters
                  ? "Change or clear the filters to see more of the request log."
                  : "Requests to /v1/chat/completions, account tests and health checks appear here once they finish."
              }
              action={
                hasActiveFilters ? (
                  <Button variant="outline" size="sm" onClick={() => setFilters(EMPTY_FILTERS)}>
                    <FilterX className="h-3.5 w-3.5" />
                    Clear filters
                  </Button>
                ) : (
                  <Button asChild variant="outline" size="sm">
                    <Link to="/hermes">
                      <Download className="h-3.5 w-3.5" />
                      Connect Hermes
                    </Link>
                  </Button>
                )
              }
            />
          </div>
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Time</TableHead>
                <TableHead>Kind</TableHead>
                <TableHead>Model</TableHead>
                <TableHead>Provider</TableHead>
                <TableHead>Account</TableHead>
                <TableHead className="text-right">Duration</TableHead>
                <TableHead>Status</TableHead>
                <TableHead className="text-right">Tokens</TableHead>
                <TableHead className="text-right">Try</TableHead>
                <TableHead>Error</TableHead>
                <TableHead className="w-10" />
              </TableRow>
            </TableHeader>
            <TableBody>
              {items.map((item) => (
                <TableRow key={item.id} className="cursor-pointer" onClick={() => setSelected(item)}>
                  <TableCell className="whitespace-nowrap">
                    <div className="mono-nums text-[12px] text-slate-200">{formatDateTime(item.timestamp)}</div>
                    <div className="text-[10.5px] text-muted-foreground">{formatRelative(item.timestamp, nowMs)}</div>
                  </TableCell>
                  <TableCell>
                    <Badge variant={kindTone(item.kind)}>{kindLabel(item.kind)}</Badge>
                  </TableCell>
                  <TableCell className="max-w-[170px]">
                    <div className="truncate font-mono text-[11.5px] text-slate-200" title={item.model}>
                      {item.model}
                    </div>
                    {item.upstream_model && item.upstream_model !== item.model ? (
                      <div className="truncate font-mono text-[10.5px] text-muted-foreground" title={item.upstream_model}>
                        → {item.upstream_model}
                      </div>
                    ) : null}
                  </TableCell>
                  <TableCell className="whitespace-nowrap text-[12px] text-slate-300">{item.provider ?? "—"}</TableCell>
                  <TableCell className="max-w-[150px]">
                    <div className="truncate text-[12px] text-slate-200" title={item.account_name ?? undefined}>
                      {item.account_name ?? "Deleted account"}
                    </div>
                    <div className="font-mono text-[10.5px] text-muted-foreground">{item.account_identifier}</div>
                  </TableCell>
                  <TableCell className="mono-nums whitespace-nowrap text-right text-[12px] text-slate-300">
                    {item.duration_ms !== null ? formatMs(item.duration_ms) : "—"}
                  </TableCell>
                  <TableCell>
                    <span
                      className={cn(
                        "inline-flex items-center gap-1 rounded-full border px-2 py-0.5 font-mono text-[10.5px] font-medium",
                        statusBadgeClass(item.status, item.success),
                      )}
                      title={item.success ? "Successful" : "Failed"}
                    >
                      {item.client_disconnected ? "499" : item.status}
                    </span>
                  </TableCell>
                  <TableCell className="mono-nums whitespace-nowrap text-right text-[12px] text-slate-300">
                    {formatTokens(item.total_tokens)}
                    {item.total_tokens > 0 ? (
                      <div className="text-[10px] text-muted-foreground">
                        {formatTokens(item.input_tokens)} in / {formatTokens(item.output_tokens)} out
                      </div>
                    ) : null}
                  </TableCell>
                  <TableCell className="mono-nums text-right text-[12px] text-slate-300">{item.attempts}</TableCell>
                  <TableCell className="max-w-[220px]">
                    {item.error ? (
                      <div>
                        <div className="truncate text-[11.5px] text-rose-200/90" title={item.error}>
                          {truncate(item.error, 70)}
                        </div>
                        {item.error_code ? (
                          <div className="truncate font-mono text-[10px] text-muted-foreground">{item.error_code}</div>
                        ) : null}
                      </div>
                    ) : (
                      <span className="text-[11.5px] text-muted-foreground/50">—</span>
                    )}
                  </TableCell>
                  <TableCell>
                    <Button
                      variant="ghost"
                      size="icon-sm"
                      aria-label={`View request ${item.id}`}
                      onClick={(e) => {
                        e.stopPropagation();
                        setSelected(item);
                      }}
                    >
                      <Eye className="h-3.5 w-3.5" />
                    </Button>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}

        {/* Pagination */}
        <div className="flex flex-col items-center justify-between gap-2 border-t border-white/[0.06] px-4 py-3 text-[11.5px] text-muted-foreground sm:flex-row">
          <span>
            {total === 0
              ? "No completed requests"
              : `Showing ${rangeStart}–${rangeEnd} of ${total.toLocaleString("en-US")} completed request${total === 1 ? "" : "s"}`}
            {loading && items.length > 0 ? <span className="ml-2 text-pink-300/80">Updating…</span> : null}
          </span>
          <div className="flex items-center gap-2">
            <Button
              variant="outline"
              size="sm"
              disabled={offset === 0 || loading}
              onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}
            >
              <ArrowLeft className="h-3.5 w-3.5" />
              Previous
            </Button>
            <span className="mono-nums px-1 text-slate-300">
              Page {page} / {pageCount}
            </span>
            <Button
              variant="outline"
              size="sm"
              disabled={offset + PAGE_SIZE >= total || loading}
              onClick={() => setOffset(offset + PAGE_SIZE)}
            >
              Next
              <ArrowRight className="h-3.5 w-3.5" />
            </Button>
          </div>
        </div>
      </Card>

      <div className="panel-inset flex items-start gap-2.5 p-3.5 text-[11.5px] leading-relaxed text-muted-foreground">
        <StatusBadge status="gateway" label="Metadata only" tone="info" dot={false} />
        <p>
          History stores timestamps, model, provider, account identifier, duration, HTTP status, token counts and error
          messages. Prompts, completions and API keys are never saved or exported.
        </p>
      </div>

      <RequestDetailDialog item={selected} onOpenChange={(open) => (!open ? setSelected(null) : undefined)} />
    </div>
  );
}

export default HistoryPage;
