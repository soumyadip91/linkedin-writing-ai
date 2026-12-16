"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useState } from "react";

import { ClassificationPicker } from "@/components/resources/classification-picker";
import { StatusBadge, TypeBadge } from "@/components/resources/status-badge";
import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import { api, unwrap } from "@/lib/api/client";
import { ApiError, errorMessage } from "@/lib/api/errors";
import { useProjects } from "@/lib/content";
import { useImportResource } from "@/lib/dna";
import {
  CLASSIFICATION_LABELS,
  formatBytes,
  isKeywordOnly,
  isProcessing,
  STATUS_LABELS,
  SYSTEM_LABELS,
  splitTags,
  useCategories,
  useCollections,
  useResource,
  useResourceAction,
  useSegments,
  useUpdateResource,
  type ResourceDetail,
} from "@/lib/resources";

export default function ResourceDetailPage() {
  const { id } = useParams<{ id: string }>();
  const resource = useResource(id);

  if (resource.isPending)
    return <p className="text-sm text-muted-foreground">Loading…</p>;
  if (resource.isError) {
    const notFound =
      resource.error instanceof ApiError && resource.error.status === 404;
    return (
      <div className="grid gap-4">
        <Alert tone="error">
          {notFound
            ? "This resource does not exist or is not in your workspace."
            : errorMessage(resource.error)}
        </Alert>
        <Link
          href="/resources"
          className="text-sm text-primary hover:underline"
        >
          Back to resources
        </Link>
      </div>
    );
  }
  return <ResourceView resource={resource.data} />;
}

function ResourceView({ resource }: { resource: ResourceDetail }) {
  const deleted = resource.deleted_at !== null;
  return (
    <div className="grid gap-6">
      <div className="grid gap-2">
        <Link
          href="/resources"
          className="text-sm text-primary hover:underline"
        >
          ← Resources
        </Link>
        <div className="flex flex-wrap items-center gap-2">
          <h1 className="text-2xl font-semibold">{resource.title}</h1>
          <TypeBadge type={resource.resource_type} />
          <StatusBadge resource={resource} />
        </div>
        <Source resource={resource} />
      </div>

      {deleted ? (
        <Alert tone="warning">
          This resource is deleted. Restore it to use it again.
        </Alert>
      ) : null}
      <ProcessingStatus resource={resource} />
      {resource.suggestions && !deleted ? (
        <Suggestions resource={resource} />
      ) : null}
      {/* Keyed on the saved values: the form resets when the server's copy changes, not while the user types. */}
      {!deleted ? (
        <DetailsForm
          key={JSON.stringify(toForm(resource))}
          resource={resource}
        />
      ) : null}
      {!deleted &&
      resource.classification_confirmed &&
      resource.usage_classifications.includes("personal_writing_sample") &&
      resource.processing_status === "ready" ? (
        <UseAsSample id={resource.id} />
      ) : null}
      {!deleted ? (
        <PermissionsForm
          key={JSON.stringify(resource.permission)}
          resource={resource}
        />
      ) : null}
      <Passages resource={resource} />
      <History resource={resource} />
      <UsageHistory id={resource.id} />
      <DangerZone resource={resource} />
    </div>
  );
}

function UseAsSample({ id }: { id: string }) {
  const importer = useImportResource();
  return (
    <Alert
      tone="info"
      className="flex flex-wrap items-center justify-between gap-2"
    >
      <span>
        You marked this as your own writing. Add a copy to your Writing DNA
        samples to learn your style from it.
      </span>
      {importer.isSuccess ? (
        <Link href="/dna/samples" className="text-primary underline">
          Added. View samples
        </Link>
      ) : (
        <Button
          size="sm"
          variant="outline"
          onClick={() =>
            importer.mutate({
              resource_id: id,
              content_type: "linkedin_post",
              authorship: "me",
            })
          }
          disabled={importer.isPending}
        >
          Use as writing sample
        </Button>
      )}
      {importer.isError ? (
        <span className="w-full text-destructive">
          {errorMessage(importer.error)}
        </span>
      ) : null}
    </Alert>
  );
}

