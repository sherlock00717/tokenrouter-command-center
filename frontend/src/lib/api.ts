/**
 * Typed fetch wrapper for the TokenRouter Command Center API.
 *
 * - All requests are same-origin and send cookies (`credentials: "include"`).
 * - Mutations (POST/PUT/PATCH/DELETE) include `X-TRCC-CSRF: 1` and a JSON
 *   content type, as required by the backend's mutation auth dependency.
 * - Errors are normalized into `ApiError` with a useful `message`.
 * - A 401 response dispatches `window` CustomEvent `"trcc:unauthorized"` so
 *   AuthContext can reset; callers normally don't need to handle it.
 * - No key or ticket is ever written to localStorage/sessionStorage.
 */
import type {
  Account,
  AccountCreateInput,
  AccountUpdateInput,
  AccountsResponse,
  ApiErrorPayload,
  AuthMe,
  AuthSessionResponse,
  AuthTicketResponse,
  DashboardState,
  ExportFormat,
  ExportResult,
  GatewayStatusSnapshot,
  HermesInfo,
  HermesKeyResponse,
  HistoryFacets,
  HistoryQuery,
  HistoryResponse,
  HostStatsResponse,
  FansResponse,
  HostFan,
  LanAccessState,
  MonitoringData,
  MonitoringHealthCheckResponse,
  OkResponse,
  OllamaModelsResponse,
  LocalAiRangeMinutes,
  LocalAiServiceActionResponse,
  LocalAiSetupStatus,
  LocalAiSettingsResponse,
  LocalAiStatusResponse,
  LocalLlmConfigResponse,
  LocalLlmRefreshResponse,
  LocalLlmStatusResponse,
  ProxyImportResponse,
  ProxyPoolResponse,
  ProxyTestStatusResponse,
  RotateGatewayKeyResult,
  ServiceHealth,
  ServiceState,
  Settings,
  UpdateApplyResponse,
  UpdateChangelogResponse,
  UpdateStatusResponse,
  SettingsPatch,
  TestResult,
} from "./types";
import { filenameFromContentDisposition } from "./utils";

export const API_BASE = "/api";
export const UNAUTHORIZED_EVENT = "trcc:unauthorized";

type QueryValue = string | number | boolean | null | undefined;
export type QueryParams = Record<string, QueryValue>;
type HttpMethod = "GET" | "POST" | "PUT" | "PATCH" | "DELETE";

const MUTATION_METHODS: ReadonlySet<string> = new Set(["POST", "PUT", "PATCH", "DELETE"]);

/** Normalized API failure. `status === 0` means the network request itself failed. */
export class ApiError extends Error {
  readonly status: number;
  readonly detail: string;
  readonly code: string | null;
  readonly payload: unknown;

  constructor(
    message: string,
    status: number,
    options: { detail?: string; code?: string | null; payload?: unknown } = {},
  ) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.detail = options.detail ?? message;
    this.code = options.code ?? null;
    this.payload = options.payload;
    Object.setPrototypeOf(this, ApiError.prototype);
  }
}

export function isApiError(error: unknown): error is ApiError {
  return error instanceof ApiError;
}

export interface RequestOptions {
  method?: HttpMethod;
  /** JSON-serializable request body. */
  body?: unknown;
  query?: QueryParams;
  headers?: Record<string, string>;
  signal?: AbortSignal;
}

/* ------------------------------------------------------------------ */
/* Internals                                                           */
/* ------------------------------------------------------------------ */

function buildQuery(query?: QueryParams): string {
  if (!query) return "";
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) {
    if (value === undefined || value === null) continue;
    if (typeof value === "string" && value === "") continue;
    if (typeof value === "boolean" && value === false) continue;
    params.set(key, String(value));
  }
  const serialized = params.toString();
  return serialized ? `?${serialized}` : "";
}

function messageFromDetail(detail: unknown): string | null {
  if (typeof detail === "string") return detail.trim() || null;
  if (Array.isArray(detail)) {
    const parts = detail.map((item) => {
      if (typeof item === "string") return item;
      if (item && typeof item === "object") {
        const record = item as Record<string, unknown>;
        const loc = Array.isArray(record.loc)
          ? record.loc.filter((part) => part !== "body").join(".")
          : "";
        const msg =
          typeof record.msg === "string"
            ? record.msg
            : typeof record.message === "string"
              ? record.message
              : JSON.stringify(record);
        return loc ? `${loc}: ${msg}` : msg;
      }
      return item == null ? "" : String(item);
    });
    const joined = parts.filter(Boolean).join("; ");
    return joined || null;
  }
  if (detail && typeof detail === "object") {
    const record = detail as Record<string, unknown>;
    if (typeof record.message === "string") return record.message;
    try {
      return JSON.stringify(detail);
    } catch {
      return null;
    }
  }
  return null;
}

