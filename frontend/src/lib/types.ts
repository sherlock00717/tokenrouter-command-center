/**
 * Shared API types for TokenRouter Command Center.
 * Shapes mirror `docs/CONTRACT.md` (workstreams A/B) exactly.
 * Timestamps are epoch seconds (floats) in UTC unless noted otherwise.
 */

/* ------------------------------------------------------------------ */
/* Auth                                                                */
/* ------------------------------------------------------------------ */

export type AuthMethod = "session" | "bearer" | (string & {});

export interface AuthSessionResponse {
  ok: boolean;
  /** Epoch seconds when the session cookie expires. */
  expires_at: number;
}

export interface AuthMe {
  authenticated: true;
  method: AuthMethod;
  expires_at: number | null;
  /** Absolute path of the local gateway key file. */
  key_file: string;
}

/** Normalized authenticated user held in AuthContext. */
export interface AuthUser {
  method: AuthMethod;
  expires_at: number | null;
  key_file: string | null;
}

export interface AuthTicketResponse {
  ticket: string;
  expires_in: number;
}

/** Result of POST /api/auth/rotate-key. Never includes the key value. */
export interface RotateGatewayKeyResult {
  ok: boolean;
  rotated_at: number;
  sessions_revoked: number;
  message: string;
}

/* ------------------------------------------------------------------ */
/* Settings                                                            */
/* ------------------------------------------------------------------ */

export interface Settings {
  gateway_rpm_limit: number;
  /** 0 = unlimited. */
  gateway_tpm_limit: number;
  gateway_concurrency: number;
  request_timeout_seconds: number;
  queue_timeout_seconds: number;
  max_retries: number;
  retry_base_delay_seconds: number;
  retry_max_delay_seconds: number;
  retry_after_max_wait_seconds: number;
  provider_cooldown_seconds: number;
  /** 0 = disabled, otherwise at least 30. */
  health_check_interval_seconds: number;
  /** 1 = check git periodically and auto apply updates, 0 = off. */
  auto_update_from_git: number;
}

export type SettingsKey = keyof Settings;
export type SettingsPatch = Partial<Settings>;

/* ------------------------------------------------------------------ */
/* Accounts                                                            */
/* ------------------------------------------------------------------ */

export type ConnectionStatus =
  | "connected"
  | "rate_limited"
  | "error"
  | "unknown"
  | (string & {});

/** Safe public fields returned wherever an account is embedded (e.g. Hermes info). */
export type ProxyMode = "direct" | "manual" | "pool" | "tor";

export interface PublicAccount {
  id: number;
  name: string;
  provider: string;
  base_url: string;
  model: string;
  enabled: boolean;
  is_active: boolean;
  connection_status: ConnectionStatus;
  last_status: number | null;
  last_error: string | null;
  last_error_at: number | null;
  last_success_at: number | null;
  last_latency_ms: number | null;
  quota_rpm: number | null;
  quota_tpm: number | null;
  daily_token_limit: number | null;
  monthly_token_limit: number | null;
  provider_rpm_limit: number | null;
  provider_tpm_limit: number | null;
  provider_limit_source: string;
  /** True when this account is configured to use its stored proxy. */
  proxy_enabled: boolean;
  /** True when an encrypted proxy URL is stored (even if proxy_enabled is false). */
  proxy_configured: boolean;
  /** Safe proxy endpoint display (scheme, host, port). Never includes credentials. */
  proxy_display: string;
  /** Connection route: direct, one manual proxy, auto pool, or local Tor. */
  proxy_mode: ProxyMode;
  /** Always the fixed mask "••••••••••••". */
  api_key_masked: string;
  created_at: number;
  updated_at: number;
}

/** Usage counters aggregated from completed requests (all kinds) for an account. */
export interface AccountUsage {
  request_count: number;
  input_tokens: number;
  output_tokens: number;
  total_tokens: number;
  error_count: number;
}