function Source({ resource }: { resource: ResourceDetail }) {
  if (resource.url) {
    return (
      <p className="truncate text-sm text-muted-foreground">
        Source:{" "}
        <a
          href={resource.url.final_url ?? resource.url.original_url}
          target="_blank"
          rel="noopener noreferrer nofollow"
          className="underline"
        >
          {resource.url.final_url ?? resource.url.original_url}
        </a>
        {resource.url.retrieved_at
          ? ` · retrieved ${new Date(resource.url.retrieved_at).toLocaleString()}`
          : null}
      </p>
    );
  }
  if (resource.file) {
    return (
      <p className="text-sm text-muted-foreground">
        {resource.file.original_filename} ·{" "}
        {formatBytes(resource.file.size_bytes)}
        {resource.file.page_count
          ? ` · ${resource.file.page_count} pages`
          : null}{" "}
        ·{" "}
        <a
          href={`/api/v1/resources/${resource.id}/download`}
          className="underline"
        >
          Download original
        </a>
      </p>
    );
  }
  return null;
}

function ProcessingStatus({ resource }: { resource: ResourceDetail }) {
  const actions = useResourceAction(resource.id);
  const status = resource.processing_status;
  if (isProcessing(status)) {
    return (
      <Alert tone="info" aria-live="polite">
        {STATUS_LABELS[status] ?? status}… This page updates automatically.
      </Alert>
    );
  }
  if (status === "ready") {
    return (
      <p className="text-sm text-muted-foreground">
        {resource.segment_count} passages ·{" "}
        {resource.char_count?.toLocaleString() ?? 0} characters
        {resource.language ? ` · language: ${resource.language}` : null}
        {resource.embedding_model
          ? ` · semantic index: ${resource.embedding_model}`
          : null}
      </p>
    );
  }
  return (
    <Alert
      tone={isKeywordOnly(resource) ? "warning" : "error"}
      className="grid gap-2"
    >
      <span>{resource.error_message ?? "Processing failed."}</span>
      {resource.retryable && resource.deleted_at === null ? (
        <div>
          <Button
            size="sm"
            variant="outline"
            onClick={() => actions.reprocess.mutate()}
            disabled={actions.reprocess.isPending}
          >
            Process again
          </Button>
        </div>
      ) : null}
      {actions.reprocess.isError ? (
        <span>{errorMessage(actions.reprocess.error)}</span>
      ) : null}
    </Alert>
  );
}

function Suggestions({ resource }: { resource: ResourceDetail }) {
  const categories = useCategories();
  const update = useUpdateResource(resource.id);
  const s = resource.suggestions as {
    category?: string;
    usage_classifications?: { value: string; confidence: number }[];
    tags?: string[];
    summary?: string;
  };
  const category = categories.data?.find((c) => c.slug === s.category);
  function apply() {
    update.mutate({
      category_id: category?.id ?? resource.category_id,
      usage_classifications: s.usage_classifications?.length
        ? (s.usage_classifications.map((c) => c.value) as never)
        : undefined,
      tags: Array.from(new Set([...resource.tags, ...(s.tags ?? [])])),
    });
  }
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">Suggestions</CardTitle>
        <CardDescription>
          Generated automatically from the content. Nothing is applied until you
          choose to; usage permissions change only when you confirm.
        </CardDescription>
      </CardHeader>
      <CardContent className="grid gap-2 text-sm">
        {s.summary ? <p>{s.summary}</p> : null}
        {category ? <p>Category: {category.name}</p> : null}
        {s.usage_classifications?.length ? (
          <p>
            Usage:{" "}
            {s.usage_classifications
              .map(
                (c) =>
                  `${CLASSIFICATION_LABELS[c.value]?.label ?? c.value} (${Math.round(c.confidence * 100)}%)`,
              )
              .join(", ")}
          </p>
        ) : null}
        {s.tags?.length ? <p>Tags: {s.tags.join(", ")}</p> : null}
        <div>
          <Button size="sm" onClick={apply} disabled={update.isPending}>
            Apply suggestions
          </Button>
        </div>
        {update.isError ? (
          <Alert tone="error">{errorMessage(update.error)}</Alert>
        ) : null}
      </CardContent>
    </Card>
  );
}

