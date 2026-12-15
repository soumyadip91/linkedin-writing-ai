import { describe, expect, it } from "vitest";

import {
  canManage,
  formatRecall,
  linesToList,
  listToLines,
  regressionOf,
  statusTone,
  structuresToText,
  textToStructures,
  type Publication,
} from "./mastery";

describe("linesToList", () => {
  it("drops blank lines and trims", () => {
    expect(linesToList("  one \n\n two\n   ")).toEqual(["one", "two"]);
    expect(listToLines(["a", "b"])).toBe("a\nb");
    expect(listToLines(undefined)).toBe("");
  });
});

describe("structures", () => {
  it("round-trips the editable text form", () => {
    const text = structuresToText([{ name: "Thesis to implication", steps: ["Thesis", "Reasoning", "Implication"] }]);
    expect(text).toBe("Thesis to implication: Thesis > Reasoning > Implication");
    expect(textToStructures(text)).toEqual({
      structures: [{ name: "Thesis to implication", steps: ["Thesis", "Reasoning", "Implication"] }],
      error: null,
    });
  });

  it("explains malformed lines", () => {
    expect(textToStructures("No colon here").error).toMatch(/Name: step > step/);
    expect(textToStructures("Short: only one").error).toMatch(/at least two steps/);
  });
});

describe("status and permissions", () => {
  it("maps statuses to tones", () => {
    expect(statusTone("active")).toBe("success");
    expect(statusTone("blocked")).toBe("error");
    expect(statusTone("in_review")).toBe("info");
    expect(statusTone("superseded")).toBe("neutral");
  });

  it("shows the Skill Manager only with mastery.write", () => {
    expect(canManage({ permissions: ["mastery.read"] })).toBe(false);
    expect(canManage({ permissions: ["mastery.read", "mastery.write"] })).toBe(true);
    expect(canManage(undefined)).toBe(false);
  });
});

describe("regression report", () => {
  it("reads the stored JSON defensively", () => {
    const p = {
      regression: {
        candidate: { queries: [], evaluated: 3, mean_recall: 0.8333 },
        baseline: null,
        baseline_publication: null,
        regressions: [],
      },
    } as unknown as Publication;
    const r = regressionOf(p);
    expect(r.candidate?.evaluated).toBe(3);
    expect(formatRecall(r.candidate?.mean_recall)).toBe("83%");
    expect(formatRecall(null)).toBe("n/a");
    expect(regressionOf({ regression: {} } as unknown as Publication)).toEqual({
      candidate: null,
      baseline: null,
      baselineNumber: null,
      regressions: [],
    });
  });
});
