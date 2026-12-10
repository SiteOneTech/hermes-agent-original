import type { Translations } from "./types";

/** Dashboard brand: display name plus the <=3-char abbreviation used in badges. */
export interface Branding {
  name: string;
  short: string;
}

/** This fork's brand — what the UI shows when the host configures no override. */
export const DEFAULT_BRANDING: Branding = { name: "Zeus Agent", short: "ZA" };

// Injected into index.html per request by hermes_cli/dashboard_branding.py, so one bundle can
// serve a fork's derived agents. Fields typed ``unknown``: the page is the server's, but a
// stale or hand-edited bootstrap must not put non-strings into the UI.
declare global {
  interface Window {
    __HERMES_BRAND__?: { name?: unknown; short?: unknown };
  }
}

function text(value: unknown): string {
  return typeof value === "string" ? value.trim() : "";
}

/** The server-injected brand, falling back field by field to {@link DEFAULT_BRANDING}. */
export function readRuntimeBranding(): Branding {
  const injected = typeof window === "undefined" ? undefined : window.__HERMES_BRAND__;
  if (!injected || typeof injected !== "object") return DEFAULT_BRANDING;
  return {
    name: text(injected.name) || DEFAULT_BRANDING.name,
    short: text(injected.short) || DEFAULT_BRANDING.short,
  };
}

/**
 * ``t`` with ``app.brand`` / ``app.brandShort`` replaced by ``branding``.
 *
 * Copies rather than mutates: the per-locale translation objects are module singletons shared
 * by every consumer. Returns ``t`` untouched when the brand already matches, so an
 * unconfigured host keeps a stable identity for memo/effect dependencies.
 */
export function withBranding(t: Translations, branding: Branding): Translations {
  if (t.app.brand === branding.name && t.app.brandShort === branding.short) return t;
  return { ...t, app: { ...t.app, brand: branding.name, brandShort: branding.short } };
}
