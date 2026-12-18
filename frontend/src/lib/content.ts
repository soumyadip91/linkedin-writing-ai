"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";

import { api, unwrap, type Schemas } from "./api/client";

export type ContentStatus = Schemas["ContentStatusOut"];
export type WritingModeOption = Schemas["ContentModeOut"];
export type Project = Schemas["ContentProjectOut"];
export type ProjectIn = Schemas["ContentProjectIn"];
export type GenerateIn = Schemas["GenerateIn"];
export type GenerateOut = Schemas["GenerateOut"];
export type Run = Schemas["GenerationRunOut"];
export type RunDetail = Schemas["GenerationRunDetailOut"];
export type RunStep = Schemas["GenerationStepOut"];
export type Draft = Schemas["DraftOut"];
export type DraftDetail = Schemas["DraftDetailOut"];
export type DraftVersion = Schemas["DraftVersionOut"];
export type DraftVersionDetail = Schemas["DraftVersionDetailOut"];
export type ContentType = NonNullable<GenerateIn["content_type"]>;

type Tone = "neutral" | "info" | "success" | "warning" | "error";

export type Angle = {
  title: string;
  thesis: string;
  perspective: string;
  hook: string;
  arguments: string[];
  counterargument: string;
  examples: string[];
  implication: string;
  sections: { purpose: string; guidance: string; evidence: string[] }[];
};

export type Span = { start: number; end: number };

export type Provenance = {
  draft_id: string;
  version_id: string;
  version_number: number;
  origin: string;
  run: {
    id: string;
    mode_slug: string | null;
    mode_selection: { slug: string; name: string; source: string; rationale: string } | null;
    intent: Record<string, unknown> | null;
    research_session_id: string | null;
    research_topic: string | null;
    budget: BudgetReport | null;
    warnings: string[];
    cost_usd: string;
    tokens_in: number;
    tokens_out: number;
    steps: { step_key: string; status: string; model: string | null; cost_usd: string; latency_ms: number | null }[];
  } | null;
  writing_dna: {
    version_id: string | null;
    version_number: number | null;
    status: string | null;
    applied_traits?: number;
    exemplars: { id: string; title: string | null; available: boolean }[];
  };
  knowledge: { version_id: string; title: string; kind: string; version: number; principle: string; purpose: string }[];
  research_claims: {
    marker: string;
    claim_id: string | null;
    research_session_id: string | null;
    statement: string;
    status_when_used: string;
    status_now: string | null;
    available: boolean;
    spans: Span[];
    sources: { title: string; url: string; publisher: string; published_at: string | null; quote: string }[];
  }[];
  resources: {
    marker: string;
    resource_id: string | null;
    title: string | null;
    excerpt: string | null;
    heading_path: string | null;
    page: number | null;
    retrieval_score: number | null;
    spans: Span[];
    available: boolean;
  }[];
};

export type BudgetSlot = { budget: number; used: number; included: string[]; dropped: { key: string; reason: string }[] };
export type BudgetReport = {
  content_type: string;
  target_tokens: number;
  ceiling_tokens: number;
  total_tokens: number;
  within_target: boolean;
  slots: Record<string, BudgetSlot>;
};

export const CONTENT_TYPE_LABELS: Record<ContentType, string> = {
  linkedin_post: "LinkedIn post",
  linkedin_article: "LinkedIn article",
  newsletter: "Newsletter",
  blog_post: "Blog post",
  email: "Email",
  other: "Other",
};

export const RUN_STATUS: Record<string, { label: string; tone: Tone }> = {
  queued: { label: "Queued", tone: "info" },
  waiting_research: { label: "Researching first", tone: "info" },
  running: { label: "Writing", tone: "info" },
  awaiting_angle: { label: "Choose an angle", tone: "warning" },
  completed: { label: "Draft ready", tone: "success" },
  failed: { label: "Failed", tone: "error" },
  cancelled: { label: "Cancelled", tone: "neutral" },
};

export const ACTIVE_RUN_STATUSES = ["queued", "waiting_research", "running", "awaiting_angle"];

export const STEP_LABELS: Record<string, string> = {
  intent: "Understand the request",
  mode: "Choose the writing mode",
  knowledge: "Professional knowledge",
  style: "Writing DNA style brief",
  exemplars: "Examples of your writing",
  resources: "Your resources",
  research: "Verified research",
  context: "Assemble context within budget",
  plan: "Angles and structure",
  draft: "Write the draft",
};

export const SLOT_LABELS: Record<string, string> = {
  system: "Instructions and mode",
  editorial: "Editorial rules",
  style: "Style brief",
  exemplars: "Your examples",
  knowledge: "Professional knowledge",
  research: "Research claims",
  resources: "Resource passages",
  request: "Your request",
};

export const MODE_SOURCE_LABELS: Record<string, string> = {
  user: "chosen by you",
  recommended: "recommended",
  fallback: "suggested from keywords",
};

export function isRunActive(status: string): boolean {
  return ACTIVE_RUN_STATUSES.includes(status);
}