function errorFromPayload(
  status: number,
  statusText: string,
  payload: unknown,
  rawText: string,
): ApiError {
  const body: ApiErrorPayload =
    payload && typeof payload === "object" ? (payload as ApiErrorPayload) : {};
  let message: string | null = null;
  let code: string | null = null;

  if (body && typeof body === "object") {
    message = messageFromDetail(body.detail);
    if (!message && body.error) {
      if (typeof body.error === "string") {
        message = body.error.trim() || null;
      } else if (typeof body.error === "object") {
        message = messageFromDetail(body.error.message);
        code = typeof body.error.code === "string" ? body.error.code : null;
      }
    }
    if (!message && typeof body.message === "string") {
      message = body.message.trim() || null;
    }
    const maybeCode = (body as Record<string, unknown>).code;
    if (!code && typeof maybeCode === "string") code = maybeCode;
  }

  if (!message && rawText) {
    const trimmed = rawText.trim();
    // Avoid dumping HTML error pages into toasts.
    if (trimmed && !trimmed.startsWith("<") && trimmed.length <= 400) {
      message = trimmed;
    }
  }

  if (!message) {
    const suffix = statusText ? ` ${statusText}` : "";
    message = `Request failed (${status}${suffix})`;
  }

  return new ApiError(message, status, { detail: message, code, payload });
}

function dispatchUnauthorized(path: string): void {
  if (typeof window === "undefined") return;
  window.dispatchEvent(new CustomEvent(UNAUTHORIZED_EVENT, { detail: { path } }));
}

function notifyUnauthorizedIfNeeded(response: Response, path: string): void {
  if (response.status === 401) dispatchUnauthorized(path);
}

async function parseBody(response: Response): Promise<{ payload: unknown; rawText: string }> {
  const rawText = await response.text();
  if (!rawText) return { payload: undefined, rawText: "" };
  const contentType = response.headers.get("content-type") ?? "";
  if (contentType.includes("json") || contentType.includes("+json")) {
    try {
      return { payload: JSON.parse(rawText) as unknown, rawText };
    } catch {
      return { payload: undefined, rawText };
    }
  }
  return { payload: undefined, rawText };
}

async function rawRequest<T>(url: string, options: RequestOptions = {}): Promise<T> {
  const method = (options.method ?? "GET").toUpperCase() as HttpMethod;
  const isMutation = MUTATION_METHODS.has(method);
  const headers: Record<string, string> = {
    Accept: "application/json",
    ...(options.headers ?? {}),
  };

  if (isMutation) {
    headers["X-TRCC-CSRF"] = "1";
    if (!Object.keys(headers).some((key) => key.toLowerCase() === "content-type")) {
      headers["Content-Type"] = "application/json";
    }
  }

  let body: string | undefined;
  if (options.body !== undefined && options.body !== null) {
    if (!Object.keys(headers).some((key) => key.toLowerCase() === "content-type")) {
      headers["Content-Type"] = "application/json";
    }
    body = JSON.stringify(options.body);
  }

  let response: Response;
  try {
    response = await fetch(url, {
      method,
      headers,
      body,
      credentials: "include",
      cache: "no-store",
      signal: options.signal,
    });
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") throw error;
    throw new ApiError(
      "Unable to reach the local TokenRouter service. Make sure it is running, then try again.",
      0,
      { code: "network_error" },
    );
  }

  notifyUnauthorizedIfNeeded(response, url);

  if (response.status === 204) return undefined as T;

  const { payload, rawText } = await parseBody(response);

  if (!response.ok) {
    throw errorFromPayload(response.status, response.statusText, payload, rawText);
  }

  if (payload !== undefined) return payload as T;
  if (rawText === "") return undefined as T;
  // Success with a non-JSON body: return raw text (only relevant for unusual endpoints).
  return rawText as unknown as T;
}

function apiRequest<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const query = buildQuery(options.query);
  return rawRequest<T>(`${API_BASE}${path}${query}`, options);
}

