"use client";

import Link from "next/link";
import { useState, type FormEvent } from "react";

import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { FormField } from "@/components/ui/form-field";
import { Select } from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import { errorMessage } from "@/lib/api/errors";
import { CONTENT_TYPE_LABELS } from "@/lib/dna";
import {
  KIND_LABELS,
  STATUS_LABELS,
  useModes,
  usePublications,
  useRetrievalTest,
  type RetrievalTestIn,
  type RetrievalTestOut,
} from "@/lib/mastery";

type ContentType = NonNullable<RetrievalTestIn["content_type"]>;

export default function RetrievalTestPage() {
  const modes = useModes();
  const publications = usePublications();
  const test = useRetrievalTest();
  const [query, setQuery] = useState("");
  const [mode, setMode] = useState("");
  const [contentType, setContentType] = useState("");
  const [k, setK] = useState(8);
  const [publicationId, setPublicationId] = useState("");
  const [semantic, setSemantic] = useState(true);
  const searchable = publications.data?.filter((p) => ["active", "blocked", "superseded"].includes(p.status)) ?? [];

  function submit(e: FormEvent) {
    e.preventDefault();
    test.mutate({
      query,
      mode: mode || null,
      content_type: (contentType || null) as ContentType | null,
      k,
      publication_id: publicationId || null,
      semantic,
    });
  }

  return (
    <div className="grid gap-6">
      <Card>
        <CardHeader>
          <CardTitle>Retrieval test</CardTitle>
          <CardDescription>
            Run a writing request through retrieval exactly as drafting will, and see which knowledge is selected and
            why. Test a blocked publication to understand what it would change.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <form onSubmit={submit} className="grid gap-4">
            <FormField id="t-query" label="Writing request">
              <Textarea
                id="t-query"
                rows={2}
                placeholder="Write a contrarian post arguing most teams should cut interview rounds"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
              />
            </FormField>
            <div className="grid gap-4 sm:grid-cols-4">
              <FormField id="t-mode" label="Mode">
                <Select id="t-mode" value={mode} onChange={(e) => setMode(e.target.value)}>
                  <option value="">No mode</option>
                  {modes.data?.map((m) => (
                    <option key={m.slug} value={m.slug}>
                      {m.name}
                    </option>
                  ))}
                </Select>
              </FormField>
              <FormField id="t-type" label="Content type">
                <Select id="t-type" value={contentType} onChange={(e) => setContentType(e.target.value)}>
                  <option value="">Any</option>
                  {Object.entries(CONTENT_TYPE_LABELS).map(([value, label]) => (
                    <option key={value} value={value}>
                      {label}
                    </option>
                  ))}
                </Select>
              </FormField>
              <FormField id="t-pub" label="Publication">
                <Select id="t-pub" value={publicationId} onChange={(e) => setPublicationId(e.target.value)}>
                  <option value="">The live one</option>
                  {searchable.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.number} ({STATUS_LABELS[p.status]})
                    </option>
                  ))}
                </Select>
              </FormField>
              <FormField id="t-k" label="Search results">
                <Select id="t-k" value={k} onChange={(e) => setK(Number(e.target.value))}>
                  {[4, 8, 12, 20].map((n) => (
                    <option key={n} value={n}>
                      {n}
                    </option>
                  ))}
                </Select>
              </FormField>
            </div>
            <label className="flex items-center gap-2 text-sm">
              <input type="checkbox" checked={semantic} onChange={(e) => setSemantic(e.target.checked)} />
              Use semantic search when available (embeds the request; metered to your workspace)
            </label>
            <div>
              <Button type="submit" disabled={query.trim().length < 3 || test.isPending}>
                {test.isPending ? "Retrieving…" : "Retrieve"}
              </Button>
            </div>
          </form>
        </CardContent>
      </Card>
      {test.isError ? <Alert tone="error">{errorMessage(test.error)}</Alert> : null}
      {test.data ? <Results result={test.data} /> : null}
    </div>
  );
}

function Results({ result }: { result: RetrievalTestOut }) {
  const required = result.hits.filter((h) => h.required_by_mode);
  const searched = result.hits.filter((h) => !h.required_by_mode);
  return (
    <div className="grid gap-4">
      <p className="text-sm text-muted-foreground">
        {result.publication_number
          ? `Publication ${result.publication_number} (${STATUS_LABELS[result.publication_status ?? ""] ?? result.publication_status}) · ${
              result.semantic_used ? "semantic and keyword search" : "keyword search"
            }`
          : null}
      </p>
      {result.notice ? <Alert tone="info">{result.notice}</Alert> : null}
      {!result.hits.length && result.publication_number ? (
        <Alert tone="warning">No knowledge matched this request.</Alert>
      ) : null}
      {required.length ? <HitList title="Required by the mode" hits={required} /> : null}
      {searched.length ? <HitList title="Matched by search" hits={searched} /> : null}
      {result.mode_detail ? (
        <Card>
          <CardHeader>
            <CardTitle>{result.mode_detail.name} brief</CardTitle>
            <CardDescription>{result.mode_detail.purpose}</CardDescription>
          </CardHeader>
          <CardContent className="grid gap-3 text-sm md:grid-cols-2">
            <div>
              <p className="font-medium">Objectives</p>
              <ul className="list-disc pl-5">
                {result.mode_detail.objectives.map((o) => (
                  <li key={o}>{o}</li>
                ))}
              </ul>
            </div>
            <div>
              <p className="font-medium">Rubric</p>
              <ul className="list-disc pl-5">
                {result.mode_detail.rubric.criteria.map((c) => (
                  <li key={c.key}>
                    {c.name}
                    {c.blocking ? <span className="text-muted-foreground"> (blocking)</span> : null}
                  </li>
                ))}
              </ul>
            </div>
          </CardContent>
        </Card>
      ) : null}
    </div>
  );
}

function HitList({ title, hits }: { title: string; hits: RetrievalTestOut["hits"] }) {
  return (
    <Card>
      <CardHeader>
        <CardTitle>{title}</CardTitle>
      </CardHeader>
      <CardContent>
        <ol className="grid gap-3">
          {hits.map((h) => (
            <li key={h.item_id} className="grid gap-1 text-sm">
              <div className="flex flex-wrap items-center gap-2">
                <Link href={`/skills/items/${h.item_id}`} className="font-medium hover:underline">
                  {h.title}
                </Link>
                <Badge>{KIND_LABELS[h.kind as keyof typeof KIND_LABELS] ?? h.kind}</Badge>
                <span className="text-xs text-muted-foreground">
                  {h.domain_name} › {h.skill_name} · v{h.version}
                </span>
              </div>
              <p>{h.principle}</p>
              <p className="text-xs text-muted-foreground">
                {h.reasons.join(" · ")}
                {h.score ? ` · score ${h.score.toFixed(4)}` : ""}
              </p>
            </li>
          ))}
        </ol>
      </CardContent>
    </Card>
  );
}