/**
 * Account object returned by `/api/accounts`, `/api/accounts/{id}` and every
 * account mutation. Never contains key material. Usage counters are always
 * included by the backend's account routes.
 */
export interface Account extends PublicAccount, AccountUsage {}

/** Alias kept for readability in page code. */
export type AccountWithUsage = Account;

/**
 * Body for `POST /api/accounts` (backend `AccountPayload`, extra fields forbidden).
 * `provider` is optional. Empty provider values fall back to Local or Custom.
 * The API key is write-only and never returned.
 */
export interface AccountCreateInput {
  name: string;
  provider: string;
  base_url: string;
  model: string;
  api_key: string;
  proxy_enabled?: boolean;
  proxy_mode?: ProxyMode;
  proxy_url?: string;
  enabled?: boolean;
  quota_rpm?: number | null;
  quota_tpm?: number | null;
  daily_token_limit?: number | null;
  monthly_token_limit?: number | null;
  provider_rpm_limit?: number | null;
  provider_tpm_limit?: number | null;
  provider_limit_source?: string;
}

/**
 * Body for `PUT /api/accounts/{id}` — a full replacement (same schema as create).
 * Always send `name`, `provider`, `base_url`, `model`, `enabled` and all quota
 * fields; omitted quotas are cleared to null. Leave `api_key` empty/undefined/null
 * to keep the stored key. `provider` must be present.
 */
export interface AccountUpdateInput {
  name: string;
  provider: string;
  base_url: string;
  model: string;
  api_key?: string | null;
  proxy_enabled: boolean;
  proxy_mode?: ProxyMode;
  proxy_url?: string;
  enabled: boolean;
  quota_rpm?: number | null;
  quota_tpm?: number | null;
  daily_token_limit?: number | null;
  monthly_token_limit?: number | null;
  provider_rpm_limit?: number | null;
  provider_tpm_limit?: number | null;
  provider_limit_source?: string;
}

export interface AccountsResponse {
  accounts: Account[];
}

export interface OkResponse {
  ok: boolean;
}

/* ------------------------------------------------------------------ */
/* Dashboard / live metrics                                            */
/* ------------------------------------------------------------------ */

/** Range values used by the Dashboard range selector (minutes). */
export type RangeMinutes = 5 | 15 | 60 | 1440 | 10080 | 43200;

export interface Stats {
  total_requests: number;
  successful_requests: number;
  failed_requests: number;
  http_429_errors: number;
  http_5xx_errors: number;
  input_tokens: number;
  output_tokens: number;
  total_tokens: number;
  avg_response_time_ms: number;
  current_rpm: number;
  current_tpm: number;
  active_requests: number;
  estimated_uptime_pct: number;
  /** successful/total*100, or null when there are no completed requests. */
  success_rate: number | null;
  uptime_seconds: number;
  gateway_requests: number;
  test_requests: number;
  health_requests: number;
  hermes_test_requests: number;
  queued_requests: number;
}

export interface SeriesPoint {
  /** Bucket start, epoch seconds. */
  ts: number;
  requests: number;
  successful: number;
  failed: number;
  http_429: number;
  http_5xx: number;
  input_tokens: number;
  output_tokens: number;
  total_tokens: number;
  avg_latency_ms: number;
  tokens_per_minute: number;
  requests_per_minute: number;
}

export interface QueueInfo {
  active: number;
  queued: number;
  concurrency_limit: number;
}

export interface RuntimeInfo {
  uptime_seconds: number;
  started_at: number;
  active_requests: number;
  queued_requests: number;
}

export interface DashboardState {
  generated_at: number;
  range_minutes: number;
  bucket_seconds: number;
  stats: Stats;
  series: SeriesPoint[];
  accounts: Account[];
  settings: Settings;
  queue: QueueInfo;
  active_account: Account | null;
  runtime: RuntimeInfo;
}

