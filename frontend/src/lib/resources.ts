"use client";

import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, unwrap, type Schemas } from "./api/client";

export type ResourceSummary = Schemas["ResourceSummary"];
export type ResourceDetail = Schemas["ResourceDetail"];
export type ResourceUpdate = Schemas["ResourceUpdate"];
export type SearchOut = Schemas["SearchOut"];
export type Category = Schemas["CategoryOut"];
export type Collection = Schemas["CollectionOut"];
export type Tag = Schemas["TagOut"];

export const CLASSIFICATION_LABELS: Record<string, { label: string; help: string }> = {
  professional_writing_knowledge: {
    label: "Professional writing knowledge",
    help: "Guides on writing craft; used as context when drafting and as evidence by the critic.",
  },
  personal_writing_sample: {
    label: "Personal writing sample",
    help: "Something you wrote. Feeds your Writing DNA once you confirm it.",
  },
  research_reference: {
    label: "Research reference",
    help: "Reports and studies; used for drafting, critique and research evidence.",
  },
  industry_knowledge: { label: "Industry knowledge", help: "Market and industry background." },
  brand_knowledge: { label: "Brand knowledge", help: "Your company, product and positioning." },
  audience_knowledge: { label: "Audience knowledge", help: "Who you write for: personas, customers, needs." },
  competitor_reference: { label: "Competitor reference", help: "Material about competitors." },
  general_reference: {
    label: "General reference",
    help: "Used only when you select it explicitly for a piece of writing.",
  },
};

export const SYSTEM_LABELS: Record<string, string> = {
  generation_context: "Drafting context",
  critic_evidence: "Critic evidence",
  dna_reference: "Writing DNA",
  research_evidence: "Research evidence",
  pwm_reference: "Writing method reference",
};

export const STATUS_LABELS: Record<string, string> = {
  pending: "Queued",
  fetching: "Fetching",
  extracting: "Reading",
  classifying: "Analysing",
  segmenting: "Splitting",
  embedding: "Indexing",
  ready: "Ready",
  failed: "Needs attention",
};

const IN_PROGRESS = new Set(["pending", "fetching", "extracting", "classifying", "segmenting", "embedding"]);

export function isProcessing(status: string): boolean {
  return IN_PROGRESS.has(status);
}

/** Keyword-searchable but not semantically indexed: the only "failure" that still leaves the resource usable. */
export function isKeywordOnly(resource: Pick<ResourceSummary, "processing_status" | "error_code">): boolean {
  return resource.processing_status === "failed" && resource.error_code === "embedding_not_configured";
}

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

export function splitTags(value: string): string[] {
  const seen = new Set<string>();
  const out: string[] = [];
  for (const raw of value.split(",")) {
    const tag = raw.trim().replace(/\s+/g, " ").slice(0, 60);
    if (tag && !seen.has(tag.toLowerCase())) {
      seen.add(tag.toLowerCase());
      out.push(tag);
    }
  }
  return out;
}

export interface FileCheck {
  ok: boolean;
  message?: string;
}

/** Client-side pre-check for a friendlier error; the server validates content regardless. */
export function checkFile(file: File, maxBytes: number, accepted: string[]): FileCheck {
  const dot = file.name.lastIndexOf(".");
  const ext = dot >= 0 ? file.name.slice(dot).toLowerCase() : "";
  if (!accepted.includes(ext)) {
    return { ok: false, message: `Supported formats: ${accepted.join(", ")}.` };
  }
  if (file.size === 0) return { ok: false, message: "The file is empty." };
  if (file.size > maxBytes) return { ok: false, message: `Files can be at most ${formatBytes(maxBytes)}.` };
  return { ok: true };
}

// --------------------------------------------------------------------------------------------- queries

export interface LibraryFilters {
  q?: string;
  status?: "processing" | "ready" | "failed" | "pending";
  type?: "document" | "website" | "note";
  category_id?: string;
  collection_id?: string;
  tag?: string;
  classification?: string;
  trash?: boolean;
  sort?: "recent" | "title" | "relevance";
  offset?: number;
}

