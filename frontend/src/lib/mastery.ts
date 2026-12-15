"use client";

import {
  keepPreviousData,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";

import { api, unwrap, type Schemas } from "./api/client";

export type Overview = Schemas["OverviewOut"];
export type Domain = Schemas["DomainOut"];
export type Skill = Schemas["SkillOut"];
export type ItemSummary = Schemas["ItemSummary"];
export type ItemDetail = Schemas["ItemDetail"];
export type ItemCreate = Schemas["ItemCreate"];
export type ItemUpdate = Schemas["ItemUpdate"];
export type KnowledgeVersion = Schemas["VersionOut"];
export type Source = Schemas["SourceOut"];
export type SourceIn = Schemas["SourceIn"];
export type Mode = Schemas["ModeOut"];
export type ModeUpdate = Schemas["ModeUpdate"];
export type Rubric = Schemas["RubricOut"];
export type CriterionIn = Schemas["CriterionIn"];
export type Golden = Schemas["GoldenOut"];
export type GoldenIn = Schemas["GoldenIn"];
export type Publication = Schemas["PublicationOut"];
export type RetrievalTestIn = Schemas["RetrievalTestIn"];
export type RetrievalTestOut = Schemas["RetrievalTestOut"];
export type Hit = Schemas["KnowledgeHitOut"];
export type Kind = ItemCreate["kind"];
export type SourceType = NonNullable<ItemCreate["source_type"]>;

export const KIND_LABELS: Record<Kind, string> = {
  principle: "Principle",
  framework: "Framework",
  example: "Example",
  editorial_rule: "Editorial rule",
  research_finding: "Research finding",
  rubric_criterion: "Rubric criterion",
  anti_pattern: "Anti-pattern",
};

export const SOURCE_TYPE_LABELS: Record<SourceType, string> = {
  original: "Original writing",
  licensed: "Licensed",
  public_domain: "Public domain",
  cc_by: "CC BY",
  cc_by_sa: "CC BY-SA",
};

export const RIGHTS_LABELS: Record<SourceIn["rights"], string> = {
  owned: "We own it",
  licensed: "Licensed to us",
  public_domain: "Public domain",
  cc_by: "Creative Commons BY",
  cc_by_sa: "Creative Commons BY-SA",
};

/** Which source type a knowledge version must declare for a source with these rights (mirrors the server). */
export const SOURCE_TYPE_FOR_RIGHTS: Record<SourceIn["rights"], SourceType> = {
  owned: "original",
  licensed: "licensed",
  public_domain: "public_domain",
  cc_by: "cc_by",
  cc_by_sa: "cc_by_sa",
};

export const STATUS_LABELS: Record<string, string> = {
  draft: "Draft",
  in_review: "In review",
  approved: "Approved",
  rejected: "Rejected",
  superseded: "Superseded",
  retired: "Retired",
  building: "Building",
  active: "Live",
  blocked: "Blocked",
  failed: "Failed",
};

type Tone = "neutral" | "info" | "success" | "warning" | "error";

export function statusTone(status: string): Tone {
  switch (status) {
    case "approved":
    case "active":
      return "success";
    case "in_review":
    case "building":
      return "info";
    case "blocked":
    case "rejected":
    case "failed":
      return "error";
    case "draft":
      return "warning";
    default:
      return "neutral";
  }
}

/** One entry per non-empty line; used for examples, objectives and other lists edited as text. */
export function linesToList(text: string): string[] {
  return text
    .split("\n")
    .map((l) => l.trim())
    .filter(Boolean);
}

export function listToLines(items: readonly string[] | undefined | null): string {
  return (items ?? []).join("\n");
}

/** "Name: step > step > step" per line, the editable form of a mode's structures. */
export function structuresToText(structures: Mode["structures"]): string {
  return structures
    .map((s) => {
      const steps = Array.isArray(s.steps) ? (s.steps as string[]) : [];
      return `${String(s.name ?? "")}: ${steps.join(" > ")}`;
    })
    .join("\n");
}

export function textToStructures(
  text: string,
): { structures: { name: string; steps: string[] }[]; error: string | null } {
  const structures: { name: string; steps: string[] }[] = [];
  for (const line of linesToList(text)) {
    const at = line.indexOf(":");
    if (at <= 0) return { structures, error: `Use "Name: step > step" on each line: ${line}` };
    const steps = line
      .slice(at + 1)
      .split(">")
      .map((s) => s.trim())
      .filter(Boolean);
    if (steps.length < 2) return { structures, error: `A structure needs at least two steps: ${line}` };
    structures.push({ name: line.slice(0, at).trim(), steps });
  }
  return { structures, error: null };
}

export function formatRecall(value: unknown): string {
  return typeof value === "number" ? `${Math.round(value * 100)}%` : "n/a";
}

export interface RegressionQuery {
  id: string;
  query: string;
  mode: string | null;
  status: "evaluated" | "skipped";
  expected?: string[];
  found?: string[];
  missing?: string[];
  recall?: number;
}

export interface RegressionRun {
  queries: RegressionQuery[];
  evaluated: number;
  mean_recall: number | null;
}

/** The regression report stored on a publication, read defensively because it is JSON. */
export function regressionOf(p: Publication): {
  candidate: RegressionRun | null;
  baseline: RegressionRun | null;
  baselineNumber: number | null;
  regressions: { query: string; before: number; after: number; missing: string[] }[];
} {
  const r = (p.regression ?? {}) as Record<string, unknown>;
  return {
    candidate: (r.candidate as RegressionRun | undefined) ?? null,
    baseline: (r.baseline as RegressionRun | undefined) ?? null,
    baselineNumber: typeof r.baseline_publication === "number" ? r.baseline_publication : null,
    regressions: Array.isArray(r.regressions) ? (r.regressions as never[]) : [],
  };
}

export function canManage(me: { permissions: string[] } | undefined): boolean {
  return Boolean(me?.permissions.includes("mastery.write"));
}

// --------------------------------------------------------------------------------------------- queries

export const masteryKeys = {
  all: ["mastery"] as const,
  overview: ["mastery", "overview"] as const,
  domains: ["mastery", "domains"] as const,
  items: (filters: KnowledgeFilters) => ["mastery", "items", filters] as const,
  item: (id: string) => ["mastery", "item", id] as const,
  versions: (id: string) => ["mastery", "versions", id] as const,
  sources: ["mastery", "sources"] as const,
  modes: ["mastery", "modes"] as const,
  golden: ["mastery", "golden"] as const,
  publications: ["mastery", "publications"] as const,
};

export interface KnowledgeFilters {
  domain_id?: string;
  skill_id?: string;
  kind?: Kind;
  status?: "draft" | "in_review" | "approved" | "retired";
  review?: boolean;
  q?: string;
  page?: number;
  page_size?: number;
}

export function useOverview() {
  return useQuery({
    queryKey: masteryKeys.overview,
    queryFn: () => unwrap(api.GET("/api/v1/mastery/overview")),
  });
}

export function useDomains() {
  return useQuery({
    queryKey: masteryKeys.domains,
    queryFn: () => unwrap(api.GET("/api/v1/mastery/domains")),
  });
}

export function useKnowledge(filters: KnowledgeFilters) {
  return useQuery({
    queryKey: masteryKeys.items(filters),
    queryFn: () =>
      unwrap(api.GET("/api/v1/mastery/knowledge", { params: { query: filters } })),
    placeholderData: keepPreviousData,
  });
}

export function useItem(id: string) {
  return useQuery({
    queryKey: masteryKeys.item(id),
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/mastery/knowledge/{item_id}", {
          params: { path: { item_id: id } },
        }),
      ),
  });
}

