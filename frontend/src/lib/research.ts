"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, unwrap, type Schemas } from "./api/client";

export type ResearchStatus = Schemas["ResearchStatusOut"];
export type ResearchSession = Schemas["ResearchSessionOut"];
export type ResearchDetail = Schemas["ResearchSessionDetailOut"];
export type ResearchSource = Schemas["ResearchSourceOut"];
export type ResearchClaim = Schemas["ResearchClaimOut"];
export type Evidence = Schemas["ResearchEvidenceOut"];
export type RunIn = Schemas["ResearchRunIn"];
export type Depth = NonNullable<RunIn["depth"]>;
export type ClaimStatus =
  | "supported"
  | "single_source"
  | "conflicting"
  | "unverified"
  | "outdated";

type Tone = "neutral" | "info" | "success" | "warning" | "error";

export const ACTIVE_STATUSES = [
  "queued",
  "planning",
  "searching",
  "fetching",
  "analyzing",
  "synthesizing",
];

export const SESSION_STATUS_LABELS: Record<string, string> = {
  queued: "Queued",
  planning: "Planning",
  searching: "Searching",
  fetching: "Reading sources",
  analyzing: "Verifying claims",
  synthesizing: "Writing brief",
  completed: "Completed",
  failed: "Failed",
  cancelled: "Cancelled",
};

export const CLAIM_STATUS: Record<
  ClaimStatus,
  { label: string; tone: Tone; help: string }
> = {
  supported: {
    label: "Supported",
    tone: "success",
    help: "Quote verified in two independent sources, or in one primary source.",
  },
  single_source: {
    label: "Single source",
    tone: "info",
    help: "Quote verified in one source only. Attribute it when you use it.",
  },
  conflicting: {
    label: "Conflicting",
    tone: "warning",
    help: "Verified sources report different values. Present the disagreement.",
  },
  outdated: {
    label: "Outdated",
    tone: "warning",
    help: "The newest supporting source is more than three years old.",
  },
  unverified: {
    label: "Unverified",
    tone: "error",
    help: "The quote was not found in the source text. Do not use it as fact.",
  },
};

export const CLAIM_TYPE_LABELS: Record<string, string> = {
  fact: "Fact",
  statistic: "Statistic",
  quote: "Quote",
  interpretation: "Interpretation",
  hypothesis: "Hypothesis",
  opinion: "Opinion",
};

export const TIER_LABELS: Record<number, { label: string; tone: Tone }> = {
  1: { label: "Primary", tone: "success" },
  2: { label: "Established", tone: "info" },
  3: { label: "General", tone: "neutral" },
  4: { label: "User-generated", tone: "warning" },
};

export const FETCH_LABELS: Record<string, string> = {
  pending: "Not read",
  fetched: "Read",
  failed: "Could not read",
  blocked: "Blocked",
  skipped: "Skipped",
};

export const RECENCY_OPTIONS: { value: string; label: string }[] = [
  { value: "", label: "Any time" },
  { value: "30", label: "Last month" },
  { value: "365", label: "Last year" },
  { value: "1095", label: "Last 3 years" },
];

export const BRIEF_SECTIONS = [
  ["key_findings", "Key findings"],
  ["perspectives", "Perspectives"],
  ["arguments", "Arguments you could make"],
  ["content_angles", "Content angles"],
] as const;

export type BriefItem = { text: string; claim_ids: number[] };

export function isActive(status: string): boolean {
  return ACTIVE_STATUSES.includes(status);
}

export function sessionTone(status: string): Tone {
  if (status === "completed") return "success";
  if (status === "failed") return "error";
  if (status === "cancelled") return "neutral";
  return "info";
}

/** One question per line; blank lines dropped, duplicates removed, at most five. */
export function parseQuestions(text: string): string[] {
  const seen = new Set<string>();
  const out: string[] = [];
  for (const line of text.split("\n")) {
    const q = line.trim().replace(/\s+/g, " ");
    if (q && !seen.has(q.toLowerCase())) {
      seen.add(q.toLowerCase());
      out.push(q);
    }
  }
  return out.slice(0, 5);
}

