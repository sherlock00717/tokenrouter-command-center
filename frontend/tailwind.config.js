/** @type {import('tailwindcss').Config} */
import animate from "tailwindcss-animate";

export default {
  darkMode: ["class"],
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    container: {
      center: true,
      padding: "1.5rem",
      screens: { "2xl": "1440px" },
    },
    extend: {
      colors: {
        border: "hsl(var(--border))",
        input: "hsl(var(--input))",
        ring: "hsl(var(--ring))",
        background: "hsl(var(--background))",
        foreground: "hsl(var(--foreground))",
        primary: {
          DEFAULT: "hsl(var(--primary))",
          foreground: "hsl(var(--primary-foreground))",
        },
        secondary: {
          DEFAULT: "hsl(var(--secondary))",
          foreground: "hsl(var(--secondary-foreground))",
        },
        destructive: {
          DEFAULT: "hsl(var(--destructive))",
          foreground: "hsl(var(--destructive-foreground))",
        },
        success: {
          DEFAULT: "hsl(var(--success))",
          foreground: "hsl(var(--success-foreground))",
        },
        warning: {
          DEFAULT: "hsl(var(--warning))",
          foreground: "hsl(var(--warning-foreground))",
        },
        violet: {
          DEFAULT: "hsl(var(--violet))",
          foreground: "hsl(var(--violet-foreground))",
        },
        muted: {
          DEFAULT: "hsl(var(--muted))",
          foreground: "hsl(var(--muted-foreground))",
        },
        accent: {
          DEFAULT: "hsl(var(--accent))",
          foreground: "hsl(var(--accent-foreground))",
        },
        popover: {
          DEFAULT: "hsl(var(--popover))",
          foreground: "hsl(var(--popover-foreground))",
        },
        card: {
          DEFAULT: "hsl(var(--card))",
          foreground: "hsl(var(--card-foreground))",
        },
        panel: {
          DEFAULT: "hsl(var(--panel))",
          elevated: "hsl(var(--panel-elevated))",
        },
      },
      fontFamily: {
        sans: ["Inter Variable", "Inter", "ui-sans-serif", "system-ui", "sans-serif"],
        mono: ["JetBrains Mono Variable", "JetBrains Mono", "ui-monospace", "SFMono-Regular", "monospace"],
      },
      borderRadius: {
        lg: "var(--radius)",
        md: "calc(var(--radius) - 2px)",
        sm: "calc(var(--radius) - 4px)",
        xl: "calc(var(--radius) + 4px)",
        "2xl": "calc(var(--radius) + 10px)",
      },
      boxShadow: {
        panel: "0 1px 0 0 hsl(210 40% 96% / 0.04) inset, 0 12px 40px -12px rgb(0 0 0 / 0.65)",
        "panel-hover": "0 1px 0 0 hsl(210 40% 96% / 0.06) inset, 0 16px 48px -12px rgb(0 0 0 / 0.75), 0 0 0 1px hsl(188 86% 53% / 0.12)",
        glow: "0 0 0 1px hsl(188 86% 53% / 0.25), 0 0 32px -6px hsl(188 86% 53% / 0.45)",
        "glow-sm": "0 0 20px -4px hsl(188 86% 53% / 0.45)",
        "glow-success": "0 0 20px -4px hsl(160 84% 39% / 0.5)",
        "glow-rose": "0 0 20px -4px hsl(350 89% 60% / 0.45)",
        "glow-violet": "0 0 24px -6px hsl(258 90% 66% / 0.5)",
        "inner-line": "inset 0 1px 0 0 hsl(210 40% 96% / 0.05)",
      },
      backgroundImage: {
        "grid-faint":
          "linear-gradient(to right, hsl(215 30% 60% / 0.055) 1px, transparent 1px), linear-gradient(to bottom, hsl(215 30% 60% / 0.055) 1px, transparent 1px)",
        "gradient-primary": "linear-gradient(135deg, hsl(188 86% 53%) 0%, hsl(199 89% 48%) 50%, hsl(258 90% 66%) 100%)",
        "gradient-panel": "linear-gradient(180deg, hsl(220 40% 9% / 0.9) 0%, hsl(222 44% 6% / 0.92) 100%)",
        "gradient-text": "linear-gradient(120deg, hsl(213 31% 95%) 10%, hsl(188 86% 70%) 55%, hsl(258 90% 78%) 100%)",
      },
      backgroundSize: {
        grid: "44px 44px",
      },
      keyframes: {
        "fade-in": {
          from: { opacity: "0" },
          to: { opacity: "1" },
        },
        "fade-out": {
          from: { opacity: "1" },
          to: { opacity: "0" },
        },
        "slide-up": {
          from: { opacity: "0", transform: "translateY(10px)" },
          to: { opacity: "1", transform: "translateY(0)" },
        },
        "slide-down": {
          from: { opacity: "0", transform: "translateY(-8px)" },
          to: { opacity: "1", transform: "translateY(0)" },
        },
        "slide-in-right": {
          from: { opacity: "0", transform: "translateX(14px)" },
          to: { opacity: "1", transform: "translateX(0)" },
        },
        "scale-in": {
          from: { opacity: "0", transform: "scale(0.97)" },
          to: { opacity: "1", transform: "scale(1)" },
        },
        "live-pulse": {
          "0%, 100%": { opacity: "1", boxShadow: "0 0 0 0 hsl(160 84% 39% / 0.55)" },
          "50%": { opacity: "0.85", boxShadow: "0 0 0 5px hsl(160 84% 39% / 0)" },
        },
        "live-ring": {
          "0%": { transform: "scale(0.8)", opacity: "0.8" },
          "100%": { transform: "scale(2.4)", opacity: "0" },
        },
        "cyan-pulse": {
          "0%, 100%": { opacity: "1" },
          "50%": { opacity: "0.45" },
        },
        shimmer: {
          "100%": { transform: "translateX(100%)" },
        },
        "spin-slow": {
          to: { transform: "rotate(360deg)" },
        },
        "float-glow": {
          "0%, 100%": { opacity: "0.55", transform: "translate3d(0,0,0) scale(1)" },
          "50%": { opacity: "0.8", transform: "translate3d(0,-12px,0) scale(1.04)" },
        },
        "accordion-down": {
          from: { height: "0" },
          to: { height: "var(--radix-accordion-content-height)" },
        },
        "accordion-up": {
          from: { height: "var(--radix-accordion-content-height)" },
          to: { height: "0" },
        },
        "progress-indeterminate": {
          "0%": { transform: "translateX(-100%)" },
          "100%": { transform: "translateX(300%)" },
        },
        "dash-flow": {
          to: { strokeDashoffset: "-24" },
        },
      },
      animation: {
        "fade-in": "fade-in 0.35s ease-out both",
        "fade-out": "fade-out 0.2s ease-in both",
        "slide-up": "slide-up 0.4s cubic-bezier(0.16, 1, 0.3, 1) both",
        "slide-down": "slide-down 0.25s cubic-bezier(0.16, 1, 0.3, 1) both",
        "slide-in-right": "slide-in-right 0.35s cubic-bezier(0.16, 1, 0.3, 1) both",
        "scale-in": "scale-in 0.2s cubic-bezier(0.16, 1, 0.3, 1) both",
        "live-pulse": "live-pulse 2.2s ease-in-out infinite",
        "live-ring": "live-ring 1.8s cubic-bezier(0.2, 0.6, 0.4, 1) infinite",
        "cyan-pulse": "cyan-pulse 1.6s ease-in-out infinite",
        shimmer: "shimmer 1.8s infinite",
        "spin-slow": "spin-slow 14s linear infinite",
        "float-glow": "float-glow 9s ease-in-out infinite",
        "accordion-down": "accordion-down 0.2s ease-out",
        "accordion-up": "accordion-up 0.2s ease-out",
        "progress-indeterminate": "progress-indeterminate 1.4s ease-in-out infinite",
        "dash-flow": "dash-flow 1.2s linear infinite",
      },
    },
  },
  plugins: [animate],
};