async function apiRequestBlob(
  path: string,
  options: RequestOptions = {},
  fallbackFilename = "download.bin",
): Promise<ExportResult> {
  const method = (options.method ?? "GET").toUpperCase() as HttpMethod;
  const isMutation = MUTATION_METHODS.has(method);
  const query = buildQuery(options.query);
  const headers: Record<string, string> = {
    Accept: "text/csv, application/json, */*",
    ...(options.headers ?? {}),
  };
  if (isMutation) {
    headers["X-TRCC-CSRF"] = "1";
    headers["Content-Type"] = "application/json";
  }
  const url = `${API_BASE}${path}${query}`;

  let response: Response;
  try {
    response = await fetch(url, {
      method,
      headers,
      body:
        options.body !== undefined && options.body !== null
          ? JSON.stringify(options.body)
          : undefined,
      credentials: "include",
      cache: "no-store",
      signal: options.signal,
    });
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") throw error;
    throw new ApiError(
      "Unable to reach the local TokenRouter service. Make sure it is running, then try again.",
      0,
      { code: "network_error" },
    );
  }

  notifyUnauthorizedIfNeeded(response, url);

  if (!response.ok) {
    const { payload, rawText } = await parseBody(response);
    throw errorFromPayload(response.status, response.statusText, payload, rawText);
  }

  const blob = await response.blob();
  const mediaType =
    (response.headers.get("content-type") ?? blob.type ?? "application/octet-stream").split(";")[0].trim() ||
    "application/octet-stream";
  const filename = filenameFromContentDisposition(
    response.headers.get("content-disposition"),
    fallbackFilename,
  );
  return { blob, filename, mediaType };
}

/* ------------------------------------------------------------------ */
/* Namespaced endpoint methods                                         */
/* ------------------------------------------------------------------ */

export const authApi = {
  /** GET /api/auth/me */
  me: (signal?: AbortSignal) => apiRequest<AuthMe>("/auth/me", { signal }),
  /** POST /api/auth/exchange — consume a one-time launcher ticket and set the session cookie. */
  exchange: (ticket: string) =>
    apiRequest<AuthSessionResponse>("/auth/exchange", { method: "POST", body: { ticket } }),
  /** POST /api/auth/login — sign in with the local gateway key. */
  login: (key: string) =>
    apiRequest<AuthSessionResponse>("/auth/login", { method: "POST", body: { key } }),
  /** POST /api/auth/logout — revoke the current session and clear the cookie. */
  logout: () => apiRequest<OkResponse>("/auth/logout", { method: "POST" }),
  /** POST /api/auth/rotate-key — change the login and gateway key. Keeps this session. */
  rotateKey: (currentKey: string, newKey: string) =>
    apiRequest<RotateGatewayKeyResult>("/auth/rotate-key", {
      method: "POST",
      body: { current_key: currentKey, new_key: newKey },
    }),
  /** POST /api/auth/ticket — exchange a launcher key for a one-time ticket (used by launcher, not the SPA). */
  createTicket: (launcherToken: string) =>
    apiRequest<AuthTicketResponse>("/auth/ticket", {
      method: "POST",
      headers: { "X-Launcher-Token": launcherToken },
    }),
};

export const accountsApi = {
  /** GET /api/accounts */
  list: (signal?: AbortSignal) =>
    apiRequest<AccountsResponse>("/accounts", { signal }).then((res) => res.accounts ?? []),
  /** GET /api/accounts/{id} */
  get: (id: number, signal?: AbortSignal) =>
    apiRequest<Account>(`/accounts/${encodeURIComponent(id)}`, { signal }),
  /** POST /api/accounts */
  create: (input: AccountCreateInput) =>
    apiRequest<Account>("/accounts", { method: "POST", body: input }),
  /** PUT /api/accounts/{id} */
  update: (id: number, input: AccountUpdateInput) =>
    apiRequest<Account>(`/accounts/${encodeURIComponent(id)}`, { method: "PUT", body: input }),
  /** DELETE /api/accounts/{id} */
  remove: (id: number) =>
    apiRequest<OkResponse>(`/accounts/${encodeURIComponent(id)}`, { method: "DELETE" }),
  /** POST /api/accounts/{id}/toggle */
  toggle: (id: number) =>
    apiRequest<Account>(`/accounts/${encodeURIComponent(id)}/toggle`, { method: "POST" }),
  /** POST /api/accounts/{id}/activate */
  activate: (id: number) =>
    apiRequest<Account>(`/accounts/${encodeURIComponent(id)}/activate`, { method: "POST" }),
  /** POST /api/accounts/{id}/deactivate */
  deactivate: (id: number) =>
    apiRequest<Account>(`/accounts/${encodeURIComponent(id)}/deactivate`, { method: "POST" }),
  /** POST /api/accounts/{id}/test — always HTTP 200; inspect `result.ok`. */
  test: (id: number) =>
    apiRequest<TestResult>(`/accounts/${encodeURIComponent(id)}/test`, { method: "POST" }),
  /** POST /api/accounts/retry-errored — clear cooldowns and retry errored/rate-limited accounts. */
  retryErrored: () =>
    apiRequest<{ ok: boolean; updated: number; ids: number[] }>(`/accounts/retry-errored`, { method: "POST" }),
  /** POST /api/accounts/switch-to-tor — switch errored/rate-limited accounts to Tor proxy. */
  switchToTor: () =>
    apiRequest<{ ok: boolean; updated: number; ids: number[] }>(`/accounts/switch-to-tor`, { method: "POST" }),
};