export const PAGE_SIZE = 25;

export const resourceKeys = {
  all: ["resources"] as const,
  list: (f: LibraryFilters) => ["resources", "list", f] as const,
  detail: (id: string) => ["resources", "detail", id] as const,
  segments: (id: string, offset: number) => ["resources", "segments", id, offset] as const,
  options: ["resources", "options"] as const,
  categories: ["resource-categories"] as const,
  collections: ["resource-collections"] as const,
  tags: ["resource-tags"] as const,
};

function clean<T extends object>(value: T): T {
  return Object.fromEntries(Object.entries(value).filter(([, v]) => v !== undefined && v !== "")) as T;
}

export function useResourceOptions() {
  return useQuery({
    queryKey: resourceKeys.options,
    queryFn: () => unwrap(api.GET("/api/v1/resources/options")),
    staleTime: 5 * 60_000,
  });
}

export function useLibrary(filters: LibraryFilters) {
  return useQuery({
    queryKey: resourceKeys.list(filters),
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/resources", {
          params: { query: clean({ ...filters, classification: filters.classification as never, limit: PAGE_SIZE }) },
        }),
      ),
    placeholderData: keepPreviousData,
    // Poll while anything on the page is still being processed.
    refetchInterval: (query) => (query.state.data?.items.some((r) => isProcessing(r.processing_status)) ? 3000 : false),
  });
}

export function useResource(id: string) {
  return useQuery({
    queryKey: resourceKeys.detail(id),
    queryFn: () => unwrap(api.GET("/api/v1/resources/{resource_id}", { params: { path: { resource_id: id } } })),
    refetchInterval: (query) => (query.state.data && isProcessing(query.state.data.processing_status) ? 2500 : false),
  });
}

export function useSegments(id: string, offset: number, enabled: boolean) {
  return useQuery({
    queryKey: resourceKeys.segments(id, offset),
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/resources/{resource_id}/segments", {
          params: { path: { resource_id: id }, query: { offset, limit: 20 } },
        }),
      ),
    enabled,
    placeholderData: keepPreviousData,
  });
}

export function useCategories() {
  return useQuery({ queryKey: resourceKeys.categories, queryFn: () => unwrap(api.GET("/api/v1/resource-categories")) });
}

export function useCollections() {
  return useQuery({
    queryKey: resourceKeys.collections,
    queryFn: () => unwrap(api.GET("/api/v1/resource-collections")),
  });
}

export function useTags() {
  return useQuery({ queryKey: resourceKeys.tags, queryFn: () => unwrap(api.GET("/api/v1/resource-tags")) });
}

function useInvalidateLibrary() {
  const queryClient = useQueryClient();
  return () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: resourceKeys.all }),
      queryClient.invalidateQueries({ queryKey: resourceKeys.collections }),
      queryClient.invalidateQueries({ queryKey: resourceKeys.categories }),
      queryClient.invalidateQueries({ queryKey: resourceKeys.tags }),
    ]);
}

export interface CommonFields {
  title?: string;
  description?: string;
  usage_classifications?: string[];
  tags?: string[];
  collection_ids?: string[];
  category_id?: string;
}

export function useUpload() {
  const invalidate = useInvalidateLibrary();
  return useMutation({
    mutationFn: ({ file, fields }: { file: File; fields: CommonFields }) => {
      const form = new FormData();
      form.append("file", file);
      if (fields.title) form.append("title", fields.title);
      if (fields.description) form.append("description", fields.description);
      if (fields.category_id) form.append("category_id", fields.category_id);
      if (fields.usage_classifications?.length) form.append("usage_classifications", fields.usage_classifications.join(","));
      if (fields.tags?.length) form.append("tags", fields.tags.join(","));
      if (fields.collection_ids?.length) form.append("collection_ids", fields.collection_ids.join(","));
      return unwrap(
        api.POST("/api/v1/resources/upload", {
          body: form as never,
          bodySerializer: (body) => body as unknown as FormData,
        }),
      );
    },
    onSuccess: invalidate,
  });
}