function DetailsForm({ resource }: { resource: ResourceDetail }) {
  const categories = useCategories();
  const collections = useCollections();
  const update = useUpdateResource(resource.id);
  const [form, setForm] = useState(() => toForm(resource));

  const set = <K extends keyof ReturnType<typeof toForm>>(
    key: K,
    value: ReturnType<typeof toForm>[K],
  ) => setForm((f) => ({ ...f, [key]: value }));

  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">Details</CardTitle>
      </CardHeader>
      <CardContent>
        <form
          className="grid gap-4"
          onSubmit={(e) => {
            e.preventDefault();
            update.mutate({
              title: form.title.trim() || resource.title,
              description: form.description,
              user_notes: form.user_notes,
              category_id: form.category_id || null,
              tags: splitTags(form.tags),
              collection_ids: form.collection_ids,
              usage_classifications:
                form.classifications.length &&
                form.classifications.join() !==
                  resource.usage_classifications.join()
                  ? (form.classifications as never)
                  : undefined,
              metadata: {
                author: form.author || null,
                publisher: form.publisher || null,
                published_at: form.published_at || null,
              },
            });
          }}
        >
          <FormField id="d-title" label="Title">
            <Input
              id="d-title"
              value={form.title}
              maxLength={300}
              onChange={(e) => set("title", e.target.value)}
            />
          </FormField>
          <FormField id="d-description" label="Description">
            <Textarea
              id="d-description"
              rows={2}
              value={form.description}
              onChange={(e) => set("description", e.target.value)}
            />
          </FormField>
          <FormField
            id="d-notes"
            label="Your notes"
            hint="Private notes about why this matters to you."
          >
            <Textarea
              id="d-notes"
              rows={3}
              value={form.user_notes}
              onChange={(e) => set("user_notes", e.target.value)}
            />
          </FormField>
          <div className="grid gap-4 sm:grid-cols-2">
            <FormField id="d-category" label="Category">
              <Select
                id="d-category"
                value={form.category_id}
                onChange={(e) => set("category_id", e.target.value)}
              >
                <option value="">None</option>
                {categories.data?.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name}
                  </option>
                ))}
              </Select>
            </FormField>
            <FormField
              id="d-tags"
              label="Tags"
              hint="Separate tags with commas."
            >
              <Input
                id="d-tags"
                value={form.tags}
                onChange={(e) => set("tags", e.target.value)}
              />
            </FormField>
            <FormField id="d-author" label="Author">
              <Input
                id="d-author"
                value={form.author}
                maxLength={300}
                onChange={(e) => set("author", e.target.value)}
              />
            </FormField>
            <FormField id="d-publisher" label="Publisher">
              <Input
                id="d-publisher"
                value={form.publisher}
                maxLength={300}
                onChange={(e) => set("publisher", e.target.value)}
              />
            </FormField>
            <FormField id="d-published" label="Published on">
              <Input
                id="d-published"
                type="date"
                value={form.published_at}
                onChange={(e) => set("published_at", e.target.value)}
              />
            </FormField>
          </div>
          {collections.data?.length ? (
            <fieldset className="grid gap-1">
              <legend className="mb-1 text-sm font-medium">Collections</legend>
              {collections.data.map((c) => (
                <label key={c.id} className="flex items-center gap-2 text-sm">
                  <input
                    type="checkbox"
                    checked={form.collection_ids.includes(c.id)}
                    onChange={(e) =>
                      set(
                        "collection_ids",
                        e.target.checked
                          ? [...form.collection_ids, c.id]
                          : form.collection_ids.filter((x) => x !== c.id),
                      )
                    }
                  />
                  {c.name}
                </label>
              ))}
            </fieldset>
          ) : null}
          <ClassificationPicker
            idPrefix="edit"
            value={form.classifications}
            onChange={(v) => set("classifications", v)}
          />
          {!resource.classification_confirmed ? (
            <p className="text-xs text-muted-foreground">
              Not yet confirmed: this resource is used only when you select it
              explicitly. Saving a usage choice confirms it and updates the
              permissions below.
            </p>
          ) : null}
          {update.isError ? (
            <Alert tone="error">{errorMessage(update.error)}</Alert>
          ) : null}
          {update.isSuccess ? <Alert tone="success">Saved.</Alert> : null}
          <div>
            <Button
              type="submit"
              disabled={update.isPending || form.classifications.length === 0}
            >
              Save details
            </Button>
          </div>
        </form>
      </CardContent>
    </Card>
  );
}

function toForm(r: ResourceDetail) {
  return {
    title: r.title,
    description: r.description ?? "",
    user_notes: r.user_notes ?? "",
    category_id: r.category_id ?? "",
    tags: r.tags.join(", "),
    collection_ids: r.collections.map((c) => c.id),
    classifications: [...r.usage_classifications],
    author: r.metadata?.author ?? "",
    publisher: r.metadata?.publisher ?? "",
    published_at: r.metadata?.published_at ?? "",
  };
}

