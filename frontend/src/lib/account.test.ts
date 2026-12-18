import { describe, expect, it } from "vitest";

import { formatBytes, libraryHref, libraryParams, libraryStatusLabel, meterPercent, meterTone } from "./account";

describe("libraryHref", () => {
  it("opens each kind of item on its own page", () => {
    expect(libraryHref({ type: "draft", id: "d1" })).toBe("/studio/drafts/d1");
    expect(libraryHref({ type: "research", id: "r1" })).toBe("/research/r1");
    expect(libraryHref({ type: "project", id: "p1" })).toBe("/studio");
  });
});

describe("libraryParams", () => {
  it("drops empty filters and turns dates into whole UTC days", () => {
    expect(libraryParams({ q: "  ", type: undefined })).toEqual({ limit: 20, offset: 0 });
    expect(libraryParams({ type: "draft", q: " pricing ", from: "2026-12-01", to: "2026-12-18", offset: 40 })).toEqual({
      type: "draft",
      q: "pricing",
      from: "2026-12-01T00:00:00Z",
      to: "2026-12-18T23:59:59Z",
      limit: 20,
      offset: 40,
    });
  });
});

describe("meters", () => {
  it("reports the share used and warns near the limit", () => {
    expect(meterPercent({ used: 50, limit: 200 })).toBe(25);
    expect(meterTone({ used: 50, limit: 200 })).toBe("ok");
    expect(meterTone({ used: 170, limit: 200 })).toBe("warning");
    expect(meterTone({ used: 200, limit: 200 })).toBe("full");
    expect(meterPercent({ used: 500, limit: 200 })).toBe(100);
    expect(meterPercent({ used: 0, limit: 0 })).toBe(100);
  });
});

describe("formatBytes", () => {
  it("uses binary units", () => {
    expect(formatBytes(0)).toBe("0 B");
    expect(formatBytes(1536)).toBe("1.5 KB");
    expect(formatBytes(5 * 1024 * 1024 * 1024)).toBe("5.0 GB");
    expect(formatBytes(25 * 1024 * 1024)).toBe("25 MB");
  });
});

describe("libraryStatusLabel", () => {
  it("labels known statuses and falls back to the raw value", () => {
    expect(libraryStatusLabel({ type: "research", status: "fetching" })).toBe("Reading sources");
    expect(libraryStatusLabel({ type: "draft", status: "final" })).toBe("Final");
    expect(libraryStatusLabel({ type: "project", status: "unknown" })).toBe("unknown");
  });
});
