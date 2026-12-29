import * as React from "react";
import { useNavigate } from "react-router-dom";
import { SplashScreen } from "@/components/layout/SplashScreen";
import { ApiError, UNAUTHORIZED_EVENT, authApi, isApiError } from "@/lib/api";
import type { AuthUser } from "@/lib/types";
import { getErrorMessage } from "@/lib/utils";

export type AuthStatus = "checking" | "authenticated" | "unauthenticated";

export interface AuthContextValue {
  status: AuthStatus;
  /** Normalized authenticated user (null when unauthenticated/checking). */
  user: AuthUser | null;
  /** Last auth error (failed login, expired launcher ticket, expired session). */
  error: string | null;
  isAuthenticated: boolean;
  checking: boolean;
  /** Sign in with the local gateway key. Rejects (and sets `error`) on failure. */
  login: (key: string) => Promise<void>;
  /** Revoke the local session and reset state. Never rejects. */
  logout: () => Promise<void>;
  /** Re-check `/api/auth/me`; resolves true when authenticated. */
  refresh: () => Promise<boolean>;
  /** Clear the displayed auth error. */
  clearError: () => void;
}

const AuthContext = React.createContext<AuthContextValue | null>(null);

const SESSION_EXPIRED_MESSAGE =
  "Your session has expired. Enter your gateway key to sign in again.";
const TICKET_EXPIRED_MESSAGE =
  "This sign-in link is invalid or has expired. Enter your gateway key to sign in instead.";

interface AuthState {
  status: AuthStatus;
  user: AuthUser | null;
  error: string | null;
}

function toAuthUser(me: {
  method: string;
  expires_at: number | null;
  key_file: string | null;
}, fallbackExpiresAt: number | null = null): AuthUser {
  return {
    method: me.method,
    expires_at: me.expires_at ?? fallbackExpiresAt,
    key_file: me.key_file ?? null,
  };
}

/**
 * Fetch `me` after session creation to populate key_file/method. Failures are
 * non-fatal: the session cookie is already set.
 */
async function resolveUser(expiresAt: number | null): Promise<AuthUser> {
  try {
    const me = await authApi.me();
    return toAuthUser(me, expiresAt);
  } catch {
    return { method: "session", expires_at: expiresAt, key_file: null };
  }
}

export interface AuthProviderProps {
  children: React.ReactNode;
}

/**
 * Auth lifecycle for the console:
 * 1. If the URL carries `?ticket=…` (launcher deep link, `/auth?ticket=…`),
 *    exchange it once for an HttpOnly session cookie, strip the ticket from
 *    the address bar, then enter the app. The ticket is never stored.
 * 2. Otherwise call `GET /api/auth/me` to restore an existing cookie session.
 * 3. A `401` from any API call dispatches `trcc:unauthorized`; an authenticated
 *    session is reset to unauthenticated with an explanatory message.
 *
 * While checking, a polished splash is rendered instead of the routes.
 * Secrets are never logged or persisted in browser storage.
 */
