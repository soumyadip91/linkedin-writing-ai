import { describe, expect, it } from "vitest";

import { checkFile, formatBytes, isKeywordOnly, isProcessing, splitTags } from "./resources";

const ACCEPTED = [".docx", ".markdown", ".md", ".pdf", ".txt"];

describe("resource helpers", () => {
  it("pre-checks files by extension, emptiness and size", () => {
    expect(checkFile(new File(["x"], "a.PDF"), 10, ACCEPTED)).toEqual({ ok: true });
    expect(checkFile(new File(["x"], "macro.docm"), 10, ACCEPTED).ok).toBe(false);
    expect(checkFile(new File(["x"], "noext"), 10, ACCEPTED).ok).toBe(false);
    expect(checkFile(new File([], "empty.txt"), 10, ACCEPTED).message).toBe("The file is empty.");
    expect(checkFile(new File(["x".repeat(20)], "big.txt"), 10, ACCEPTED).message).toBe("Files can be at most 10 B.");
  });

  it("splits tags, trimming and removing case-insensitive duplicates", () => {
    expect(splitTags(" Pricing, saas ,pricing,, B2B  sales ")).toEqual(["Pricing", "saas", "B2B sales"]);
    expect(splitTags("")).toEqual([]);
  });

  it("formats sizes", () => {
    expect(formatBytes(512)).toBe("512 B");
    expect(formatBytes(2048)).toBe("2.0 KB");
    expect(formatBytes(25 * 1024 * 1024)).toBe("25.0 MB");
  });

  it("distinguishes processing, keyword-only and failed states", () => {
    expect(isProcessing("embedding")).toBe(true);
    expect(isProcessing("ready")).toBe(false);
    expect(isKeywordOnly({ processing_status: "failed", error_code: "embedding_not_configured" })).toBe(true);
    expect(isKeywordOnly({ processing_status: "failed", error_code: "no_text_layer" })).toBe(false);
  });
});
