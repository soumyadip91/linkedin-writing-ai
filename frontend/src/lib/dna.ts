"use client";

import {
  keepPreviousData,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";

import { api, unwrap, type Schemas } from "./api/client";

export type DnaProfile = Schemas["DnaProfileOut"];
export type DnaObservation = Schemas["ObservationOut"];
export type DnaEvidence = Schemas["EvidenceOut"];
export type SampleSummary = Schemas["SampleSummary"];
export type SampleDetail = Schemas["SampleDetail"];
export type SampleIn = Schemas["SampleIn"];
export type SampleUpdate = Schemas["SampleUpdate"];
export type VersionSummary = Schemas["VersionSummary"];
export type VersionDetail = Schemas["VersionDetail"];
export type CompareOut = Schemas["CompareOut"];
export type DocumentOut = Schemas["DocumentOut"];
export type DnaPreferenceIn = Schemas["DnaPreferenceIn"];
export type OverrideIn = Schemas["OverrideIn"];
export type Job = Schemas["JobOut"];

export const CONTENT_TYPE_LABELS: Record<string, string> = {
  linkedin_post: "LinkedIn post",
  linkedin_article: "LinkedIn article",
  newsletter: "Newsletter",
  blog_post: "Blog post",
  email: "Email",
  other: "Other",
};

export const AUTHORSHIP_LABELS: Record<
  string,
  { label: string; help: string }
> = {
  me: {
    label: "Written by me",
    help: "Your own words. Used for your profile.",
  },
  co_written: {
    label: "Co-written",
    help: "You wrote most of it with an editor or colleague. Used for your profile.",
  },
  ai_assisted: {
    label: "AI-assisted",
    help: "Drafted with AI. Kept for reference but never analysed, because it is not your own voice.",
  },
};

export const LAYER_LABELS: Record<string, { label: string; help: string }> = {
  formatting: {
    label: "Formatting",
    help: "Emoji, hashtags, line breaks, punctuation. Measured, not guessed.",
  },
  structural: {
    label: "Structure",
    help: "Length, paragraphs, openings, closings, lists. Measured.",
  },
  linguistic: {
    label: "Language",
    help: "Sentence length, vocabulary, readability, recurring phrases. Measured.",
  },
  stylistic: {
    label: "Voice",
    help: "Tone, confidence, humour and rhythm, with quotes from your samples.",
  },
  editorial: {
    label: "Editorial habits",
    help: "Hooks, endings, calls to action, emphasis, recurring slips.",
  },
  intellectual: {
    label: "Thinking",
    help: "How you build arguments, explain, tell stories and use evidence.",
  },
};

export const CLASSIFICATION_LABELS: Record<
  string,
  { label: string; tone: "success" | "info" | "neutral" | "warning" }
> = {
  consistent: { label: "Consistent", tone: "success" },
  topic_specific: { label: "Depends on content type", tone: "info" },
  occasional: { label: "Occasional", tone: "neutral" },
  likely_error: { label: "Likely slip", tone: "warning" },
  explicit: { label: "Your rule", tone: "success" },
  uncertain: { label: "Uncertain", tone: "neutral" },
};

export const NOT_APPLIED_LABELS: Record<string, string> = {
  rejected: "You rejected this, so it is never applied.",
  profile_insufficient: "Not applied until you have enough samples.",
  uncertain: "Too little evidence to apply. Accept it if it is right.",
  provisional_needs_high_confidence:
    "Your profile is provisional, so only high-confidence observations are applied. Accept it to apply it now.",
};

export const STATUS_COPY: Record<
  string,
  { label: string; tone: "success" | "info" | "warning"; help: string }
> = {
  insufficient: {
    label: "Not enough samples",
    tone: "warning",
    help: "Your profile is not applied to writing yet.",
  },
  provisional: {
    label: "Provisional",
    tone: "info",
    help: "Applied with high-confidence observations only. Add samples to make it established.",
  },
  established: {
    label: "Established",
    tone: "success",
    help: "Your full profile is applied.",
  },
};

export const PREFERENCE_KIND_LABELS: Record<
  string,
  { label: string; help: string; placeholder: string }
> = {
  banned_phrase: {
    label: "Banned phrases",
    help: "Words and phrases your writing must never use.",
    placeholder: "game-changer",
  },
  formatting_rule: {
    label: "Formatting rules",
    help: "How your posts should look.",
    placeholder: "No more than three hashtags, always at the end",
  },
  content_rule: {
    label: "Content rules",
    help: "Topics or claims to avoid or always handle a certain way.",
    placeholder: "Never mention clients by name",
  },
  preference: {
    label: "Other preferences",
    help: "Anything else to follow.",
    placeholder: "British spelling",
  },
};

const SAMPLE_IN_PROGRESS = new Set(["pending", "processing"]);
const DOC_IN_PROGRESS = new Set(["pending", "extracting"]);
export const JOB_ACTIVE = new Set(["pending", "running", "retrying"]);

export function isSampleProcessing(status: string): boolean {
  return SAMPLE_IN_PROGRESS.has(status);
}

export function wordCount(text: string): number {
  return (text.match(/[A-Za-z0-9]+(?:['’][A-Za-z]+)*/g) ?? []).length;
}

/** Progress towards the next profile status, 0..1, from the server's sample statistics. */
export function thresholdProgress(
  stats: { samples: number; words: number },
  thresholds: Record<string, number>,
  status: string,
): { target: string; samples: number; words: number } {
  const established = status !== "insufficient";
  const sampleGoal = established
    ? thresholds.established_samples
    : thresholds.min_samples;
  const wordGoal = established
    ? thresholds.established_words
    : thresholds.min_words;
  return {
    target: established ? "established" : "provisional",
    samples: Math.min(1, sampleGoal ? stats.samples / sampleGoal : 1),
    words: Math.min(1, wordGoal ? stats.words / wordGoal : 1),
  };
}

/** Split a body into plain and quoted segments for highlighting quoted text the analysis ignores. */
export function segmentsWithQuotes(
  body: string,
  spans: { start: number; end: number; kind: string }[],
): { text: string; quoted: boolean; kind?: string }[] {
  const out: { text: string; quoted: boolean; kind?: string }[] = [];
  let cursor = 0;
  for (const span of [...spans].sort((a, b) => a.start - b.start)) {
    if (span.start < cursor) continue;
    if (span.start > cursor)
      out.push({ text: body.slice(cursor, span.start), quoted: false });
    out.push({
      text: body.slice(span.start, span.end),
      quoted: true,
      kind: span.kind,
    });
    cursor = span.end;
  }
  if (cursor < body.length)
    out.push({ text: body.slice(cursor), quoted: false });
  return out;
}

export function groupByLayer(
  observations: DnaObservation[],
): [string, DnaObservation[]][] {
  const order = [
    "formatting",
    "structural",
    "linguistic",
    "stylistic",
    "editorial",
    "intellectual",
  ];
  const groups = new Map<string, DnaObservation[]>();
  for (const o of observations)
    groups.set(o.layer, [...(groups.get(o.layer) ?? []), o]);
  return order.filter((l) => groups.has(l)).map((l) => [l, groups.get(l)!]);
}

// ------------------------------------------------------------------------------------------- queries

export const dnaKeys = {
  all: ["dna"] as const,
  options: ["dna", "options"] as const,
  profile: ["dna", "profile"] as const,
  samples: (params: object) => ["dna", "samples", params] as const,
  sample: (id: string) => ["dna", "sample", id] as const,
  documents: ["dna", "documents"] as const,
  versions: ["dna", "versions"] as const,
  version: (id: string) => ["dna", "version", id] as const,
  compare: (a: string, b: string) => ["dna", "compare", a, b] as const,
  job: (id: string) => ["jobs", id] as const,
};

export function useDnaOptions() {
  return useQuery({
    queryKey: dnaKeys.options,
    queryFn: () => unwrap(api.GET("/api/v1/dna/options")),
    staleTime: 5 * 60_000,
  });
}

export function useDnaProfile() {
  return useQuery({
    queryKey: dnaKeys.profile,
    queryFn: () => unwrap(api.GET("/api/v1/dna/profile")),
    refetchInterval: (query) => {
      const data = query.state.data;
      if (!data) return false;
      const busy =
        data.analysis.state === "queued" ||
        data.analysis.state === "running" ||
        data.sample_stats.pending > 0;
      return busy ? 2500 : false;
    },
  });
}

export interface SampleFilters {
  q?: string;
  content_type?: string;
  included?: boolean;
  offset: number;
}

export const SAMPLE_PAGE = 25;

export function useSamples(filters: SampleFilters) {
  return useQuery({
    queryKey: dnaKeys.samples(filters),
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/dna/samples", {
          params: {
            query: {
              q: filters.q || undefined,
              content_type: (filters.content_type || undefined) as
                | SampleIn["content_type"]
                | undefined,
              included: filters.included,
              limit: SAMPLE_PAGE,
              offset: filters.offset,
            },
          },
        }),
      ),
    placeholderData: keepPreviousData,
    refetchInterval: (query) =>
      query.state.data?.items.some((s) => isSampleProcessing(s.status))
        ? 2500
        : false,
  });
}

export function useSample(id: string | null) {
  return useQuery({
    queryKey: dnaKeys.sample(id ?? ""),
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/dna/samples/{sample_id}", {
          params: { path: { sample_id: id! } },
        }),
      ),
    enabled: Boolean(id),
  });
}

