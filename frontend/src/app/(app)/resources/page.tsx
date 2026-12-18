"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState, type FormEvent } from "react";

import { AddResource } from "@/components/resources/add-resource";
import { StatusBadge, TypeBadge } from "@/components/resources/status-badge";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { errorMessage } from "@/lib/api/errors";
import { useMe } from "@/lib/auth";
import {
  CLASSIFICATION_LABELS,
  PAGE_SIZE,
  useCategories,
  useCollections,
  useLibrary,
  useResourceOptions,
  useTags,
  useTaxonomyMutations,
  type LibraryFilters,
} from "@/lib/resources";

export default function ResourcesPage() {
  const router = useRouter();
  const me = useMe();
  const options = useResourceOptions();
  const [filters, setFilters] = useState<LibraryFilters>({ sort: "recent", offset: 0 });
  const [query, setQuery] = useState("");
  const [adding, setAdding] = useState(false);
  const library = useLibrary(filters);
  const categories = useCategories();
  const collections = useCollections();
  const tags = useTags();
  const taxonomy = useTaxonomyMutations();
  const [newCollection, setNewCollection] = useState("");

  const update = (patch: Partial<LibraryFilters>) => setFilters((f) => ({ ...f, ...patch, offset: 0 }));

  function search(event: FormEvent) {
    event.preventDefault();
    update({ q: query.trim() || undefined, sort: query.trim() ? "relevance" : "recent" });
  }

  const page = library.data;
  const verified = me.data?.email_verified ?? false;

  return (
    <div className="grid gap-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold">Resources</h1>
          <p className="text-sm text-muted-foreground">
            Documents, web pages and notes that inform your writing. You decide how each one may be used.
          </p>
        </div>
        <div className="flex gap-2">
          <Button variant="outline" asChild>
            <Link href="/resources/search">Search passages</Link>
          </Button>
          <Button onClick={() => setAdding((v) => !v)} disabled={!verified} aria-expanded={adding}>
            {adding ? "Close" : "Add resource"}
          </Button>
        </div>
      </div>

      {!verified ? (
        <Alert tone="warning">Confirm your email address to add resources.</Alert>
      ) : null}
      {options.data && !options.data.semantic_search_available ? (
        <Alert tone="info">
          Semantic search is not configured on this server yet. Resources are still processed and searchable by
          keyword; once semantic indexing is enabled, use “Process again” on a resource to index it.
        </Alert>
      ) : null}

      {adding ? (
        <Card>
          <CardHeader>
            <CardTitle>Add a resource</CardTitle>
            <CardDescription>Content you add is private to your workspace.</CardDescription>
          </CardHeader>
          <CardContent>
            <AddResource
              onCreated={(id) => {
                setAdding(false);
                router.push(`/resources/${id}`);
              }}
            />
          </CardContent>
        </Card>
      ) : null}

      <div className="grid gap-6 lg:grid-cols-[1fr_16rem]">
        <section aria-label="Library" className="grid content-start gap-4">
          <form onSubmit={search} className="flex gap-2" role="search">
            <label htmlFor="library-q" className="sr-only">
              Search the library
            </label>
            <Input
              id="library-q"
              placeholder="Search titles, notes and content"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
            <Button type="submit" variant="outline">
              Search
            </Button>
          </form>

          <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
            <Select
              aria-label="Type"
              value={filters.type ?? ""}
              onChange={(e) => update({ type: (e.target.value || undefined) as LibraryFilters["type"] })}
            >
              <option value="">All types</option>
              <option value="document">Documents</option>
              <option value="website">Web pages</option>
              <option value="note">Notes</option>
            </Select>
            <Select
              aria-label="Status"
              value={filters.status ?? ""}
              onChange={(e) => update({ status: (e.target.value || undefined) as LibraryFilters["status"] })}
            >
              <option value="">Any status</option>
              <option value="ready">Ready</option>
              <option value="processing">Processing</option>
              <option value="failed">Needs attention</option>
            </Select>
            <Select
              aria-label="Usage"
              value={filters.classification ?? ""}
              onChange={(e) => update({ classification: e.target.value || undefined })}
            >
              <option value="">Any usage</option>
              {Object.entries(CLASSIFICATION_LABELS).map(([k, v]) => (
                <option key={k} value={k}>
                  {v.label}
                </option>
              ))}
            </Select>
            <Select
              aria-label="Category"
              value={filters.category_id ?? ""}
              onChange={(e) => update({ category_id: e.target.value || undefined })}
            >
              <option value="">Any category</option>
              {categories.data?.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.name}
                </option>
              ))}
            </Select>
          </div>

          <div className="flex flex-wrap items-center gap-2 text-sm">
            {filters.collection_id ? (
              <Badge>
                Collection: {collections.data?.find((c) => c.id === filters.collection_id)?.name ?? "…"}{" "}
                <button className="ml-1" aria-label="Clear collection filter" onClick={() => update({ collection_id: undefined })}>
                  ×
                </button>
              </Badge>
            ) : null}
            {filters.tag ? (
              <Badge>
                Tag: {filters.tag}{" "}
                <button className="ml-1" aria-label="Clear tag filter" onClick={() => update({ tag: undefined })}>
                  ×
                </button>
              </Badge>
            ) : null}
            <label className="ml-auto flex items-center gap-2">
              <input type="checkbox" checked={!!filters.trash} onChange={(e) => update({ trash: e.target.checked })} />
              Show deleted
            </label>
          </div>

          {library.isError ? <Alert tone="error">{errorMessage(library.error)}</Alert> : null}
          {library.isPending ? <p className="text-sm text-muted-foreground">Loading…</p> : null}
          {page && page.items.length === 0 ? (
            <Card>
              <CardContent className="p-6 text-sm text-muted-foreground">
                {filters.q || filters.type || filters.status || filters.classification || filters.category_id
                  ? "Nothing matches these filters."
                  : filters.trash
                    ? "Nothing has been deleted."
                    : "Your library is empty. Add a document, web page or note to get started."}
              </CardContent>
            </Card>
          ) : null}
          {page && page.items.length > 0 ? (
            <ul className="divide-y divide-border rounded-lg border border-border bg-card">
              {page.items.map((r) => (
                <li key={r.id} className="grid gap-1 p-4">
                  <div className="flex flex-wrap items-center gap-2">
                    <Link href={`/resources/${r.id}`} className="font-medium hover:underline">
                      {r.title}
                    </Link>
                    <TypeBadge type={r.resource_type} />
                    <StatusBadge resource={r} />
                  </div>
                  {r.source_label ? <p className="truncate text-xs text-muted-foreground">{r.source_label}</p> : null}
                  <div className="flex flex-wrap gap-1 text-xs text-muted-foreground">
                    <span>{r.usage_classifications.map((c) => CLASSIFICATION_LABELS[c]?.label ?? c).join(", ")}</span>
                    {r.tags.length ? <span>· {r.tags.join(", ")}</span> : null}
                    <span>· added {new Date(r.created_at).toLocaleDateString()}</span>
                  </div>
                </li>
              ))}
            </ul>
          ) : null}
          {page && page.total > PAGE_SIZE ? (
            <div className="flex items-center justify-between text-sm">
              <span className="text-muted-foreground">
                {page.offset + 1}–{Math.min(page.offset + PAGE_SIZE, page.total)} of {page.total}
              </span>
              <div className="flex gap-2">
                <Button
                  variant="outline"
                  size="sm"
                  disabled={page.offset === 0}
                  onClick={() => setFilters((f) => ({ ...f, offset: Math.max(0, (f.offset ?? 0) - PAGE_SIZE) }))}
                >
                  Previous
                </Button>
                <Button
                  variant="outline"
                  size="sm"
                  disabled={page.offset + PAGE_SIZE >= page.total}
                  onClick={() => setFilters((f) => ({ ...f, offset: (f.offset ?? 0) + PAGE_SIZE }))}
                >
                  Next
                </Button>
              </div>
            </div>
          ) : null}
        </section>

        <aside className="grid content-start gap-4" aria-label="Organise">
          <Card>
            <CardHeader className="pb-2">
              <CardTitle className="text-base">Collections</CardTitle>
            </CardHeader>
            <CardContent className="grid gap-2 text-sm">
              {collections.data?.length === 0 ? <p className="text-muted-foreground">No collections yet.</p> : null}
              <ul className="grid gap-1">
                {collections.data?.map((c) => (
                  <li key={c.id} className="flex items-center justify-between gap-2">
                    <button className="truncate text-left hover:underline" onClick={() => update({ collection_id: c.id })}>
                      {c.name}
                    </button>
                    <span className="flex items-center gap-1 text-xs text-muted-foreground">
                      {c.resource_count}
                      <button
                        aria-label={`Delete collection ${c.name}`}
                        className="px-1 hover:text-destructive"
                        onClick={() => {
                          if (window.confirm(`Delete the collection “${c.name}”? Its resources are kept.`)) {
                            taxonomy.deleteCollection.mutate(c.id);
                            if (filters.collection_id === c.id) update({ collection_id: undefined });
                          }
                        }}
                      >
                        ×
                      </button>
                    </span>
                  </li>
                ))}
              </ul>
              <form
                className="flex gap-1"
                onSubmit={(e) => {
                  e.preventDefault();
                  if (newCollection.trim()) {
                    taxonomy.createCollection.mutate(newCollection.trim(), { onSuccess: () => setNewCollection("") });
                  }
                }}
              >
                <label htmlFor="new-collection" className="sr-only">
                  New collection name
                </label>
                <Input
                  id="new-collection"
                  className="h-8"
                  placeholder="New collection"
                  value={newCollection}
                  onChange={(e) => setNewCollection(e.target.value)}
                />
                <Button size="sm" type="submit" variant="outline" disabled={taxonomy.createCollection.isPending}>
                  Add
                </Button>
              </form>
              {taxonomy.createCollection.isError ? (
                <p className="text-xs text-destructive">{errorMessage(taxonomy.createCollection.error)}</p>
              ) : null}
            </CardContent>
          </Card>

          <Card>
            <CardHeader className="pb-2">
              <CardTitle className="text-base">Tags</CardTitle>
            </CardHeader>
            <CardContent className="flex flex-wrap gap-1 text-sm">
              {tags.data?.length === 0 ? <p className="text-muted-foreground">No tags yet.</p> : null}
              {tags.data?.map((t) => (
                <button key={t.id} onClick={() => update({ tag: t.name })} className="rounded-full bg-muted px-2 py-0.5 text-xs hover:underline">
                  {t.name} ({t.resource_count})
                </button>
              ))}
            </CardContent>
          </Card>
        </aside>
      </div>
    </div>
  );
}
