"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useState, type FormEvent } from "react";

import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import {
  LIBRARY_STATUSES,
  LIBRARY_TYPE_LABELS,
  libraryHref,
  libraryStatusLabel,
  useDeleteLibraryItem,
  useLibrary,
  type LibraryItem,
  type LibraryQuery,
  type LibraryType,
} from "@/lib/account";
import { errorMessage } from "@/lib/api/errors";
import { CONTENT_TYPE_LABELS, type ContentType } from "@/lib/content";

const PAGE = 20;
const TYPES: LibraryType[] = ["draft", "project", "research"];

function isType(value: string | null): value is LibraryType {
  return value === "draft" || value === "project" || value === "research";
}

export default function LibraryPage() {
  return (
    <Suspense>
      <LibraryContent />
    </Suspense>
  );
}

function LibraryContent() {
  const params = useSearchParams();
  const initialType = params.get("type");
  const [query, setQuery] = useState<LibraryQuery>({ type: isType(initialType) ? initialType : undefined });
  const [draft, setDraft] = useState({ q: "", from: "", to: "" });
  const [offset, setOffset] = useState(0);
  const library = useLibrary({ ...query, limit: PAGE, offset });

  const apply = (next: LibraryQuery) => {
    setQuery(next);
    setOffset(0);
  };
  const onSearch = (e: FormEvent) => {
    e.preventDefault();
    if (draft.from && draft.to && draft.from > draft.to) return;
    apply({ ...query, q: draft.q, from: draft.from || undefined, to: draft.to || undefined });
  };
  const dateError = draft.from && draft.to && draft.from > draft.to ? "The start date is after the end date." : undefined;
  const page = library.data;
  const filtered = Boolean(query.type || query.status || query.q || query.from || query.to);

  return (
    <div className="grid gap-6">
      <div>
        <h1 className="text-2xl font-semibold">Library</h1>
        <p className="text-sm text-muted-foreground">Your drafts, projects and research in one place.</p>
      </div>

      <Card>
        <CardContent className="pt-6">
          <form onSubmit={onSearch} className="grid gap-4 sm:grid-cols-2 lg:grid-cols-6 lg:items-end" aria-label="Filter the library">
            <div className="lg:col-span-2">
              <FormField id="library-q" label="Search">
                <Input
                  id="library-q"
                  type="search"
                  value={draft.q}
                  maxLength={200}
                  onChange={(e) => setDraft({ ...draft, q: e.target.value })}
                  placeholder="Title or text"
                />
              </FormField>
            </div>
            <FormField id="library-type" label="Type">
              <Select
                id="library-type"
                value={query.type ?? ""}
                onChange={(e) =>
                  apply({ ...query, type: isType(e.target.value) ? e.target.value : undefined, status: undefined })
                }
              >
                <option value="">All types</option>
                {TYPES.map((t) => (
                  <option key={t} value={t}>
                    {LIBRARY_TYPE_LABELS[t]}
                  </option>
                ))}
              </Select>
            </FormField>
            <FormField id="library-status" label="Status" hint={query.type ? undefined : "Choose a type first"}>
              <Select
                id="library-status"
                value={query.status ?? ""}
                disabled={!query.type}
                onChange={(e) => apply({ ...query, status: e.target.value || undefined })}
              >
                <option value="">Any status</option>
                {(query.type ? LIBRARY_STATUSES[query.type] : []).map((s) => (
                  <option key={s.value} value={s.value}>
                    {s.label}
                  </option>
                ))}
              </Select>
            </FormField>
            <FormField id="library-from" label="Changed from">
              <Input
                id="library-from"
                type="date"
                value={draft.from}
                onChange={(e) => setDraft({ ...draft, from: e.target.value })}
              />
            </FormField>
            <FormField id="library-to" label="Changed until" error={dateError}>
              <Input
                id="library-to"
                type="date"
                value={draft.to}
                aria-invalid={dateError ? true : undefined}
                aria-describedby={dateError ? "library-to-error" : undefined}
                onChange={(e) => setDraft({ ...draft, to: e.target.value })}
              />
            </FormField>
            <div className="flex flex-wrap gap-2 sm:col-span-2 lg:col-span-6">
              <Button type="submit" disabled={Boolean(dateError)}>
                Search
              </Button>
              {filtered ? (
                <Button
                  type="button"
                  variant="outline"
                  onClick={() => {
                    setDraft({ q: "", from: "", to: "" });
                    apply({});
                  }}
                >
                  Clear filters
                </Button>
              ) : null}
            </div>
          </form>
        </CardContent>
      </Card>

      {library.isPending ? (
        <p role="status" className="text-sm text-muted-foreground">
          Loading your library…
        </p>
      ) : null}
      {library.isError ? (
        <Alert tone="error" className="flex flex-wrap items-center justify-between gap-3">
          <span>{errorMessage(library.error)}</span>
          <Button size="sm" variant="outline" onClick={() => library.refetch()}>
            Try again
          </Button>
        </Alert>
      ) : null}

      {page ? (
        <section aria-labelledby="library-results" className="grid gap-3">
          <h2 id="library-results" className="text-sm text-muted-foreground" aria-live="polite">
            {page.total === 0
              ? filtered
                ? "Nothing matches these filters."
                : "Your library is empty."
              : `${page.total} ${page.total === 1 ? "item" : "items"}`}
          </h2>
          {page.total === 0 && !filtered ? (
            <Card>
              <CardContent className="grid gap-2 pt-6 text-sm">
                <p>Drafts you write in the Studio and research you run appear here.</p>
                <div className="flex flex-wrap gap-2">
                  <Button asChild>
                    <Link href="/studio">Write a draft</Link>
                  </Button>
                  <Button asChild variant="outline">
                    <Link href="/research">Research a topic</Link>
                  </Button>
                </div>
              </CardContent>
            </Card>
          ) : null}
          <ul className="grid gap-3">
            {page.items.map((item) => (
              <LibraryRow key={`${item.type}-${item.id}`} item={item} />
            ))}
          </ul>
          {page.total > PAGE ? (
            <nav aria-label="Library pages" className="flex items-center justify-between gap-3 text-sm">
              <Button variant="outline" size="sm" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}>
                Previous
              </Button>
              <span className="text-muted-foreground">
                {offset + 1}–{Math.min(offset + PAGE, page.total)} of {page.total}
              </span>
              <Button
                variant="outline"
                size="sm"
                disabled={offset + PAGE >= page.total}
                onClick={() => setOffset(offset + PAGE)}
              >
                Next
              </Button>
            </nav>
          ) : null}
        </section>
      ) : null}
    </div>
  );
}