export function useVersions(id: string) {
  return useQuery({
    queryKey: masteryKeys.versions(id),
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/mastery/knowledge/{item_id}/versions", {
          params: { path: { item_id: id } },
        }),
      ),
  });
}

export function useSources() {
  return useQuery({
    queryKey: masteryKeys.sources,
    queryFn: () => unwrap(api.GET("/api/v1/mastery/sources")),
  });
}

export function useModes() {
  return useQuery({
    queryKey: masteryKeys.modes,
    queryFn: () => unwrap(api.GET("/api/v1/mastery/modes")),
  });
}

export function useGolden() {
  return useQuery({
    queryKey: masteryKeys.golden,
    queryFn: () => unwrap(api.GET("/api/v1/mastery/golden-queries")),
  });
}

export function usePublications() {
  return useQuery({
    queryKey: masteryKeys.publications,
    queryFn: () => unwrap(api.GET("/api/v1/mastery/publications")),
    refetchInterval: (query) =>
      query.state.data?.some((p) => p.status === "building") ? 2000 : false,
  });
}

// --------------------------------------------------------------------------------------------- mutations

function useInvalidate() {
  const qc = useQueryClient();
  return () => qc.invalidateQueries({ queryKey: masteryKeys.all });
}

export function useCreateItem() {
  const invalidate = useInvalidate();
  return useMutation({
    mutationFn: (body: ItemCreate) =>
      unwrap(api.POST("/api/v1/mastery/knowledge", { body })),
    onSuccess: invalidate,
  });
}

export function useUpdateItem(id: string) {
  const invalidate = useInvalidate();
  return useMutation({
    mutationFn: (body: ItemUpdate) =>
      unwrap(
        api.PUT("/api/v1/mastery/knowledge/{item_id}", {
          params: { path: { item_id: id } },
          body,
        }),
      ),
    onSuccess: invalidate,
  });
}