function PermissionsForm({ resource }: { resource: ResourceDetail }) {
  const update = useUpdateResource(resource.id);
  const initial = resource.permission ?? {
    scope: "all_projects",
    allowed_systems: [],
    excluded_systems: [],
  };
  const [scope, setScope] = useState(initial.scope);
  const [allowed, setAllowed] = useState<string[]>(initial.allowed_systems);
  const [excluded, setExcluded] = useState<string[]>(initial.excluded_systems);
  const [projectIds, setProjectIds] = useState<string[]>(
    initial.project_ids ?? [],
  );
  const projects = useProjects();

  const toggle = (list: string[], key: string) =>
    list.includes(key) ? list.filter((k) => k !== key) : [...list, key];

  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">Usage permissions</CardTitle>
        <CardDescription>
          Which parts of the writing system may read this resource. Exclusions
          always win, even when you select the resource for a specific piece of
          writing.
        </CardDescription>
      </CardHeader>
      <CardContent className="grid gap-4">
        <FormField id="p-scope" label="Scope">
          <Select
            id="p-scope"
            value={scope}
            onChange={(e) => setScope(e.target.value)}
          >
            <option value="all_projects">All writing</option>
            <option value="collection_only">
              Only when working within one of its collections
            </option>
            <option value="selected_projects">Only selected projects</option>
          </Select>
        </FormField>
        {scope === "selected_projects" ? (
          <fieldset className="grid gap-1">
            <legend className="mb-1 text-sm font-medium">Projects</legend>
            {projects.data?.length ? (
              projects.data.map((p) => (
                <label key={p.id} className="flex items-center gap-2 text-sm">
                  <input
                    type="checkbox"
                    checked={projectIds.includes(p.id)}
                    onChange={() => setProjectIds(toggle(projectIds, p.id))}
                  />
                  {p.title}
                </label>
              ))
            ) : (
              <p className="text-sm text-muted-foreground">
                No projects yet. Create one in the{" "}
                <Link href="/studio" className="underline">
                  Writing Studio
                </Link>
                .
              </p>
            )}
          </fieldset>
        ) : null}
        <div className="grid gap-4 sm:grid-cols-2">
          <fieldset className="grid gap-1">
            <legend className="mb-1 text-sm font-medium">Allowed</legend>
            {Object.entries(SYSTEM_LABELS).map(([key, label]) => (
              <label key={key} className="flex items-center gap-2 text-sm">
                <input
                  type="checkbox"
                  checked={allowed.includes(key)}
                  disabled={excluded.includes(key)}
                  onChange={() => setAllowed(toggle(allowed, key))}
                />
                {label}
              </label>
            ))}
          </fieldset>
          <fieldset className="grid gap-1">
            <legend className="mb-1 text-sm font-medium">Never use for</legend>
            {Object.entries(SYSTEM_LABELS).map(([key, label]) => (
              <label key={key} className="flex items-center gap-2 text-sm">
                <input
                  type="checkbox"
                  checked={excluded.includes(key)}
                  onChange={() => setExcluded(toggle(excluded, key))}
                />
                {label}
              </label>
            ))}
          </fieldset>
        </div>
        {update.isError ? (
          <Alert tone="error">{errorMessage(update.error)}</Alert>
        ) : null}
        <div>
          <Button
            variant="outline"
            disabled={update.isPending}
            onClick={() =>
              update.mutate({
                permission: {
                  scope: scope as "all_projects",
                  allowed_systems: allowed.filter(
                    (a) => !excluded.includes(a),
                  ) as never,
                  excluded_systems: excluded as never,
                  project_ids:
                    scope === "selected_projects" ? projectIds : [],
                },
              })
            }
          >
            Save permissions
          </Button>
        </div>
      </CardContent>
    </Card>
  );
}

