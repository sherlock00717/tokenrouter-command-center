/** Static product constants shared across the console. */
export const APP_NAME = "TokenRouter Command Center";
/** Read from the repository-root VERSION file at build time. */
export const APP_VERSION: string = __APP_VERSION__;

export const GATEWAY_BASE_URL = "http://127.0.0.1:4000";
export const GATEWAY_ENDPOINT = "http://127.0.0.1:4000/v1";
export const GATEWAY_KEY_FILE = "~/.local/share/tokenrouter-command-center/gateway.key";
export const APP_DATA_DIR = "~/.local/share/tokenrouter-command-center";
export const SYSTEMD_UNIT = "tokenrouter-command-center.service";
