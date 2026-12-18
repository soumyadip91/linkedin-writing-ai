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
export type DraftSaveOut = Schemas["DraftSaveOut"];
export type ContentType = NonNullable<GenerateIn["content_type"]>;
export type Evaluation = Schemas["EvaluationOut"];
export type DraftEvaluation = Schemas["DraftEvaluationOut"];
export type Finding = Schemas["FindingOut"];
export type FeedbackIn = Schemas["FeedbackIn"];
export type LearningEvent = Schemas["LearningEventOut"];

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
  critique: "Review the draft",
  refine: "Improve what the review found",
};

export const REVISION_STATUS: Record<string, { label: string; tone: Tone; hint: string }> = {
  ready: { label: "Ready", tone: "success", hint: "No problems that need fixing were found." },
  revise_recommended: {
    label: "Revision recommended",
    tone: "warning",
    hint: "Worth improving before you publish.",
  },
  revise_required: {
    label: "Revision required",
    tone: "error",
    hint: "A blocking problem, such as an unsupported claim, must be fixed before publishing.",
  },
};

export const VERDICT: Record<string, { label: string; tone: Tone }> = {
  pass: { label: "Pass", tone: "success" },
  needs_work: { label: "Needs work", tone: "warning" },
  fail: { label: "Fail", tone: "error" },
  not_assessed: { label: "Not assessed", tone: "neutral" },
};

export const FINDING_SOURCE_LABELS: Record<string, string> = {
  rubric: "Editor review",
  detector: "Automatic check",
  voice: "Your voice",
  evidence: "Evidence",
};

export const VOICE_STATUS: Record<string, { label: string; tone: Tone }> = {
  no_profile: { label: "No Writing DNA to compare", tone: "neutral" },
  consistent: { label: "Sounds like you", tone: "success" },
  consistent_with_minor_deviations: { label: "Mostly sounds like you", tone: "info" },
  drift: { label: "Drifts from your voice", tone: "warning" },
};

export const LEARNING_STATUS: Record<string, { label: string; tone: Tone }> = {
  proposed: { label: "Waiting for you", tone: "info" },
  applied: { label: "Applied", tone: "success" },
  approved: { label: "Approved", tone: "success" },
  rejected: { label: "Rejected", tone: "neutral" },
  observed: { label: "Observed", tone: "neutral" },
};

/** Findings that count against the draft, most serious first: blocking, then by severity, then in text order. */
export function problemFindings(findings: Finding[]): Finding[] {
  const rank: Record<string, number> = { high: 0, medium: 1, low: 2 };
  return findings
    .filter((f) => f.verdict === "fail" || f.verdict === "needs_work")
    .sort(
      (a, b) =>
        Number(b.blocking) - Number(a.blocking) ||
        (rank[a.severity] ?? 3) - (rank[b.severity] ?? 3) ||
        (a.span_start ?? Number.MAX_SAFE_INTEGER) - (b.span_start ?? Number.MAX_SAFE_INTEGER),
    );
}

/** Rubric criteria in review order, one row each. */
export function criterionFindings(findings: Finding[]): Finding[] {
  return findings.filter((f) => f.source === "rubric" && f.type === "criterion");
}

export type Highlight = { kind: "text"; text: string } | { kind: "mark"; text: string; findings: number[] };

/**
 * Split `text` into plain runs and highlighted runs for the findings' spans. Overlapping spans merge; each marked
 * run lists the indexes (into `findings`) of every finding covering it. Spans outside the text are ignored.
 */
export function highlightSpans(text: string, findings: Pick<Finding, "span_start" | "span_end">[]): Highlight[] {
  const cuts = new Set<number>([0, text.length]);
  const spans: { start: number; end: number; index: number }[] = [];
  findings.forEach((f, index) => {
    const start = f.span_start;
    const end = f.span_end;
    if (start == null || end == null || start < 0 || end > text.length || end <= start) return;
    spans.push({ start, end, index });
    cuts.add(start);
    cuts.add(end);
  });
  const points = [...cuts].sort((a, b) => a - b);
  const out: Highlight[] = [];
  for (let i = 0; i < points.length - 1; i += 1) {
    const a = points[i]!;
    const b = points[i + 1]!;
    const covering = spans.filter((s) => s.start <= a && s.end >= b).map((s) => s.index);
    const piece = text.slice(a, b);
    const prev = out[out.length - 1];
    if (covering.length === 0) {
      if (prev?.kind === "text") prev.text += piece;
      else out.push({ kind: "text", text: piece });
    } else {
      out.push({ kind: "mark", text: piece, findings: covering });
    }
  }
  return out;
}