function Passages({ resource }: { resource: ResourceDetail }) {
  const [open, setOpen] = useState(false);
  const [offset, setOffset] = useState(0);
  const segments = useSegments(
    resource.id,
    offset,
    open && resource.segment_count > 0,
  );
  if (resource.segment_count === 0) return null;
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">
          Passages ({resource.segment_count})
        </CardTitle>
        <CardDescription>
          The text exactly as it is searched and quoted.
        </CardDescription>
      </CardHeader>
      <CardContent className="grid gap-3">
        {!open ? (
          <div>
            <Button size="sm" variant="outline" onClick={() => setOpen(true)}>
              Show passages
            </Button>
          </div>
        ) : null}
        {segments.isError ? (
          <Alert tone="error">{errorMessage(segments.error)}</Alert>
        ) : null}
        {segments.data?.items.map((s) => (
          <article
            key={s.id}
            className="rounded-md border border-border p-3 text-sm"
          >
            <p className="mb-1 text-xs text-muted-foreground">
              #{s.ordinal + 1}
              {s.heading_path ? ` · ${s.heading_path}` : null}
              {s.page ? ` · page ${s.page}` : null} · {s.token_count} tokens
            </p>
            <p className="whitespace-pre-wrap">{s.text}</p>
          </article>
        ))}
        {open && segments.data && segments.data.total > 20 ? (
          <div className="flex gap-2">
            <Button
              size="sm"
              variant="outline"
              disabled={offset === 0}
              onClick={() => setOffset(Math.max(0, offset - 20))}
            >
              Previous
            </Button>
            <Button
              size="sm"
              variant="outline"
              disabled={offset + 20 >= segments.data.total}
              onClick={() => setOffset(offset + 20)}
            >
              Next
            </Button>
          </div>
        ) : null}
      </CardContent>
    </Card>
  );
}

function History({ resource }: { resource: ResourceDetail }) {
  if (resource.history.length === 0) return null;
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">Processing history</CardTitle>
      </CardHeader>
      <CardContent>
        <table className="w-full text-left text-sm">
          <thead className="text-xs text-muted-foreground">
            <tr>
              <th className="py-1 font-medium">Step</th>
              <th className="py-1 font-medium">Attempt</th>
              <th className="py-1 font-medium">Result</th>
              <th className="py-1 font-medium">Started</th>
            </tr>
          </thead>
          <tbody>
            {resource.history.map((h, i) => (
              <tr key={i} className="border-t border-border">
                <td className="py-1">{STATUS_LABELS[h.stage] ?? h.stage}</td>
                <td className="py-1">{h.attempt}</td>
                <td className="py-1">
                  {h.status}
                  {h.error_code ? ` (${h.error_code})` : null}
                </td>
                <td className="py-1">
                  {new Date(h.started_at).toLocaleString()}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </CardContent>
    </Card>
  );
}

function UsageHistory({ id }: { id: string }) {
  const usage = useQuery({
    queryKey: ["resources", "usage", id],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/resources/{resource_id}/usage", {
          params: { path: { resource_id: id } },
        }),
      ),
  });
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">Where it was used</CardTitle>
      </CardHeader>
      <CardContent className="text-sm text-muted-foreground">
        {usage.data && !usage.data.available ? usage.data.note : null}
        {usage.data?.available && usage.data.items.length === 0
          ? "Not used in any writing yet."
          : null}
      </CardContent>
    </Card>
  );
}

function DangerZone({ resource }: { resource: ResourceDetail }) {
  const router = useRouter();
  const actions = useResourceAction(resource.id);
  const deleted = resource.deleted_at !== null;
  const error = actions.remove.error ?? actions.restore.error;
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">
          {deleted ? "Deleted resource" : "Delete"}
        </CardTitle>
        <CardDescription>
          {deleted
            ? "Restore it, or delete it permanently together with its stored file and index."
            : "Deleted resources stop being used immediately and can be restored from “Show deleted”."}
        </CardDescription>
      </CardHeader>
      <CardContent className="flex flex-wrap gap-2">
        {deleted ? (
          <Button
            variant="outline"
            onClick={() => actions.restore.mutate()}
            disabled={actions.restore.isPending}
          >
            Restore
          </Button>
        ) : (
          <Button
            variant="outline"
            onClick={() => actions.remove.mutate(false)}
            disabled={actions.remove.isPending}
          >
            Delete
          </Button>
        )}
        <Button
          variant="destructive"
          disabled={actions.remove.isPending}
          onClick={() => {
            if (
              window.confirm(
                "Delete this resource permanently? This cannot be undone.",
              )
            ) {
              actions.remove.mutate(true, {
                onSuccess: () => router.push("/resources"),
              });
            }
          }}
        >
          Delete permanently
        </Button>
        {error ? (
          <Alert tone="error" className="w-full">
            {errorMessage(error)}
          </Alert>
        ) : null}
      </CardContent>
    </Card>
  );
}