export const proxiesApi = {
  /** GET /api/proxies */
  list: (limit = 200, offset = 0, signal?: AbortSignal) =>
    apiRequest<ProxyPoolResponse>("/proxies", { query: { limit, offset }, signal }),
  /** POST /api/proxies/import — add proxies from a newline-separated list. */
  importList: (text: string) =>
    apiRequest<ProxyImportResponse>("/proxies/import", { method: "POST", body: { text } }),
  /** DELETE /api/proxies/{id} */
  remove: (id: number) =>
    apiRequest<OkResponse>(`/proxies/${encodeURIComponent(id)}`, { method: "DELETE" }),
  /** POST /api/proxies/clear */
  clear: () => apiRequest<{ ok: boolean; removed: number }>("/proxies/clear", { method: "POST" }),
  /**
   * POST /api/proxies/test-clean — start an isolated proxy test job. Working
   * proxies stay; failing proxies are removed. No account or request history
   * is touched.
   */
  startTestClean: () =>
    apiRequest<ProxyTestStatusResponse>("/proxies/test-clean", { method: "POST" }),
  /** GET /api/proxies/test-clean/status — current or last sandbox test job. */
  getTestCleanStatus: (signal?: AbortSignal) =>
    apiRequest<ProxyTestStatusResponse>("/proxies/test-clean/status", { signal }),
};

export const ollamaApi = {
  /** GET /api/ollama/models — list local Ollama models. */
  models: (signal?: AbortSignal) =>
    apiRequest<OllamaModelsResponse>("/ollama/models", { signal }),
  /** GET /api/ollama/status — service state, detected models, speed stats and series. */
  status: (rangeMinutes: LocalAiRangeMinutes = 60, signal?: AbortSignal) =>
    apiRequest<LocalAiStatusResponse>("/ollama/status", {
      query: { range_minutes: rangeMinutes },
      signal,
    }),
  /** POST /api/ollama/start — start the Ollama user service. */
  start: () =>
    apiRequest<LocalAiServiceActionResponse>("/ollama/start", { method: "POST" }),
  /** POST /api/ollama/stop — stop the Ollama user service. */
  stop: () =>
    apiRequest<LocalAiServiceActionResponse>("/ollama/stop", { method: "POST" }),
  /** POST /api/ollama/autostart — enable or disable login autostart for Ollama. */
  setAutostart: (enabled: boolean) =>
    apiRequest<LocalAiServiceActionResponse>("/ollama/autostart", {
      method: "POST",
      body: { enabled },
    }),
  /** PUT /api/ollama/settings — save or reset (empty url) the Ollama host URL. */
  saveUrl: (url: string) =>
    apiRequest<LocalAiSettingsResponse>("/ollama/settings", {
      method: "PUT",
      body: { url },
    }),
};