export function useDocuments() {
  return useQuery({
    queryKey: dnaKeys.documents,
    queryFn: () => unwrap(api.GET("/api/v1/documents")),
    refetchInterval: (query) =>
      query.state.data?.some((d) => DOC_IN_PROGRESS.has(d.status))
        ? 2500
        : false,
  });
}

export function useVersions() {
  return useQuery({
    queryKey: dnaKeys.versions,
    queryFn: () => unwrap(api.GET("/api/v1/dna/versions")),
  });
}

export function useVersion(id: string | null) {
  return useQuery({
    queryKey: dnaKeys.version(id ?? ""),
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/dna/versions/{version_id}", {
          params: { path: { version_id: id! } },
        }),
      ),
    enabled: Boolean(id),
  });
}

export function useCompare(a: string | null, b: string | null) {
  return useQuery({
    queryKey: dnaKeys.compare(a ?? "", b ?? ""),
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/dna/versions/compare", {
          params: { query: { a: a!, b: b! } },
        }),
      ),
    enabled: Boolean(a && b && a !== b),
  });
}

export function useJob(id: string | null) {
  return useQuery({
    queryKey: dnaKeys.job(id ?? ""),
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/jobs/{job_id}", { params: { path: { job_id: id! } } }),
      ),
    enabled: Boolean(id),
    refetchInterval: (query) =>
      query.state.data && !JOB_ACTIVE.has(query.state.data.status)
        ? false
        : 2000,
  });
}