export type WorkflowAction = "submit" | "approve" | "reject" | "retire" | "reinstate";

export function useWorkflow(id: string) {
  const invalidate = useInvalidate();
  return useMutation({
    mutationFn: ({ action, note }: { action: WorkflowAction; note?: string }) => {
      const path = { item_id: id };
      switch (action) {
        case "submit":
          return unwrap(api.POST("/api/v1/mastery/knowledge/{item_id}/submit", { params: { path } }));
        case "approve":
          return unwrap(
            api.POST("/api/v1/mastery/knowledge/{item_id}/approve", {
              params: { path },
              body: { note: note || null },
            }),
          );
        case "reject":
          return unwrap(
            api.POST("/api/v1/mastery/knowledge/{item_id}/reject", {
              params: { path },
              body: { note: note ?? "" },
            }),
          );
        case "retire":
          return unwrap(api.POST("/api/v1/mastery/knowledge/{item_id}/retire", { params: { path } }));
        case "reinstate":
          return unwrap(api.POST("/api/v1/mastery/knowledge/{item_id}/reinstate", { params: { path } }));
      }
    },
    onSuccess: invalidate,
  });
}

export function useBulkApprove() {
  const invalidate = useInvalidate();
  return useMutation({
    mutationFn: (item_ids: string[]) =>
      unwrap(api.POST("/api/v1/mastery/knowledge/bulk-approve", { body: { item_ids } })),
    onSuccess: invalidate,
  });
}

export function useCreateDomain() {
  const invalidate = useInvalidate();
  return useMutation({
    mutationFn: (body: Schemas["DomainIn"]) =>
      unwrap(api.POST("/api/v1/mastery/domains", { body })),
    onSuccess: invalidate,
  });
}

export function useCreateSkill() {
  const invalidate = useInvalidate();
  return useMutation({
    mutationFn: (body: Schemas["SkillIn"]) =>
      unwrap(api.POST("/api/v1/mastery/skills", { body })),
    onSuccess: invalidate,
  });
}

export function useSaveSource() {
  const invalidate = useInvalidate();
  return useMutation({
    mutationFn: ({ id, body }: { id?: string; body: SourceIn }) =>
      id
        ? unwrap(api.PUT("/api/v1/mastery/sources/{source_id}", { params: { path: { source_id: id } }, body }))
        : unwrap(api.POST("/api/v1/mastery/sources", { body })),
    onSuccess: invalidate,
  });
}

export function useDeleteSource() {
  const invalidate = useInvalidate();
  return useMutation({
    mutationFn: (id: string) =>
      unwrap(api.DELETE("/api/v1/mastery/sources/{source_id}", { params: { path: { source_id: id } } })),
    onSuccess: invalidate,
  });
}

export function useUpdateMode(slug: string) {
  const invalidate = useInvalidate();
  return useMutation({
    mutationFn: (body: ModeUpdate) =>
      unwrap(api.PUT("/api/v1/mastery/modes/{slug}", { params: { path: { slug } }, body })),
    onSuccess: invalidate,
  });
}

export function useUpdateRubric(id: string) {
  const invalidate = useInvalidate();
  return useMutation({
    mutationFn: (body: Schemas["RubricUpdate"]) =>
      unwrap(api.PUT("/api/v1/mastery/rubrics/{rubric_id}", { params: { path: { rubric_id: id } }, body })),
    onSuccess: invalidate,
  });
}

export function useSaveGolden() {
  const invalidate = useInvalidate();
  return useMutation({
    mutationFn: ({ id, body }: { id?: string; body: GoldenIn }) =>
      id
        ? unwrap(api.PUT("/api/v1/mastery/golden-queries/{query_id}", { params: { path: { query_id: id } }, body }))
        : unwrap(api.POST("/api/v1/mastery/golden-queries", { body })),
    onSuccess: invalidate,
  });
}

export function useDeleteGolden() {
  const invalidate = useInvalidate();
  return useMutation({
    mutationFn: (id: string) =>
      unwrap(api.DELETE("/api/v1/mastery/golden-queries/{query_id}", { params: { path: { query_id: id } } })),
    onSuccess: invalidate,
  });
}

export function usePublish() {
  const invalidate = useInvalidate();
  return useMutation({
    mutationFn: () => unwrap(api.POST("/api/v1/mastery/publish")),
    onSuccess: invalidate,
  });
}

export function useRetrievalTest() {
  return useMutation({
    mutationFn: (body: RetrievalTestIn) =>
      unwrap(api.POST("/api/v1/mastery/retrieval-test", { body })),
  });
}