export type DiffPart = { kind: "same" | "added" | "removed"; text: string };

/** Word-level diff between two versions (longest common subsequence), for the version comparison view. */
export function diffWords(before: string, after: string): DiffPart[] {
  const a = before.split(/(\s+)/).filter((t) => t !== "");
  const b = after.split(/(\s+)/).filter((t) => t !== "");
  if (a.length * b.length > 4_000_000) {
    return [
      { kind: "removed", text: before },
      { kind: "added", text: after },
    ];
  }
  const dp: number[][] = Array.from({ length: a.length + 1 }, () => new Array<number>(b.length + 1).fill(0));
  for (let i = a.length - 1; i >= 0; i -= 1) {
    for (let j = b.length - 1; j >= 0; j -= 1) {
      dp[i]![j] = a[i] === b[j] ? dp[i + 1]![j + 1]! + 1 : Math.max(dp[i + 1]![j]!, dp[i]![j + 1]!);
    }
  }
  const out: DiffPart[] = [];
  const push = (kind: DiffPart["kind"], text: string) => {
    const prev = out[out.length - 1];
    if (prev?.kind === kind) prev.text += text;
    else out.push({ kind, text });
  };
  let i = 0;
  let j = 0;
  while (i < a.length && j < b.length) {
    if (a[i] === b[j]) {
      push("same", a[i]!);
      i += 1;
      j += 1;
    } else if (dp[i + 1]![j]! >= dp[i]![j + 1]!) {
      push("removed", a[i]!);
      i += 1;
    } else {
      push("added", b[j]!);
      j += 1;
    }
  }
  while (i < a.length) push("removed", a[i++]!);
  while (j < b.length) push("added", b[j++]!);
  return out;
}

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
  evaluation: (id: string, vid: string) => ["content", "draft", id, "evaluation", vid] as const,
  learning: (status: string) => ["learning", status] as const,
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

export function useEvaluation(id: string, vid: string | null | undefined) {
  return useQuery({
    queryKey: contentKeys.evaluation(id, vid ?? ""),
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/content/{draft_id}/evaluation", {
          params: { path: { draft_id: id }, query: { version_id: vid! } },
        }),
      ),
    enabled: Boolean(vid),
  });
}

export function useLearningEvents(status?: "proposed" | "applied" | "rejected") {
  return useQuery({
    queryKey: contentKeys.learning(status ?? "all"),
    queryFn: () => unwrap(api.GET("/api/v1/learning", { params: { query: status ? { status } : {} } })),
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

export function useReview(draftId: string) {
  const invalidate = useInvalidate();
  return useMutation({
    mutationFn: (body: Schemas["ReviewIn"]) =>
      unwrap(api.POST("/api/v1/content/{draft_id}/review", { params: { path: { draft_id: draftId } }, body })),
    onSuccess: invalidate,
  });
}

export function useFeedback(draftId: string) {
  const invalidate = useInvalidate();
  return useMutation({
    mutationFn: (body: FeedbackIn) =>
      unwrap(api.POST("/api/v1/content/{draft_id}/feedback", { params: { path: { draft_id: draftId } }, body })),
    onSuccess: invalidate,
  });
}

export function useDecideLearning() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, approve }: { id: string; approve: boolean }) =>
      unwrap(
        approve
          ? api.POST("/api/v1/learning/{event_id}/approve", { params: { path: { event_id: id } } })
          : api.POST("/api/v1/learning/{event_id}/reject", { params: { path: { event_id: id } } }),
      ),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["learning"] });
      void qc.invalidateQueries({ queryKey: ["dna"] });
    },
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