/** SSE `event: metrics` payload from `/api/events`. */
export type SseMetricsEvent = DashboardState;

/* ------------------------------------------------------------------ */
/* Monitoring                                                          */
/* ------------------------------------------------------------------ */

export type ProviderStatus = "available" | "degraded" | "cooldown" | "error" | "unknown";

export interface ProviderPublishedLimits {
  rpm: number | null;
  tpm: number | null;
  source: string | null;
}

export interface MonitoringStatusCount {
  /** Raw upstream status; 0 = network error / timeout. */
  status: number;
  count: number;
}

export interface ProviderAttemptHistoryItem {
  ts: number;
  status: number;
  duration_ms: number | null;
  attempt: number | null;
  account_name: string | null;
  model: string | null;
  error: string | null;
}

export interface ProviderRecentError {
  ts: number;
  status: number;
  error: string | null;
  error_code: string | null;
  kind: string | null;
  account_name: string | null;
  model: string | null;
  request_id: number;
}

export interface ProviderMonitoring {
  provider: string;
  status: ProviderStatus;
  cooldown_until: number | null;
  cooldown_remaining_seconds: number;
  last_success_at: number | null;
  last_failure_at: number | null;
  last_status: number | null;
  last_error: string | null;
  last_latency_ms: number | null;
  avg_latency_ms: number | null;
  current_rpm: number;
  current_tpm: number;
  observed_max_rpm: number;
  observed_max_tpm: number;
  enabled_accounts: number;
  total_accounts: number;
  provider_published: ProviderPublishedLimits;
  /** Rate-limit headers actually returned by the provider (never invented). */
  provider_reported_headers: Record<string, string | number>;
  status_counts: MonitoringStatusCount[];
  /** Last 20 attempts, newest first. */
  status_history: ProviderAttemptHistoryItem[];
  /** Last 10 failed completed requests, newest first. */
  recent_errors: ProviderRecentError[];
}

export interface AccountConfiguredLimits {
  rpm: number | null;
  tpm: number | null;
  daily_tokens: number | null;
  monthly_tokens: number | null;
}

export interface AccountObservedUsage {
  current_rpm: number;
  current_tpm: number;
  observed_max_rpm: number;
  observed_max_tpm: number;
  daily_tokens: number;
  monthly_tokens: number;
  total_tokens: number;
  request_count: number;
  error_count: number;
  attempts: number;
}

export interface HardStopState {
  active: boolean;
  reason: string | null;
  resets_at: number | null;
}

export interface AccountHealthMetrics {
  window_seconds: number;
  requests: number;
  successful_requests: number;
  failed_requests: number;
  tokens: number;
  requests_per_minute: number;
  tokens_per_minute: number;
  success_rate: number | null;
  error_rate: number | null;
  avg_latency_ms: number | null;
  slow_latency_ms: number | null;
}

export interface AccountMonitoring {
  id: number;
  active_requests: number;
  name: string;
  provider: string;
  enabled: boolean;
  is_active: boolean;
  connection_status: ConnectionStatus;
  last_success_at: number | null;
  last_error: string | null;
  last_error_at: number | null;
  last_status: number | null;
  last_latency_ms: number | null;
  health?: AccountHealthMetrics;
  configured: AccountConfiguredLimits;
  provider_published: ProviderPublishedLimits;
  observed: AccountObservedUsage;
  hard_stop: HardStopState;
  provider_cooldown_remaining_seconds: number;
}

export interface HealthCheckMonitoring {
  interval_seconds: number;
  enabled: boolean;
  scope: "active_account" | (string & {});
  last_run_at: number | null;
  last_status: number | null;
  last_error: string | null;
  last_success_at: number | null;
}

/** Explanatory policy copy returned by `/api/monitoring` (never invented limits). */
export interface LimitsPolicy {
  summary?: string;
  estimated_limits?: string;
  provider_published?: string;
  observed?: string;
  [key: string]: string | undefined;
}

