import { describe, expect, it } from "vitest";

import {
  groupByLayer,
  segmentsWithQuotes,
  thresholdProgress,
  wordCount,
  type DnaObservation,
} from "./dna";

const THRESHOLDS = {
  min_samples: 3,
  min_words: 800,
  established_samples: 8,
  established_words: 3000,
};

describe("Writing DNA helpers", () => {
  it("counts words including contractions", () => {
    expect(wordCount("I don't think it's 2026 yet — right?")).toBe(7);
    expect(wordCount("")).toBe(0);
  });

  it("measures progress towards the next status", () => {
    expect(
      thresholdProgress({ samples: 1, words: 400 }, THRESHOLDS, "insufficient"),
    ).toEqual({
      target: "provisional",
      samples: 1 / 3,
      words: 0.5,
    });
    const provisional = thresholdProgress(
      { samples: 4, words: 6000 },
      THRESHOLDS,
      "provisional",
    );
    expect(provisional.target).toBe("established");
    expect(provisional.samples).toBe(0.5);
    expect(provisional.words).toBe(1);
  });

  it("splits a body into own and quoted segments, ignoring overlapping spans", () => {
    const body = 'Intro. "Quoted words here" and mine.';
    const segments = segmentsWithQuotes(body, [
      { start: 7, end: 26, kind: "quotation" },
      { start: 10, end: 12, kind: "quotation" },
    ]);
    expect(segments.map((s) => s.text).join("")).toBe(body);
    expect(segments).toEqual([
      { text: "Intro. ", quoted: false },
      { text: '"Quoted words here"', quoted: true, kind: "quotation" },
      { text: " and mine.", quoted: false },
    ]);
  });

  it("groups observations by layer in a fixed order", () => {
    const obs = (layer: string, key: string) =>
      ({ layer, key }) as DnaObservation;
    const groups = groupByLayer([
      obs("stylistic", "a"),
      obs("formatting", "b"),
      obs("stylistic", "c"),
    ]);
    expect(
      groups.map(([layer, items]) => [layer, items.map((o) => o.key)]),
    ).toEqual([
      ["formatting", ["b"]],
      ["stylistic", ["a", "c"]],
    ]);
  });
});