function LibraryRow({ item }: { item: LibraryItem }) {
  const remove = useDeleteLibraryItem();
  const [confirming, setConfirming] = useState(false);
  const updated = new Date(item.updated_at).toLocaleDateString(undefined, { dateStyle: "medium" });
  const kind = LIBRARY_TYPE_LABELS[item.type].toLowerCase();
  return (
    <li>
      <Card>
        <CardContent className="grid gap-2 pt-6">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="grid min-w-0 gap-1">
              <div className="flex flex-wrap items-center gap-2">
                <Badge tone="neutral">{LIBRARY_TYPE_LABELS[item.type]}</Badge>
                <Badge tone="info">{libraryStatusLabel(item)}</Badge>
                {item.content_type ? (
                  <span className="text-xs text-muted-foreground">
                    {CONTENT_TYPE_LABELS[item.content_type as ContentType] ?? item.content_type}
                  </span>
                ) : null}
              </div>
              <Link href={libraryHref(item)} className="break-words font-medium text-primary hover:underline">
                {item.title}
              </Link>
            </div>
            <span className="text-xs text-muted-foreground">Updated {updated}</span>
          </div>
          {item.excerpt ? <p className="line-clamp-2 text-sm text-muted-foreground">{item.excerpt}</p> : null}
          <div className="flex flex-wrap items-center gap-2">
            {confirming ? (
              <>
                <span className="text-sm">
                  Delete this {kind}?{item.type === "project" ? " Its drafts stay in the library." : ""}
                </span>
                <Button
                  size="sm"
                  variant="destructive"
                  disabled={remove.isPending}
                  onClick={() => remove.mutate(item, { onSuccess: () => setConfirming(false) })}
                >
                  {remove.isPending ? "Deleting…" : "Delete"}
                </Button>
                <Button size="sm" variant="outline" onClick={() => setConfirming(false)} disabled={remove.isPending}>
                  Keep
                </Button>
              </>
            ) : (
              <Button size="sm" variant="ghost" onClick={() => setConfirming(true)}>
                Delete<span className="sr-only"> {item.title}</span>
              </Button>
            )}
          </div>
          {remove.isError ? <Alert tone="error">{errorMessage(remove.error)}</Alert> : null}
        </CardContent>
      </Card>
    </li>
  );
}