// ----------------------------------------------------------------------------------------- mutations

function useInvalidateDna() {
  const queryClient = useQueryClient();
  return () => queryClient.invalidateQueries({ queryKey: dnaKeys.all });
}

export function useCreateSample() {
  const invalidate = useInvalidateDna();
  return useMutation({
    mutationFn: (body: SampleIn) =>
      unwrap(api.POST("/api/v1/dna/samples", { body })),
    onSuccess: invalidate,
  });
}

export function useUploadSamples() {
  const invalidate = useInvalidateDna();
  return useMutation({
    mutationFn: ({
      files,
      content_type,
      authorship,
      topic,
    }: {
      files: File[];
      content_type: string;
      authorship: string;
      topic?: string;
    }) => {
      const form = new FormData();
      for (const file of files) form.append("files", file);
      form.append("content_type", content_type);
      form.append("authorship", authorship);
      if (topic) form.append("topic", topic);
      return unwrap(
        api.POST("/api/v1/documents/upload", {
          body: form as never,
          bodySerializer: (body) => body as unknown as FormData,
        }),
      );
    },
    onSuccess: invalidate,
  });
}

export function useUpdateSample() {
  const invalidate = useInvalidateDna();
  return useMutation({
    mutationFn: ({ id, body }: { id: string; body: SampleUpdate }) =>
      unwrap(
        api.PATCH("/api/v1/dna/samples/{sample_id}", {
          params: { path: { sample_id: id } },
          body,
        }),
      ),
    onSuccess: invalidate,
  });
}

export function useDeleteSample() {
  const invalidate = useInvalidateDna();
  return useMutation({
    mutationFn: (id: string) =>
      unwrap(
        api.DELETE("/api/v1/dna/samples/{sample_id}", {
          params: { path: { sample_id: id } },
        }),
      ),
    onSuccess: invalidate,
  });
}

export function useReprocessSample() {
  const invalidate = useInvalidateDna();
  return useMutation({
    mutationFn: (id: string) =>
      unwrap(
        api.POST("/api/v1/dna/samples/{sample_id}/reprocess", {
          params: { path: { sample_id: id } },
        }),
      ),
    onSuccess: invalidate,
  });
}

export function useDeleteDocument() {
  const invalidate = useInvalidateDna();
  return useMutation({
    mutationFn: (id: string) =>
      unwrap(
        api.DELETE("/api/v1/documents/{document_id}", {
          params: { path: { document_id: id } },
        }),
      ),
    onSuccess: invalidate,
  });
}

export function useAnalyze() {
  const invalidate = useInvalidateDna();
  return useMutation({
    mutationFn: (reanalyze: boolean) =>
      unwrap(
        reanalyze
          ? api.POST("/api/v1/dna/reanalyze")
          : api.POST("/api/v1/dna/analyze"),
      ),
    onSuccess: invalidate,
  });
}

export function useOverride() {
  const invalidate = useInvalidateDna();
  return useMutation({
    mutationFn: ({ key, body }: { key: string; body: OverrideIn }) =>
      unwrap(
        api.PUT("/api/v1/dna/observations/{key}", {
          params: { path: { key } },
          body,
        }),
      ),
    onSuccess: invalidate,
  });
}

export function useUpdateProfile() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: Schemas["DnaProfileUpdate"]) =>
      unwrap(api.PUT("/api/v1/dna/profile", { body })),
    onSuccess: (data) => queryClient.setQueryData(dnaKeys.profile, data),
  });
}

export function useStartTest() {
  return useMutation({
    mutationFn: (body: Schemas["TestIn"]) =>
      unwrap(api.POST("/api/v1/dna/test", { body })),
  });
}

export function useDeleteAll() {
  const invalidate = useInvalidateDna();
  return useMutation({
    mutationFn: (password: string) =>
      unwrap(api.DELETE("/api/v1/dna", { body: { password } })),
    onSuccess: invalidate,
  });
}

export function exportUrl(format: "json" | "markdown"): string {
  return `/api/v1/dna/export?format=${format}`;
}

export function useImportResource() {
  const invalidate = useInvalidateDna();
  return useMutation({
    mutationFn: (body: Schemas["ImportResourceIn"]) =>
      unwrap(api.POST("/api/v1/dna/samples/import-resource", { body })),
    onSuccess: invalidate,
  });
}