export const localLlmApi = {
  /** GET /api/local-llm/status — local gateway, service state, device scan, config and models. */
  status: (rangeMinutes: LocalAiRangeMinutes = 60, signal?: AbortSignal) =>
    apiRequest<LocalLlmStatusResponse>("/local-llm/status", {
      query: { range_minutes: rangeMinutes },
      signal,
    }),
  /** GET /api/local-llm/setup — check if Ollama or a local model is missing. */
  setupStatus: (signal?: AbortSignal) => apiRequest<LocalAiSetupStatus>("/local-llm/setup", { signal }),
  /** POST /api/local-llm/setup — install/start Ollama if needed and pull a small local model. */
  startSetup: () => apiRequest<LocalAiSetupStatus>("/local-llm/setup", { method: "POST" }),
  /** POST /api/local-llm/refresh — re-check every registered model and rescan device max tokens. */
  refresh: () => apiRequest<LocalLlmRefreshResponse>("/local-llm/refresh", { method: "POST" }),
  /** POST /api/local-llm/start — start the Ollama user service. */
  start: () =>
    apiRequest<LocalAiServiceActionResponse>("/local-llm/start", { method: "POST" }),
  /** POST /api/local-llm/stop — stop the Ollama user service. */
  stop: () => apiRequest<LocalAiServiceActionResponse>("/local-llm/stop", { method: "POST" }),
  /** POST /api/local-llm/autostart — enable or disable login autostart for Ollama. */
  setAutostart: (enabled: boolean) =>
    apiRequest<LocalAiServiceActionResponse>("/local-llm/autostart", {
      method: "POST",
      body: { enabled },
    }),
  /** PUT /api/local-llm/settings — save or reset (empty url) the Ollama host URL. */
  saveUrl: (url: string) =>
    apiRequest<LocalAiSettingsResponse>("/local-llm/settings", {
      method: "PUT",
      body: { url },
    }),
  /** PUT /api/local-llm/config — change the default model and reasoning effort. */
  updateConfig: (patch: { model?: string; effort?: string }) =>
    apiRequest<LocalLlmConfigResponse>("/local-llm/config", {
      method: "PUT",
      body: patch,
    }),
};

export const fansApi = {
  /** GET /api/fans — fan sensors and control state. */
  list: (signal?: AbortSignal) => apiRequest<FansResponse>("/fans", { signal }),
  /** PUT /api/fans/{id} — set a fan to auto or manual percent. */
  set: (fanId: string, input: { mode: "auto" | "manual"; percent?: number | null }) =>
    apiRequest<{ ok: boolean; fan: HostFan }>(`/fans/${encodeURIComponent(fanId)}`, {
      method: "PUT",
      body: input,
    }),
};

export const settingsApi = {
  /** GET /api/settings */
  get: (signal?: AbortSignal) => apiRequest<Settings>("/settings", { signal }),
  /** PUT /api/settings — partial patch validated by the backend. */
  update: (patch: SettingsPatch) =>
    apiRequest<Settings>("/settings", { method: "PUT", body: patch }),
};

export const stateApi = {
  /** GET /api/state?minutes=… */
  get: (minutes: number = 60, signal?: AbortSignal) =>
    apiRequest<DashboardState>("/state", { query: { minutes }, signal }),
  /** URL for the SSE metrics stream (pass to `new EventSource(url)`). */
  eventsUrl: (minutes: number = 60) => `${API_BASE}/events?minutes=${encodeURIComponent(String(minutes))}`,
};

export const monitoringApi = {
  /** GET /api/monitoring */
  get: (signal?: AbortSignal) => apiRequest<MonitoringData>("/monitoring", { signal }),
  /** POST /api/monitoring/health-check — runs a real short request against the active account. */
  healthCheck: () =>
    apiRequest<MonitoringHealthCheckResponse>("/monitoring/health-check", { method: "POST" }),
  /** POST /api/monitoring/providers/{provider}/clear-cooldown */
  clearCooldown: (provider: string) =>
    apiRequest<GatewayStatusSnapshot>(
      `/monitoring/providers/${encodeURIComponent(provider)}/clear-cooldown`,
      { method: "POST" },
    ),
};

function historyQueryParams(query: HistoryQuery = {}): QueryParams {
  return {
    provider: query.provider ?? undefined,
    model: query.model ?? undefined,
    status: query.status ?? undefined,
    failed: query.failed === true ? true : undefined,
    kind: query.kind ?? undefined,
    start: query.start !== null && query.start !== undefined && query.start !== "" ? String(query.start) : undefined,
    end: query.end !== null && query.end !== undefined && query.end !== "" ? String(query.end) : undefined,
    limit: query.limit,
    offset: query.offset,
  };
}

