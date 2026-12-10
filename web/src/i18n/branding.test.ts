// @vitest-environment jsdom
import { afterEach, describe, expect, it } from "vitest";

import { DEFAULT_BRANDING, readRuntimeBranding, withBranding } from "./branding";
import { en } from "./en";

function inject(value: unknown) {
  (window as { __HERMES_BRAND__?: unknown }).__HERMES_BRAND__ = value;
}

afterEach(() => {
  delete (window as { __HERMES_BRAND__?: unknown }).__HERMES_BRAND__;
});

describe("readRuntimeBranding", () => {
  it("falls back to the fork default when the server injected nothing", () => {
    expect(readRuntimeBranding()).toEqual({ name: "Zeus Agent", short: "ZA" });
  });

  it("reads an injected brand and trims it", () => {
    inject({ name: "  Hackerman 253 ", short: " H25 " });

    expect(readRuntimeBranding()).toEqual({ name: "Hackerman 253", short: "H25" });
  });

  it("falls back field by field for blank or non-string values", () => {
    inject({ name: "   ", short: 253 });

    expect(readRuntimeBranding()).toEqual(DEFAULT_BRANDING);
  });

  it("ignores a bootstrap value that is not an object", () => {
    inject("Hackerman");

    expect(readRuntimeBranding()).toEqual(DEFAULT_BRANDING);
  });
});

describe("withBranding", () => {
  it("substitutes app.brand and app.brandShort", () => {
    const branded = withBranding(en, { name: "Hackerman 253", short: "H25" });

    expect(branded.app.brand).toBe("Hackerman 253");
    expect(branded.app.brandShort).toBe("H25");
  });

  it("never mutates the shared translations object", () => {
    withBranding(en, { name: "Hackerman 253", short: "H25" });

    expect(en.app.brand).toBe("Zeus Agent");
    expect(en.app.brandShort).toBe("ZA");
  });

  it("leaves every other key untouched", () => {
    const branded = withBranding(en, { name: "Hackerman 253", short: "H25" });

    expect(branded.common).toBe(en.common);
    expect(branded.app.closeNavigation).toBe(en.app.closeNavigation);
  });

  it("returns the same object when the brand already matches", () => {
    expect(withBranding(en, DEFAULT_BRANDING)).toBe(en);
  });
});