export interface ActiveRequestDetail {
  request_id: number;
  account_id: number | null;
  account_name: string;
  provider: string;
  model: string;
  upstream_model: string;
  kind: RequestKind;
  stream: boolean;
  client?: string;
  started_at: number;
  elapsed_ms: number;
  attempts?: number;
}

export interface QueuedRequestDetail {
  request_id: number;
  account_id: number | null;
  account_name: string;
  provider: string;
  model: string;
  upstream_model: string;
  kind: RequestKind;
  stream: boolean;
  client?: string;
  started_at: number;
  queued_at: number;
  waited_ms: number;
  reason: string;
}

export interface LocalLlmActiveRequest {
  id: number;
  model: string;
  client: string;
  stream: boolean;
  started_at: number;
  elapsed_ms: number;
}

export interface LocalLlmMonitoringModel {
  name: string;
  available: boolean;
  active_requests: number;
  requests_5m: number;
  success_rate: number | null;
  last_request_at: number | null;
  error: string | null;
}

export interface LocalLlmConnectionApp {
  name: string;
  count: number;
}

export interface LocalLlmConnections {
  available: boolean;
  target_port: number | null;
  via_token_router: number;
  other_count: number;
  other_apps: LocalLlmConnectionApp[];
  remote_count: number;
  unknown_count: number;
  total: number;
}

export interface LocalLlmClientCount {
  name: string;
  requests_5m: number;
}

export interface LocalLlmMonitoring {
  gateway_url: string;
  ollama_url: string;
  active_requests: number;
  active_request_details: LocalLlmActiveRequest[];
  models: LocalLlmMonitoringModel[];
  clients: LocalLlmClientCount[];
  connections: LocalLlmConnections;
}

export interface MonitoringData {
  generated_at: number;
  /** Gateway admission settings (backend currently returns the full settings object). */
  gateway_limits: Settings;
  /** Always null — limits are never estimated. */
  estimated_limits: null;
  /** Explanatory policy strings from the backend. */
  limits_policy: LimitsPolicy | string;
  providers: ProviderMonitoring[];
  accounts: AccountMonitoring[];
  active_request_details: ActiveRequestDetail[];
  queued_request_details?: QueuedRequestDetail[];
  local_llm?: LocalLlmMonitoring;
  health_checks: HealthCheckMonitoring;
}

/* ------------------------------------------------------------------ */
/* History                                                             */
/* ------------------------------------------------------------------ */

export type RequestKind = "gateway" | "hermes_test" | "test" | "health" | (string & {});

export interface HistoryItem {
  id: number;
  timestamp: number;
  timestamp_iso: string | null;
  kind: RequestKind;
  model: string;
  upstream_model: string | null;
  provider: string | null;
  account_id: number | null;
  /** "acct-<id>" or "deleted". */
  account_identifier: string;
  account_name: string | null;
  client?: string;
  duration_ms: number | null;
  status: number;
  success: boolean;
  input_tokens: number;
  output_tokens: number;
  total_tokens: number;
  attempts: number;
  error: string | null;
  error_code: string | null;
  client_disconnected: boolean;
}

/** Resolved filter values echoed by `GET /api/history` (`start`/`end` are epoch seconds). */
export interface HistoryFilterEcho {
  provider: string | null;
  model: string | null;
  status: number | null;
  failed: boolean;
  kind: string | null;
  start: number | null;
  end: number | null;
}

/** Query parameters accepted by `GET /api/history` (and export). */
export interface HistoryQuery {
  provider?: string | null;
  model?: string | null;
  status?: number | null;
  failed?: boolean;
  kind?: string | null;
  /** Epoch seconds or ISO-8601. */
  start?: string | number | null;
  end?: string | number | null;
  limit?: number;
  offset?: number;
}

export interface HistoryResponse {
  items: HistoryItem[];
  total: number;
  limit: number;
  offset: number;
  filters: HistoryFilterEcho;
}

