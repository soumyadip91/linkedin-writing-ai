"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";

import { api, unwrap, type Schemas } from "./api/client";
import { meQueryKey } from "./auth";
import { SESSION_STATUS_LABELS } from "./research";

export type Dashboard = Schemas["DashboardOut"];
export type Usage = Schemas["AccountUsageOut"];
export type Meter = Schemas["MeterOut"];
export type LibraryItem = Schemas["LibraryItemOut"];
export type LibraryPage = Schemas["LibraryPageOut"];
export type DataExport = Schemas["ExportOut"];
export type LibraryType = LibraryItem["type"];
export type ProfileUpdate = Schemas["ProfileUpdate"];

export type LibraryQuery = {
  type?: LibraryType;
  q?: string;
  status?: string;
  from?: string;
  to?: string;
  limit?: number;
  offset?: number;
};

export const LIBRARY_TYPE_LABELS: Record<LibraryType, string> = {
  draft: "Draft",
  project: "Project",
  research: "Research",
};

export const EXPORT_STATUS: Record<DataExport["status"], { label: string; tone: "neutral" | "info" | "success" | "warning" | "error" }> = {
  queued: { label: "Queued", tone: "info" },
  running: { label: "Preparing", tone: "info" },
  ready: { label: "Ready", tone: "success" },
  failed: { label: "Failed", tone: "error" },
  expired: { label: "Expired", tone: "neutral" },
};

/** Status filter options per item type (the API accepts any of these as `status`). */
export const LIBRARY_STATUSES: Record<LibraryType, { value: string; label: string }[]> = {
  draft: [
    { value: "draft", label: "Draft" },
    { value: "final", label: "Final" },
    { value: "exported", label: "Exported" },
  ],
  project: [
    { value: "active", label: "Active" },
    { value: "archived", label: "Archived" },
  ],
  research: Object.entries(SESSION_STATUS_LABELS).map(([value, label]) => ({ value, label })),
};

export function libraryStatusLabel(item: Pick<LibraryItem, "type" | "status">): string {
  return LIBRARY_STATUSES[item.type].find((s) => s.value === item.status)?.label ?? item.status;
}

/** Where a Library item opens. Projects have no page of their own: they open the Studio. */
export function libraryHref(item: Pick<LibraryItem, "type" | "id">): string {
  if (item.type === "draft") return `/studio/drafts/${item.id}`;
  if (item.type === "research") return `/research/${item.id}`;
  return `/studio`;
}

export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < 1024) return `${Math.max(0, Math.round(bytes || 0))} B`;
  const units = ["KB", "MB", "GB", "TB"];
  let value = bytes / 1024;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${value >= 10 ? Math.round(value) : value.toFixed(1)} ${units[unit]}`;
}

/** Share of a limit used, 0–100, for progress bars. A limit of 0 reads as full. */
export function meterPercent(meter: Meter): number {
  if (meter.limit <= 0) return 100;
  return Math.min(100, Math.max(0, Math.round((meter.used / meter.limit) * 100)));
}

export function meterTone(meter: Meter): "ok" | "warning" | "full" {
  const pct = meterPercent(meter);
  if (pct >= 100) return "full";
  return pct >= 80 ? "warning" : "ok";
}

/** Turns the Library filter form into API query parameters, dropping empty values. Dates are whole days. */
export function libraryParams(q: LibraryQuery): Record<string, string | number> {
  const out: Record<string, string | number> = {};
  if (q.type) out.type = q.type;
  if (q.q && q.q.trim()) out.q = q.q.trim();
  if (q.status) out.status = q.status;
  if (q.from) out.from = `${q.from}T00:00:00Z`;
  if (q.to) out.to = `${q.to}T23:59:59Z`;
  out.limit = q.limit ?? 20;
  out.offset = q.offset ?? 0;
  return out;
}

export const accountKeys = {
  dashboard: ["dashboard"] as const,
  usage: ["account", "usage"] as const,
  exports: ["account", "exports"] as const,
  library: (q: LibraryQuery) => ["library", libraryParams(q)] as const,
};

export function useDashboard() {
  return useQuery({ queryKey: accountKeys.dashboard, queryFn: () => unwrap(api.GET("/api/v1/dashboard")) });
}

export function useUsage() {
  return useQuery({ queryKey: accountKeys.usage, queryFn: () => unwrap(api.GET("/api/v1/account/usage")) });
}

export function useLibrary(q: LibraryQuery) {
  return useQuery({
    queryKey: accountKeys.library(q),
    queryFn: () => unwrap(api.GET("/api/v1/library", { params: { query: libraryParams(q) as never } })),
    placeholderData: (previous) => previous,
  });
}

export function useDeleteLibraryItem() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (item: Pick<LibraryItem, "type" | "id">) => {
      if (item.type === "draft") {
        return unwrap(api.DELETE("/api/v1/content/{draft_id}", { params: { path: { draft_id: item.id } } }));
      }
      if (item.type === "project") {
        return unwrap(
          api.DELETE("/api/v1/content/projects/{project_id}", { params: { path: { project_id: item.id } } }),
        );
      }
      return unwrap(api.DELETE("/api/v1/research/{session_id}", { params: { path: { session_id: item.id } } }));
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["library"] });
      void queryClient.invalidateQueries({ queryKey: accountKeys.dashboard });
      void queryClient.invalidateQueries({ queryKey: ["content"] });
      void queryClient.invalidateQueries({ queryKey: ["research"] });
    },
  });
}

export function useUpdateProfile() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: ProfileUpdate) => unwrap(api.PUT("/api/v1/account/profile", { body })),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: meQueryKey });
      void queryClient.invalidateQueries({ queryKey: ["profile"] });
    },
  });
}

export function useExports() {
  return useQuery({
    queryKey: accountKeys.exports,
    queryFn: () => unwrap(api.GET("/api/v1/account/exports")),
    refetchInterval: (q) => (q.state.data?.some((e) => e.status === "queued" || e.status === "running") ? 3000 : false),
  });
}

export function useRequestExport() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => unwrap(api.POST("/api/v1/account/exports")),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: accountKeys.exports }),
  });
}

export function exportDownloadUrl(id: string): string {
  return `/api/v1/account/exports/${encodeURIComponent(id)}/download`;
}

export function useDeleteAccount() {
  const queryClient = useQueryClient();
  const router = useRouter();
  return useMutation({
    mutationFn: (password: string) =>
      unwrap(api.DELETE("/api/v1/account", { body: { password, confirm: "DELETE" } })),
    onSuccess: () => {
      queryClient.clear();
      router.replace("/login?notice=deleted");
    },
  });
}