export type TextPart = { kind: "text"; text: string } | { kind: "marker"; marker: string };

const MARKER = /\[([CR]\d{1,3})\]/g;

/** Split draft text into plain runs and citation markers, so markers can render as links to their source. */
export function splitMarkers(text: string): TextPart[] {
  const parts: TextPart[] = [];
  let last = 0;
  for (const m of text.matchAll(MARKER)) {
    const at = m.index ?? 0;
    if (at > last) parts.push({ kind: "text", text: text.slice(last, at) });
    parts.push({ kind: "marker", marker: m[1] ?? "" });
    last = at + m[0].length;
  }
  if (last < text.length) parts.push({ kind: "text", text: text.slice(last) });
  return parts;
}

/** Text ready to paste into LinkedIn: citation markers removed (matches the API's linkedin_text export). */
export function stripMarkers(text: string): string {
  return text
    .replace(/\[([CR]\d{1,3}(?:\s*,\s*[CR]\d{1,3})*)\]/g, (_, inner: string) =>
      inner
        .split(",")
        .map((x) => `[${x.trim()}]`)
        .join(""),
    )
    .replace(/\s*\[[CR]\d{1,3}\]/g, "")
    .replace(/[ \t]+\n/g, "\n");
}

export function wordCount(text: string): number {
  const words = stripMarkers(text).trim().split(/\s+/);
  return words[0] === "" ? 0 : words.length;
}

export function formatUsd(value: string | number | null | undefined): string {
  const n = Number(value ?? 0);
  if (!Number.isFinite(n)) return "–";
  return n < 0.01 && n > 0 ? `$${n.toFixed(4)}` : `$${n.toFixed(2)}`;
}

export function budgetRows(report: BudgetReport | null | undefined) {
  if (!report) return [];
  return Object.entries(report.slots).map(([slot, s]) => ({
    slot,
    label: SLOT_LABELS[slot] ?? slot,
    used: s.used,
    budget: s.budget,
    included: s.included.length,
    dropped: s.dropped.length,
  }));
}

/** Angles stored on a run, ignoring anything malformed. */
export function runAngles(run: Pick<Run, "angles"> | undefined): Angle[] {
  const raw = run?.angles;
  if (!Array.isArray(raw)) return [];
  return raw.filter((a): a is Angle => typeof a?.thesis === "string" && Array.isArray(a?.sections));
}

// ---------------------------------------------------------------------------------------------- hooks

export const contentKeys = {
  all: ["content"] as const,
  status: ["content", "status"] as const,
  modes: ["content", "modes"] as const,
  projects: ["content", "projects"] as const,
  history: ["content", "history"] as const,
  drafts: (project?: string) => ["content", "drafts", project ?? "all"] as const,
  run: (id: string) => ["content", "run", id] as const,
  draft: (id: string) => ["content", "draft", id] as const,
  versions: (id: string) => ["content", "draft", id, "versions"] as const,
  version: (id: string, vid: string) => ["content", "draft", id, "version", vid] as const,
  provenance: (id: string, vid: string) => ["content", "draft", id, "provenance", vid] as const,
};

export function useContentStatus() {
  return useQuery({ queryKey: contentKeys.status, queryFn: () => unwrap(api.GET("/api/v1/content/status")) });
}

export function useModes() {
  return useQuery({
    queryKey: contentKeys.modes,
    queryFn: () => unwrap(api.GET("/api/v1/content/modes")),
    staleTime: 5 * 60_000,
  });
}

export function useProjects() {
  return useQuery({ queryKey: contentKeys.projects, queryFn: () => unwrap(api.GET("/api/v1/content/projects")) });
}

export function useHistory() {
  return useQuery({
    queryKey: contentKeys.history,
    queryFn: () => unwrap(api.GET("/api/v1/content/history", { params: { query: { limit: 30 } } })),
    refetchInterval: (q) => (q.state.data?.some((r) => isRunActive(r.status)) ? 3000 : false),
  });
}

export function useDrafts(projectId?: string) {
  return useQuery({
    queryKey: contentKeys.drafts(projectId),
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/content/drafts", {
          params: { query: { limit: 50, ...(projectId ? { project_id: projectId } : {}) } },
        }),
      ),
  });
}

export function useRun(id: string) {
  return useQuery({
    queryKey: contentKeys.run(id),
    queryFn: () => unwrap(api.GET("/api/v1/content/runs/{run_id}", { params: { path: { run_id: id } } })),
    refetchInterval: (q) => (q.state.data && !isRunActive(q.state.data.status) ? false : 1500),
  });
}

export function useDraft(id: string) {
  return useQuery({
    queryKey: contentKeys.draft(id),
    queryFn: () => unwrap(api.GET("/api/v1/content/{draft_id}", { params: { path: { draft_id: id } } })),
  });
}

export function useVersions(id: string) {
  return useQuery({
    queryKey: contentKeys.versions(id),
    queryFn: () => unwrap(api.GET("/api/v1/content/{draft_id}/versions", { params: { path: { draft_id: id } } })),
  });
}

