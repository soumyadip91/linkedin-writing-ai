import { describe, expect, it } from "vitest";

import {
  briefGaps,
  briefItems,
  briefSummary,
  countByStatus,
  formatValue,
  hostOf,
  isActive,
  parseQuestions,
  sessionTone,
  type ResearchClaim,
} from "./research";

describe("parseQuestions", () => {
  it("trims, drops blanks and duplicates, and caps at five", () => {
    expect(parseQuestions("  What works? \n\nwhat works?\nWhy  now?")).toEqual([
      "What works?",
      "Why now?",
    ]);
    expect(parseQuestions("a\nb\nc\nd\ne\nf\ng")).toHaveLength(5);
  });
});

describe("brief helpers", () => {
  it("keeps only well-formed items", () => {
    const content = {
      summary: { text: "S", claim_ids: [1] },
      key_findings: [{ text: "ok", claim_ids: [1] }, { text: 5 }, null, "x"],
      gaps: ["gap", 3],
    };
    expect(briefItems(content, "key_findings")).toEqual([
      { text: "ok", claim_ids: [1] },
    ]);
    expect(briefItems(content, "missing")).toEqual([]);
    expect(briefSummary(content)?.text).toBe("S");
    expect(briefSummary({ summary: null })).toBeNull();
    expect(briefGaps(content)).toEqual(["gap"]);
  });
});

describe("formatValue", () => {
  it("formats percentages and units", () => {
    expect(formatValue({ value: 42, unit: "percent" })).toBe("42%");
    expect(formatValue({ value: 1.5, unit: "usd" })).toBe("1.5 usd");
    expect(formatValue({ value: 3.25, unit: null })).toBe("3.25");
    expect(formatValue({ value: null, unit: "percent" })).toBeNull();
  });
});

describe("status helpers", () => {
  it("knows active states and tones", () => {
    expect(isActive("fetching")).toBe(true);
    expect(isActive("completed")).toBe(false);
    expect(sessionTone("failed")).toBe("error");
    expect(sessionTone("analyzing")).toBe("info");
  });

  it("counts claims by status", () => {
    const claims = [
      { status: "supported" },
      { status: "supported" },
      { status: "unverified" },
    ] as ResearchClaim[];
    expect(countByStatus(claims)).toEqual({
      supported: 2,
      single_source: 0,
      conflicting: 0,
      outdated: 0,
      unverified: 1,
    });
  });

  it("extracts hosts safely", () => {
    expect(hostOf("https://www.bls.gov/x")).toBe("bls.gov");
    expect(hostOf("not a url")).toBe("not a url");
  });
});