/** Brief items from the stored brief content, ignoring anything malformed. */
export function briefItems(
  content: Record<string, unknown> | undefined,
  section: string,
): BriefItem[] {
  const raw = content?.[section];
  if (!Array.isArray(raw)) return [];
  return raw.filter(
    (i): i is BriefItem =>
      typeof i === "object" &&
      i !== null &&
      typeof (i as BriefItem).text === "string" &&
      Array.isArray((i as BriefItem).claim_ids),
  );
}

export function briefSummary(
  content: Record<string, unknown> | undefined,
): BriefItem | null {
  const s = content?.summary as BriefItem | null | undefined;
  return s && typeof s.text === "string" && Array.isArray(s.claim_ids)
    ? s
    : null;
}

export function briefGaps(
  content: Record<string, unknown> | undefined,
): string[] {
  const raw = content?.gaps;
  return Array.isArray(raw)
    ? raw.filter((g): g is string => typeof g === "string")
    : [];
}

export function formatValue(
  claim: Pick<ResearchClaim, "value" | "unit">,
): string | null {
  if (claim.value === null || claim.value === undefined) return null;
  const value = Number.isInteger(claim.value)
    ? claim.value.toString()
    : claim.value.toFixed(2).replace(/\.?0+$/, "");
  if (claim.unit === "percent") return `${value}%`;
  return claim.unit ? `${value} ${claim.unit}` : value;
}

export function countByStatus(
  claims: ResearchClaim[],
): Record<ClaimStatus, number> {
  const counts: Record<ClaimStatus, number> = {
    supported: 0,
    single_source: 0,
    conflicting: 0,
    outdated: 0,
    unverified: 0,
  };
  for (const c of claims) counts[c.status as ClaimStatus] += 1;
  return counts;
}

export function hostOf(url: string): string {
  try {
    return new URL(url).hostname.replace(/^www\./, "");
  } catch {
    return url;
  }
}

// ---------------------------------------------------------------------------------------------- hooks

export function useResearchStatus() {
  return useQuery({
    queryKey: ["research", "status"],
    queryFn: () => unwrap(api.GET("/api/v1/research/status")),
  });
}

export function useResearchHistory() {
  return useQuery({
    queryKey: ["research", "list"],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/research", { params: { query: { limit: 100 } } }),
      ),
    refetchInterval: (query) =>
      query.state.data?.some((s) => isActive(s.status)) ? 3000 : false,
  });
}

export function useResearch(id: string) {
  return useQuery({
    queryKey: ["research", id],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/research/{session_id}", {
          params: { path: { session_id: id } },
        }),
      ),
    refetchInterval: (query) =>
      query.state.data && isActive(query.state.data.status) ? 2000 : false,
  });
}

export function useResearchSources(
  id: string,
  enabled: boolean,
  version: string,
) {
  return useQuery({
    queryKey: ["research", id, "sources", version],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/research/{session_id}/sources", {
          params: { path: { session_id: id } },
        }),
      ),
    enabled,
  });
}

export function useResearchClaims(
  id: string,
  enabled: boolean,
  version: string,
) {
  return useQuery({
    queryKey: ["research", id, "claims", version],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/research/{session_id}/claims", {
          params: { path: { session_id: id } },
        }),
      ),
    enabled,
  });
}

export function useStartResearch() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: RunIn) => unwrap(api.POST("/api/v1/research", { body })),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["research"] }),
  });
}

export function useResearchActions(id: string) {
  const qc = useQueryClient();
  const path = { params: { path: { session_id: id } } };
  const invalidate = () => qc.invalidateQueries({ queryKey: ["research"] });
  return {
    cancel: useMutation({
      mutationFn: () =>
        unwrap(api.POST("/api/v1/research/{session_id}/cancel", path)),
      onSuccess: invalidate,
    }),
    rerun: useMutation({
      mutationFn: () =>
        unwrap(api.POST("/api/v1/research/{session_id}/rerun", path)),
      onSuccess: invalidate,
    }),
    remove: useMutation({
      mutationFn: () =>
        unwrap(api.DELETE("/api/v1/research/{session_id}", path)),
      onSuccess: invalidate,
    }),
    save: useMutation({
      mutationFn: (sourceId: string) =>
        unwrap(
          api.POST("/api/v1/research/{session_id}/sources/{source_id}/save", {
            params: { path: { session_id: id, source_id: sourceId } },
            body: {},
          }),
        ),
      onSuccess: invalidate,
    }),
  };
}