export interface HistoryFacets {
  providers: string[];
  models: string[];
  kinds: string[];
  statuses: number[];
}

export type ExportFormat = "csv" | "json";

export interface ExportResult {
  blob: Blob;
  filename: string;
  mediaType: string;
}

/* ------------------------------------------------------------------ */
/* Hermes integration                                                  */
/* ------------------------------------------------------------------ */

export interface HermesInfo {
  base_url: string;
  model: string;
  gateway_key_masked: string;
  upstream_model: string;
  provider: string;
  /** First active account without usage counters (backend `public_account(active_row)`). */
  active_account: PublicAccount | null;
  /** Number of enabled active accounts in the round-robin rotation. */
  active_account_count?: number;
  key_file: string;
  notes: string[];
}

/** Returned only by `POST /api/hermes/key`. Never persist or log this value. */
export interface HermesKeyResponse {
  gateway_key: string;
}

/* ------------------------------------------------------------------ */
/* Tests / health checks                                               */
/* ------------------------------------------------------------------ */

export interface TokenUsage {
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
}

/**
 * Summary returned by account test / hermes test / health check runs.
 * Successful runs include every field; `ok` and `status` are always present.
 */
export interface TestResult {
  ok: boolean;
  status: number;
  latency_ms?: number | null;
  model?: string | null;
  upstream_model?: string | null;
  content?: string | null;
  usage?: TokenUsage | null;
  error?: string | null;
  error_code?: string | null;
  attempts?: number;
  request_id?: number | null;
  account_id?: number | null;
  account_name?: string | null;
  provider?: string | null;
}

export interface MonitoringHealthCheckResponse {
  ran: boolean;
  result: TestResult | null;
  message?: string;
}

export interface GatewayStatusSnapshot {
  active_requests: number;
  queued_requests: number;
  active_by_account?: Record<string, number>;
  active_request_details?: ActiveRequestDetail[];
  queued_request_details?: QueuedRequestDetail[];
  cooldowns: Record<string, number>;
}

/* ------------------------------------------------------------------ */
/* System service / health                                             */
/* ------------------------------------------------------------------ */

export interface ServiceState {
  unit_name: string;
  installed: boolean;
  active: boolean;
  autostart_enabled: boolean;
  available: boolean;
}

export interface ServiceHealth {
  status: string;
  service: string;
  version: string;
  time: number | string;
}

export interface UpdateCommit {
  commit: string;
  subject: string;
}

export interface UpdateRepoStatus {
  app_dir: string;
  git_available: boolean;
  is_git_repo: boolean;
  repo_url: string | null;
  branch: string | null;
  current_commit: string | null;
  current_short: string | null;
  current_subject: string | null;
  remote_commit: string | null;
  remote_short: string | null;
  remote_subject: string | null;
  behind: number;
  ahead: number;
  dirty: boolean;
  dirty_files: number;
  update_available: boolean;
  can_update: boolean;
  commits: UpdateCommit[];
  checked_at: number;
  error: string | null;
}

export interface UpdateJob {
  running: boolean;
  phase: string;
  message: string;
  error: string | null;
  updated: boolean;
  restart_required: boolean;
  restarting: boolean;
  started_at: number | null;
  finished_at: number | null;
}

export interface UpdateStatusResponse {
  status: UpdateRepoStatus;
  job: UpdateJob;
}

export interface UpdateApplyResponse extends UpdateStatusResponse {
  started: boolean;
  message: string;
}

export interface UpdateChangelog {
  version: string;
  changes: string[];
  commits: UpdateCommit[];
  from_commit: string | null;
  to_commit: string | null;
  updated_at: number;
}

export interface UpdateChangelogResponse {
  changelog: UpdateChangelog | null;
}

/* ------------------------------------------------------------------ */
/* Notifications helper                                                */
/* ------------------------------------------------------------------ */