export const historyApi = {
  /** GET /api/history — paginated completed requests (metadata only). */
  list: (query: HistoryQuery = {}, signal?: AbortSignal) =>
    apiRequest<HistoryResponse>("/history", { query: historyQueryParams(query), signal }),
  /** GET /api/history/facets */
  facets: (signal?: AbortSignal) => apiRequest<HistoryFacets>("/history/facets", { signal }),
  /**
   * GET /api/history?format=csv|json — full export (no pagination) as a Blob.
   * Pass the result to `downloadBlob(result.blob, result.filename)`.
   */
  export: (query: HistoryQuery = {}, format: ExportFormat = "csv", signal?: AbortSignal) => {
    const fallback = `tokenrouter-history-${new Date().toISOString().slice(0, 19).replace(/[:T]/g, "-")}.${format}`;
    return apiRequestBlob(
      "/history",
      { query: { ...historyQueryParams(query), format }, signal },
      fallback,
    );
  },
};

/** Alias for `historyApi.export`, for call sites where `.export` reads awkwardly. */
export const downloadHistory = historyApi.export;

export const hermesApi = {
  /** GET /api/hermes — integration info; gateway key is masked. */
  get: (signal?: AbortSignal) => apiRequest<HermesInfo>("/hermes", { signal }),
  /**
   * POST /api/hermes/key — explicitly reveals the local gateway key.
   * Keep the returned value in component memory only; never store or log it.
   */
  revealKey: () => apiRequest<HermesKeyResponse>("/hermes/key", { method: "POST" }),
  /** POST /api/hermes/test — real short completion through the active account. */
  test: () => apiRequest<TestResult>("/hermes/test", { method: "POST" }),
};

export const systemApi = {
  /** GET /api/system/service */
  getService: (signal?: AbortSignal) => apiRequest<ServiceState>("/system/service", { signal }),
  /** POST /api/system/autostart */
  setAutostart: (enabled: boolean) =>
    apiRequest<ServiceState>("/system/autostart", { method: "POST", body: { enabled } }),
};

export const updateApi = {
  /** GET /api/update/status — local git state and last update job (no fetch). */
  status: (signal?: AbortSignal) => apiRequest<UpdateStatusResponse>("/update/status", { signal }),
  /** POST /api/update/check — fetch the remote and return the git state. */
  check: () => apiRequest<UpdateStatusResponse>("/update/check", { method: "POST" }),
  /** POST /api/update/apply — start a background git update job. */
  apply: () => apiRequest<UpdateApplyResponse>("/update/apply", { method: "POST" }),
  /** GET /api/update/changelog — pending changelog from the last update, if any. */
  changelog: (signal?: AbortSignal) =>
    apiRequest<UpdateChangelogResponse>("/update/changelog", { signal }),
  /** POST /api/update/changelog/ack — mark the changelog as seen. */
  ackChangelog: () =>
    apiRequest<{ ok: boolean; cleared: boolean }>("/update/changelog/ack", { method: "POST" }),
};

export const hostApi = {
  /** GET /api/host/stats — live CPU, memory, GPU and temperature readings. */
  stats: (signal?: AbortSignal) => apiRequest<HostStatsResponse>("/host/stats", { signal }),
};

export const networkApi = {
  /** GET /api/network/access — LAN access state and current local addresses. */
  getAccess: (signal?: AbortSignal) => apiRequest<LanAccessState>("/network/access", { signal }),
  /** POST /api/network/lan-access — runtime-only switch (resets on restart). */
  setLanAccess: (enabled: boolean) =>
    apiRequest<LanAccessState>("/network/lan-access", { method: "POST", body: { enabled } }),
};

export const healthApi = {
  /** GET /healthz (public, outside /api). */
  check: async (signal?: AbortSignal): Promise<ServiceHealth> => {
    try {
      const response = await fetch("/healthz", {
        method: "GET",
        headers: { Accept: "application/json" },
        cache: "no-store",
        signal,
      });
      const { payload, rawText } = await parseBody(response);
      if (!response.ok) {
        throw errorFromPayload(response.status, response.statusText, payload, rawText);
      }
      return payload as ServiceHealth;
    } catch (error) {
      if (error instanceof ApiError || (error instanceof DOMException && error.name === "AbortError")) {
        throw error;
      }
      throw new ApiError("Unable to reach the local TokenRouter service.", 0, {
        code: "network_error",
      });
    }
  },
};

/** Convenience grouped API client. */
export const api = {
  auth: authApi,
  accounts: accountsApi,
  proxies: proxiesApi,
  ollama: ollamaApi,
  localLlm: localLlmApi,
  fans: fansApi,
  settings: settingsApi,
  state: stateApi,
  monitoring: monitoringApi,
  history: historyApi,
  hermes: hermesApi,
  system: systemApi,
  update: updateApi,
  host: hostApi,
  network: networkApi,
  health: healthApi,
};

export default api;