export function AuthProvider({ children }: AuthProviderProps) {
  const navigate = useNavigate();
  const startedRef = React.useRef(false);
  const [bootMessage] = React.useState(() =>
    typeof window !== "undefined" && new URLSearchParams(window.location.search).has("ticket")
      ? "Verifying launcher ticket"
      : "Checking local session",
  );
  const [state, setState] = React.useState<AuthState>(() => ({
    // Initial probe: either exchange a launcher ticket or check /auth/me.
    status: "checking",
    user: null,
    error: null,
  }));

  // Listen for 401s raised anywhere in the API layer.
  React.useEffect(() => {
    const onUnauthorized = () => {
      setState((prev) => {
        // Only an active authenticated session is "expired". Initial probe and
        // failed login attempts handle their own 401s without a toast-worthy error.
        if (prev.status !== "authenticated") return prev;
        return { status: "unauthenticated", user: null, error: SESSION_EXPIRED_MESSAGE };
      });
    };
    window.addEventListener(UNAUTHORIZED_EVENT, onUnauthorized);
    return () => window.removeEventListener(UNAUTHORIZED_EVENT, onUnauthorized);
  }, []);

  // Initial bootstrap: exchange launcher ticket or probe the session cookie.
  React.useEffect(() => {
    // StrictMode double-invokes effects in dev; only ever run bootstrap once so a
    // single-use launcher ticket is never sent twice.
    if (startedRef.current) return;
    startedRef.current = true;

    const bootstrap = async () => {
      const url = new URL(window.location.href);
      const ticket = url.searchParams.get("ticket");

      if (ticket) {
        // Strip the ticket from the address bar / history before any await.
        window.history.replaceState(null, "", "/auth");
        try {
          const session = await authApi.exchange(ticket);
          const user = await resolveUser(session?.expires_at ?? null);
          setState({ status: "authenticated", user, error: null });
          navigate("/", { replace: true });
        } catch (err) {
          const message =
            isApiError(err) && err.status === 401 ? TICKET_EXPIRED_MESSAGE : getErrorMessage(err);
          setState({ status: "unauthenticated", user: null, error: message });
          navigate("/login", { replace: true });
        }
        return;
      }

      try {
        const me = await authApi.me();
        setState({ status: "authenticated", user: toAuthUser(me), error: null });
      } catch (err) {
        if (isApiError(err) && (err.status === 401 || err.status === 403)) {
          // Normal "no session yet" case — stay quiet on the login screen.
          setState({ status: "unauthenticated", user: null, error: null });
        } else {
          const message =
            err instanceof ApiError
              ? err.message
              : "Unable to reach the local TokenRouter service. Make sure it is running, then try again.";
          setState({ status: "unauthenticated", user: null, error: message });
        }
      }
    };

    void bootstrap();
    // Intentionally no cleanup: the single bootstrap must finish even under
    // StrictMode's simulated unmount/remount so we never hang on the splash.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const login = React.useCallback(async (key: string) => {
    setState((prev) => ({ ...prev, error: null }));
    try {
      const session = await authApi.login(key);
      const user = await resolveUser(session?.expires_at ?? null);
      setState({ status: "authenticated", user, error: null });
    } catch (err) {
      const message = isApiError(err)
        ? err.message
        : "Unable to sign in. Make sure the service is running and try again.";
      setState({ status: "unauthenticated", user: null, error: message });
      throw err;
    }
  }, []);

  const logout = React.useCallback(async () => {
    try {
      await authApi.logout();
    } catch {
      // Even if revocation fails (expired cookie, service restarted), drop local state.
    }
    setState({ status: "unauthenticated", user: null, error: null });
  }, []);

  const refresh = React.useCallback(async (): Promise<boolean> => {
    try {
      const me = await authApi.me();
      setState({ status: "authenticated", user: toAuthUser(me), error: null });
      return true;
    } catch (err) {
      if (isApiError(err) && (err.status === 401 || err.status === 403)) {
        setState({ status: "unauthenticated", user: null, error: null });
      } else if (!isApiError(err)) {
        setState({ status: "unauthenticated", user: null, error: getErrorMessage(err) });
      }
      return false;
    }
  }, []);

  const clearError = React.useCallback(() => {
    setState((prev) => (prev.error ? { ...prev, error: null } : prev));
  }, []);

  const value = React.useMemo<AuthContextValue>(
    () => ({
      status: state.status,
      user: state.user,
      error: state.error,
      isAuthenticated: state.status === "authenticated",
      checking: state.status === "checking",
      login,
      logout,
      refresh,
      clearError,
    }),
    [state.status, state.user, state.error, login, logout, refresh, clearError],
  );

  return (
    <AuthContext.Provider value={value}>
      {state.status === "checking" ? (
        <SplashScreen message={bootMessage} />
      ) : (
        children
      )}
    </AuthContext.Provider>
  );
}

/** Access the auth context. Must be used inside `<AuthProvider>`. */
export function useAuth(): AuthContextValue {
  const ctx = React.useContext(AuthContext);
  if (!ctx) {
    throw new Error("useAuth must be used within an AuthProvider");
  }
  return ctx;
}

export { AuthContext };