export interface ApiErrorPayload {
  detail?: unknown;
  error?: { message?: string; code?: string; type?: string } | string;
  message?: string;
}

/* ------------------------------------------------------------------ */
/* Proxy pool                                                          */
/* ------------------------------------------------------------------ */

export type ProxyPoolStatus = "healthy" | "untried" | "failing" | "cooldown" | "disabled";

export interface PoolProxy {
  id: number;
  display: string;
  scheme: string;
  host: string;
  port: number;
  enabled: boolean;
  status: ProxyPoolStatus;
  success_count: number;
  failure_count: number;
  consecutive_failures: number;
  last_used_at: number | null;
  last_success_at: number | null;
  last_failure_at: number | null;
  last_error: string | null;
  cooldown_until: number;
  created_at: number;
}

export interface ProxyPoolResponse {
  total: number;
  enabled: number;
  healthy: number;
  untried: number;
  failing: number;
  cooling_down: number;
  limit: number;
  offset: number;
  proxies: PoolProxy[];
  tor: {
    display: string;
    available: boolean;
  };
}

export interface ProxyImportResponse {
  added: number;
  duplicate: number;
  invalid: number;
  unsupported: number;
  total_lines: number;
  total: number;
}

export interface ProxyTestResult {
  id: number;
  display: string;
  ok: boolean;
  error: string | null;
  removed: boolean;
}

export interface ProxyTestJob {
  ok: boolean;
  job_id: string;
  running: boolean;
  total: number;
  done: number;
  working: number;
  removed: number;
  tested: number;
  results: ProxyTestResult[];
  check_url: string;
  generated_at: number;
  started_at: number;
  finished_at: number | null;
  error: string | null;
}

export interface ProxyTestStatusResponse {
  job: ProxyTestJob | null;
}

/* ------------------------------------------------------------------ */
/* Local Ollama models                                                 */
/* ------------------------------------------------------------------ */

export interface OllamaModel {
  name: string;
  size: number | null;
  modified_at: string | null;
  parameter_size: string | null;
  family: string | null;
  quantization_level: string | null;
}

export interface OllamaModelsResponse {
  available: boolean;
  url: string;
  openai_base_url: string;
  models: OllamaModel[];
  error: string | null;
}

/* Local AI (Ollama control & speed stats)                         */
/* ------------------------------------------------------------------ */

export interface LocalAiServiceState {
  unit_name: string;
  active: boolean;
  autostart_enabled: boolean;
  available: boolean;
}

export interface LocalAiSeriesPoint {
  ts: number;
  tokens_per_sec: number | null;
  requests: number;
}

export interface LocalAiModelStats {
  requests: number;
  avg_tokens_per_sec: number | null;
  max_tokens_per_sec: number | null;
  min_tokens_per_sec: number | null;
  current_tokens_per_min: number;
  peak_tokens_per_min: number;
  total_tokens: number;
  series: LocalAiSeriesPoint[];
}

export interface LocalAiAccountLink {
  id: number;
  name: string;
  enabled: boolean;
  is_active: boolean;
}

export interface LocalAiModel extends OllamaModel {
  stats: LocalAiModelStats;
  account: LocalAiAccountLink | null;
  active_requests: number;
}

export type LocalAiRangeMinutes = 15 | 60 | 1440;

export interface LocalAiStatusResponse {
  available: boolean;
  url: string;
  openai_base_url: string;
  error: string | null;
  service: LocalAiServiceState;
  range_minutes: LocalAiRangeMinutes;
  generated_at: number;
  models: LocalAiModel[];
}

export interface LocalAiServiceActionResponse {
  ok: boolean;
  service: LocalAiServiceState;
}

export interface LocalAiSettingsResponse {
  ok: boolean;
  url: string;
}

/* ------------------------------------------------------------------ */
/* LAN access and device stats                                        */
/* ------------------------------------------------------------------ */

