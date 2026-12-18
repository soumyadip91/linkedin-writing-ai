"use client";

import Link from "next/link";
import { useState, type FormEvent } from "react";

import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { errorMessage } from "@/lib/api/errors";
import { useSearch } from "@/lib/resources";

type Mode = "hybrid" | "keyword" | "semantic";

export default function ResourceSearchPage() {
  const [query, setQuery] = useState("");
  const [mode, setMode] = useState<Mode>("hybrid");
  const search = useSearch();

  function submit(event: FormEvent) {
    event.preventDefault();
    if (query.trim()) search.mutate({ query: query.trim(), mode, limit: 20, per_resource: 3, filters: {} });
  }

  const result = search.data;
  return (
    <div className="grid gap-6">
      <div className="grid gap-1">
        <Link href="/resources" className="text-sm text-primary hover:underline">
          ← Resources
        </Link>
        <h1 className="text-2xl font-semibold">Search passages</h1>
        <p className="text-sm text-muted-foreground">
          Find the exact passages in your library that discuss a topic. Results show where each passage comes from.
        </p>
      </div>

      <form onSubmit={submit} role="search" className="flex flex-wrap gap-2">
        <label htmlFor="passage-q" className="sr-only">
          Question or topic
        </label>
        <Input
          id="passage-q"
          className="min-w-64 flex-1"
          placeholder="e.g. how do others price usage-based plans?"
          value={query}
          maxLength={500}
          onChange={(e) => setQuery(e.target.value)}
        />
        <label htmlFor="passage-mode" className="sr-only">
          Search mode
        </label>
        <Select id="passage-mode" className="w-44" value={mode} onChange={(e) => setMode(e.target.value as Mode)}>
          <option value="hybrid">Best match (hybrid)</option>
          <option value="semantic">Meaning (semantic)</option>
          <option value="keyword">Exact words (keyword)</option>
        </Select>
        <Button type="submit" disabled={search.isPending}>
          {search.isPending ? "Searching…" : "Search"}
        </Button>
      </form>

      {search.isError ? <Alert tone="error">{errorMessage(search.error)}</Alert> : null}
      {result?.notice ? <Alert tone="info">{result.notice}</Alert> : null}
      {result && result.hits.length === 0 ? (
        <p className="text-sm text-muted-foreground">No passages match. Try different words or add more resources.</p>
      ) : null}
      {result && result.hits.length > 0 ? (
        <ol className="grid gap-3" aria-label="Results">
          {result.hits.map((hit) => (
            <li key={hit.segment_id} className="rounded-lg border border-border bg-card p-4 text-sm">
              <div className="mb-1 flex flex-wrap items-baseline justify-between gap-2">
                <Link href={`/resources/${hit.resource_id}`} className="font-medium hover:underline">
                  {hit.resource_title}
                </Link>
                <span className="text-xs text-muted-foreground">
                  {hit.heading_path ? `${hit.heading_path} · ` : null}
                  {hit.page ? `page ${hit.page} · ` : null}
                  passage {hit.ordinal + 1}
                </span>
              </div>
              <p className="line-clamp-6 whitespace-pre-wrap text-muted-foreground">{hit.text}</p>
              <p className="mt-2 text-xs text-muted-foreground">
                {[hit.keyword_rank ? `keyword #${hit.keyword_rank}` : null, hit.semantic_rank ? `semantic #${hit.semantic_rank}` : null]
                  .filter(Boolean)
                  .join(" · ")}
              </p>
            </li>
          ))}
        </ol>
      ) : null}
    </div>
  );
}