export function useVersion(id: string, vid: string | null) {
  return useQuery({
    queryKey: contentKeys.version(id, vid ?? ""),
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/content/{draft_id}/versions/{version_id}", {
          params: { path: { draft_id: id, version_id: vid! } },
        }),
      ),
    enabled: Boolean(vid),
  });
}

export function useProvenance(id: string, vid: string | null | undefined) {
  return useQuery({
    queryKey: contentKeys.provenance(id, vid ?? ""),
    queryFn: async () =>
      (await unwrap(
        api.GET("/api/v1/content/{draft_id}/provenance", {
          params: { path: { draft_id: id }, query: { version_id: vid! } },
        }),
      )) as unknown as Provenance,
    enabled: Boolean(vid),
  });
}

function useInvalidate() {
  const qc = useQueryClient();
  return () => qc.invalidateQueries({ queryKey: contentKeys.all });
}

export function useCreateProject() {
  const invalidate = useInvalidate();
  return useMutation({
    mutationFn: (body: ProjectIn) => unwrap(api.POST("/api/v1/content/projects", { body })),
    onSuccess: invalidate,
  });
}

export function useDeleteProject() {
  const invalidate = useInvalidate();
  return useMutation({
    mutationFn: (id: string) =>
      unwrap(api.DELETE("/api/v1/content/projects/{project_id}", { params: { path: { project_id: id } } })),
    onSuccess: invalidate,
  });
}

export function useRecommendMode() {
  return useMutation({
    mutationFn: (body: Schemas["RecommendModeIn"]) => unwrap(api.POST("/api/v1/content/recommend-mode", { body })),
  });
}

export function useGenerate() {
  const invalidate = useInvalidate();
  return useMutation({
    mutationFn: (body: GenerateIn) => unwrap(api.POST("/api/v1/content/generate", { body })),
    onSuccess: invalidate,
  });
}

export function useSelectAngle(runId: string) {
  const invalidate = useInvalidate();
  return useMutation({
    mutationFn: (index: number) =>
      unwrap(
        api.POST("/api/v1/content/runs/{run_id}/select-angle", {
          params: { path: { run_id: runId } },
          body: { index },
        }),
      ),
    onSuccess: invalidate,
  });
}

export function useCancelRun(runId: string) {
  const invalidate = useInvalidate();
  return useMutation({
    mutationFn: () =>
      unwrap(api.POST("/api/v1/content/runs/{run_id}/cancel", { params: { path: { run_id: runId } } })),
    onSuccess: invalidate,
  });
}

export function useSaveVersion(draftId: string) {
  const invalidate = useInvalidate();
  return useMutation({
    mutationFn: (body: Schemas["DraftSaveIn"]) =>
      unwrap(api.POST("/api/v1/content/{draft_id}/versions", { params: { path: { draft_id: draftId } }, body })),
    onSuccess: invalidate,
  });
}

export function useRestoreVersion(draftId: string) {
  const invalidate = useInvalidate();
  return useMutation({
    mutationFn: (versionId: string) =>
      unwrap(
        api.POST("/api/v1/content/{draft_id}/versions/{version_id}/restore", {
          params: { path: { draft_id: draftId, version_id: versionId } },
        }),
      ),
    onSuccess: invalidate,
  });
}

export function useUpdateDraft(draftId: string) {
  const invalidate = useInvalidate();
  return useMutation({
    mutationFn: (body: Schemas["DraftPatch"]) =>
      unwrap(api.PATCH("/api/v1/content/{draft_id}", { params: { path: { draft_id: draftId } }, body })),
    onSuccess: invalidate,
  });
}

/**
 * Draft text as it streams: starts from the text already written (from the run), then appends `token` events
 * from the job's event stream. `token_reset` (the provider switched to a fallback model mid-stream) clears it.
 * If the event stream is unavailable the run's polled `partial_text` keeps the text current.
 */
export function useDraftStream(jobId: string | null | undefined, active: boolean, polled: string | null | undefined) {
  const [streamed, setStreamed] = useState<string | null>(null);
  const live = useRef(false);

  useEffect(() => {
    if (!jobId || !active || typeof EventSource === "undefined") return;
    const source = new EventSource(`/api/v1/jobs/${jobId}/events`, { withCredentials: true });
    source.addEventListener("token", (e) => {
      const data = JSON.parse((e as MessageEvent).data) as { text?: string };
      live.current = true;
      setStreamed((prev) => (prev ?? "") + (data.text ?? ""));
    });
    source.addEventListener("token_reset", () => setStreamed(""));
    source.onerror = () => source.close();
    return () => source.close();
  }, [jobId, active]);

  return mergeStream(streamed, polled ?? "");
}

/**
 * Combine the live stream with the polled text. The poll holds everything written so far; the stream may have
 * joined mid-way or be ahead between polls. Use the stream only when one is a prefix of the other.
 */
export function mergeStream(streamed: string | null, polled: string): string {
  if (streamed === null) return polled;
  return streamed.startsWith(polled) ? streamed : polled;
}