export interface LanAddress {
  interface: string;
  ip: string;
}

export interface LanAccessState {
  enabled: boolean;
  local_client: boolean;
  port: number;
  hostname: string;
  addresses: LanAddress[];
  urls: string[];
  gateway_urls: string[];
  auto_disable_note: string;
  generated_at: number;
}

export interface HostCpuStats {
  usage_percent: number | null;
  temperature_c: number | null;
}

export interface HostMemoryStats {
  total_mb: number | null;
  used_mb: number | null;
  usage_percent: number | null;
}

export interface HostGpuStats {
  index: number;
  name: string;
  vendor: string;
  utilization_percent: number | null;
  memory_used_mb: number | null;
  memory_total_mb: number | null;
  temperature_c: number | null;
}

export interface HostStatsResponse {
  generated_at: number;
  cpu: HostCpuStats;
  memory: HostMemoryStats;
  gpus: HostGpuStats[];
}

/* Separate local LLM gateway and API                                 */
export interface LocalLlmConfig {
  model: string | null;
  effort: string;
  efforts: string[];
  context_length: number | null;
  max_tokens: number | null;
  available_models: string[];
}

export interface LocalLlmModel {
  name: string;
  size: number | null;
  modified_at: string | null;
  parameter_size: string | null;
  family: string | null;
  quantization_level: string | null;
  capabilities: string[];
  context_length: number | null;
  serving_context_length: number | null;
  max_tokens: number | null;
  efforts: string[];
  available: boolean;
  checked_at: number | null;
  error: string | null;
  stats: LocalAiModelStats;
  active_requests: number;
}

export interface LocalLlmDevice {
  ram_total_mb: number | null;
  ram_available_mb: number | null;
  vram_total_mb: number | null;
  vram_free_mb: number | null;
  usable_memory_mb: number | null;
  reserved_mb: number;
  gpus: { name: string; memory_total_mb: number | null }[];
  scanned_at: number;
}

export interface LocalLlmStatusResponse {
  available: boolean;
  url: string;
  openai_base_url: string;
  gateway_base_url: string;
  error: string | null;
  service: LocalAiServiceState;
  range_minutes: LocalAiRangeMinutes;
  generated_at: number;
  last_refresh_at: number | null;
  last_refresh_ok: boolean | null;
  last_refresh_error: string | null;
  device: LocalLlmDevice;
  config: LocalLlmConfig;
  models: LocalLlmModel[];
}

export interface LocalLlmRefreshResponse {
  ok: boolean;
  available: boolean;
  url: string;
  error: string | null;
  checked_at: number;
  device: LocalLlmDevice;
  models: LocalLlmModel[];
}

export interface LocalLlmConfigResponse {
  ok: boolean;
  config: LocalLlmConfig;
}

export interface LocalAiSetupJob {
  running?: boolean;
  phase?: string;
  message?: string;
  progress?: number | null;
  model?: string | null;
  error?: string | null;
  started_at?: number | null;
  finished_at?: number | null;
  updated_at?: number;
}

export interface LocalAiSetupStatus {
  available: boolean;
  url: string;
  binary_found: boolean;
  binary_path: string | null;
  needs_install: boolean;
  needs_start: boolean;
  needs_model: boolean;
  ready: boolean;
  model_count: number;
  default_model: string;
  error: string | null;
  job: LocalAiSetupJob;
}

/* Fan control                                                         */
export interface HostFan {
  id: string;
  name: string;
  chip: string;
  label: string | null;
  mode: "auto" | "manual" | "off";
  percent: number | null;
  rpm: number | null;
  temperature_c: number | null;
  controllable: boolean;
  auto_supported: boolean;
  has_pwm: boolean;
  source: string;
}

export interface FansResponse {
  generated_at: number;
  fans: HostFan[];
  controllable: boolean;
  setup_command: string;
  permission_hint: string | null;
  notes: string;
}
