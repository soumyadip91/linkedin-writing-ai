import { describe, expect, it } from "vitest";

import {
  budgetRows,
  formatUsd,
  isRunActive,
  mergeStream,
  runAngles,
  splitMarkers,
  stripMarkers,
  wordCount,
  type BudgetReport,
} from "./content";

describe("splitMarkers", () => {
  it("separates text from citation markers", () => {
    expect(splitMarkers("Growth doubled [C1]. See notes [R2].")).toEqual([
      { kind: "text", text: "Growth doubled " },
      { kind: "marker", marker: "C1" },
      { kind: "text", text: ". See notes " },
      { kind: "marker", marker: "R2" },
      { kind: "text", text: "." },
    ]);
  });

  it("returns plain text unchanged and ignores look-alike brackets", () => {
    expect(splitMarkers("No [X1] markers [c1] here")).toEqual([{ kind: "text", text: "No [X1] markers [c1] here" }]);
  });
});

describe("stripMarkers", () => {
  it("removes single and grouped markers with the space before them", () => {
    expect(stripMarkers("A fact [C1]. Two sources [C2, R3].\nNext line")).toBe("A fact. Two sources.\nNext line");
  });
});

describe("wordCount", () => {
  it("does not count markers", () => {
    expect(wordCount("One two [C1] three")).toBe(3);
    expect(wordCount("   ")).toBe(0);
  });
});

describe("formatUsd", () => {
  it("shows small amounts with four decimals", () => {
    expect(formatUsd("0.0042")).toBe("$0.0042");
    expect(formatUsd(1.5)).toBe("$1.50");
    expect(formatUsd(null)).toBe("$0.00");
    expect(formatUsd("abc")).toBe("–");
  });
});

describe("isRunActive", () => {
  it("treats queued, waiting, running and awaiting angle as active", () => {
    expect(["queued", "waiting_research", "running", "awaiting_angle"].every(isRunActive)).toBe(true);
    expect(["completed", "failed", "cancelled"].some(isRunActive)).toBe(false);
  });
});

describe("mergeStream", () => {
  it("uses the poll until the stream has data", () => {
    expect(mergeStream(null, "Hello")).toBe("Hello");
  });
  it("uses the stream when it is ahead of the poll", () => {
    expect(mergeStream("Hello wor", "Hello")).toBe("Hello wor");
  });
  it("uses the poll when the stream joined mid-way or was reset", () => {
    expect(mergeStream("lo world", "Hello world")).toBe("Hello world");
    expect(mergeStream("", "New text")).toBe("New text");
  });
});

describe("runAngles", () => {
  it("keeps only well-formed angles", () => {
    const good = {
      title: "T",
      thesis: "A thesis",
      perspective: "",
      hook: "",
      arguments: [],
      counterargument: "",
      examples: [],
      implication: "",
      sections: [{ purpose: "open", guidance: "", evidence: [] }],
    };
    expect(runAngles({ angles: [good, { title: "broken" }] })).toEqual([good]);
    expect(runAngles({ angles: null })).toEqual([]);
    expect(runAngles(undefined)).toEqual([]);
  });
});

describe("budgetRows", () => {
  it("labels slots and counts included and dropped items", () => {
    const report: BudgetReport = {
      content_type: "linkedin_post",
      target_tokens: 16000,
      ceiling_tokens: 24000,
      total_tokens: 1200,
      within_target: true,
      slots: {
        research: { budget: 2500, used: 900, included: ["C1", "C2"], dropped: [{ key: "C3", reason: "budget" }] },
        mystery: { budget: 10, used: 0, included: [], dropped: [] },
      },
    };
    expect(budgetRows(report)).toEqual([
      { slot: "research", label: "Research claims", used: 900, budget: 2500, included: 2, dropped: 1 },
      { slot: "mystery", label: "mystery", used: 0, budget: 10, included: 0, dropped: 0 },
    ]);
    expect(budgetRows(null)).toEqual([]);
  });
});