function withoutEmpty(fields: CommonFields) {
  return clean({
    ...fields,
    usage_classifications: fields.usage_classifications?.length ? (fields.usage_classifications as never) : undefined,
    tags: fields.tags?.length ? fields.tags : undefined,
    collection_ids: fields.collection_ids?.length ? fields.collection_ids : undefined,
    category_id: fields.category_id || undefined,
  });
}

export function useImportUrl() {
  const invalidate = useInvalidateLibrary();
  return useMutation({
    mutationFn: ({ url, fields }: { url: string; fields: CommonFields }) =>
      unwrap(api.POST("/api/v1/resources/import-url", { body: { url, ...withoutEmpty(fields) } })),
    onSuccess: invalidate,
  });
}

export function useCreateNote() {
  const invalidate = useInvalidateLibrary();
  return useMutation({
    mutationFn: ({ title, body, fields }: { title: string; body: string; fields: CommonFields }) =>
      unwrap(api.POST("/api/v1/resources/notes", { body: { ...withoutEmpty(fields), title, body } })),
    onSuccess: invalidate,
  });
}

export function useUpdateResource(id: string) {
  const queryClient = useQueryClient();
  const invalidate = useInvalidateLibrary();
  return useMutation({
    mutationFn: (body: ResourceUpdate) =>
      unwrap(api.PATCH("/api/v1/resources/{resource_id}", { params: { path: { resource_id: id } }, body })),
    onSuccess: async (data) => {
      queryClient.setQueryData(resourceKeys.detail(id), data);
      await invalidate();
    },
  });
}

export function useResourceAction(id: string) {
  const invalidate = useInvalidateLibrary();
  const path = { params: { path: { resource_id: id } } };
  return {
    reprocess: useMutation({
      mutationFn: () => unwrap(api.POST("/api/v1/resources/{resource_id}/reprocess", path)),
      onSuccess: invalidate,
    }),
    remove: useMutation({
      mutationFn: (permanent: boolean) =>
        unwrap(
          api.DELETE("/api/v1/resources/{resource_id}", {
            params: { path: { resource_id: id }, query: { permanent } },
          }),
        ),
      onSuccess: invalidate,
    }),
    restore: useMutation({
      mutationFn: () => unwrap(api.POST("/api/v1/resources/{resource_id}/restore", path)),
      onSuccess: invalidate,
    }),
  };
}

export function useTaxonomyMutations() {
  const invalidate = useInvalidateLibrary();
  return {
    createCollection: useMutation({
      mutationFn: (name: string) => unwrap(api.POST("/api/v1/resource-collections", { body: { name } })),
      onSuccess: invalidate,
    }),
    deleteCollection: useMutation({
      mutationFn: (id: string) =>
        unwrap(api.DELETE("/api/v1/resource-collections/{collection_id}", { params: { path: { collection_id: id } } })),
      onSuccess: invalidate,
    }),
    createCategory: useMutation({
      mutationFn: (name: string) => unwrap(api.POST("/api/v1/resource-categories", { body: { name } })),
      onSuccess: invalidate,
    }),
    deleteCategory: useMutation({
      mutationFn: (id: string) =>
        unwrap(api.DELETE("/api/v1/resource-categories/{category_id}", { params: { path: { category_id: id } } })),
      onSuccess: invalidate,
    }),
    deleteTag: useMutation({
      mutationFn: (id: string) =>
        unwrap(api.DELETE("/api/v1/resource-tags/{tag_id}", { params: { path: { tag_id: id } } })),
      onSuccess: invalidate,
    }),
  };
}

export function useSearch() {
  return useMutation({
    mutationFn: (body: Schemas["SearchIn"]) => unwrap(api.POST("/api/v1/resources/search", { body })),
  });
}
