import {
  Activity,
  Bot,
  Cpu,
  Gauge,
  History as HistoryIcon,
  LayoutDashboard,
  Network,
  Server,
  Settings,
  type LucideIcon,
} from "lucide-react";

export interface NavItem {
  to: string;
  label: string;
  icon: LucideIcon;
  /** Match the path exactly (needed for the index route). */
  end?: boolean;
  /** Short description used in tooltips / drawer subtitles. */
  description?: string;
}

export interface NavSection {
  label: string;
  items: NavItem[];
}

/** Sidebar information architecture (matches docs/CONTRACT.md). */
export const NAV_SECTIONS: NavSection[] = [
  {
    label: "Overview",
    items: [
      {
        to: "/",
        label: "Dashboard",
        icon: LayoutDashboard,
        end: true,
        description: "Live traffic, tokens and latency",
      },
    ],
  },
  {
    label: "Gateway",
    items: [
      { to: "/accounts", label: "Accounts", icon: Server, description: "Upstream providers & routing" },
      { to: "/proxies", label: "Proxy Pool", icon: Network, description: "Automatic proxy selection & rotation" },
      { to: "/monitoring", label: "Monitoring", icon: Activity, description: "Provider health & limits" },
      { to: "/local-ai", label: "Local AI", icon: Cpu, description: "Local LLM gateway, models, effort & speed" },
    ],
  },
  {
    label: "Traffic",
    items: [
      { to: "/history", label: "Request History", icon: HistoryIcon, description: "Completed request log" },
    ],
  },
  {
    label: "Integrations",
    items: [
      { to: "/hermes", label: "Hermes", icon: Bot, description: "Local gateway connection" },
    ],
  },
  {
    label: "System",
    items: [
      { to: "/device", label: "Device", icon: Gauge, description: "CPU, GPU, memory and temperature" },
      { to: "/settings", label: "Settings", icon: Settings, description: "Limits, retries, LAN access & service" },
    ],
  },
];

const PAGE_TITLES: Record<string, string> = {
  "/": "Dashboard",
  "/accounts": "Accounts",
  "/proxies": "Proxy Pool",
  "/monitoring": "Monitoring",
  "/local-ai": "Local AI",
  "/device": "Device",
  "/history": "Request History",
  "/hermes": "Hermes",
  "/settings": "Settings",
  "/login": "Sign in",
  "/auth": "Signing in",
};

/** Resolve the topbar title from a pathname (falls back to "Not found"). */
export function pageTitleForPath(pathname: string): string {
  const normalized = pathname.length > 1 ? pathname.replace(/\/+$/, "") : pathname;
  if (PAGE_TITLES[normalized]) return PAGE_TITLES[normalized];
  for (const section of NAV_SECTIONS) {
    for (const item of section.items) {
      if (item.to !== "/" && normalized.startsWith(`${item.to}/`)) return item.label;
    }
  }
  return "Page not found";
}
