"use client";

import { useState, type FormEvent } from "react";

import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { errorMessage } from "@/lib/api/errors";
import {
  STATUS_LABELS,
  formatRecall,
  regressionOf,
  statusTone,
  useDeleteGolden,
  useGolden,
  useModes,
  useOverview,
  usePublications,
  usePublish,
  useSaveGolden,
  type Golden,
  type Publication,
} from "@/lib/mastery";

export default function PublishPage() {
  const overview = useOverview();
  const publications = usePublications();
  const publish = usePublish();
  const building = publications.data?.some((p) => p.status === "building") ?? false;
  const canApprove = overview.data?.can_approve ?? false;

  return (
    <div className="grid gap-6">
      <Card>
        <CardHeader>
          <CardTitle>Publish approved knowledge</CardTitle>
          <CardDescription>
            Publishing captures every approved item, indexes it for retrieval and runs the golden queries below. The
            new publication goes live only if retrieval quality holds; otherwise it is blocked and the current one keeps
            serving.
          </CardDescription>
        </CardHeader>
        <CardContent className="grid gap-3">
          {overview.data?.unpublished_changes ? (
            <Alert tone="warning">There are approved changes that are not live yet.</Alert>
          ) : null}
          {publish.isError ? <Alert tone="error">{errorMessage(publish.error)}</Alert> : null}
          <div>
            <Button disabled={!canApprove || building || publish.isPending} onClick={() => publish.mutate()}>
              {building ? "Publishing…" : "Publish now"}
            </Button>
            {!canApprove ? <span className="ml-3 text-xs text-muted-foreground">Only approvers can publish.</span> : null}
          </div>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Publications</CardTitle>
        </CardHeader>
        <CardContent>
          {publications.isError ? <Alert tone="error">{errorMessage(publications.error)}</Alert> : null}
          {publications.data?.length ? (
            <ul className="grid gap-3">
              {publications.data.map((p) => (
                <PublicationRow key={p.id} publication={p} />
              ))}
            </ul>
          ) : (
            <p className="text-sm text-muted-foreground">Nothing has been published yet.</p>
          )}
        </CardContent>
      </Card>

      <GoldenQueries />
    </div>
  );
}

function PublicationRow({ publication: p }: { publication: Publication }) {
  const report = regressionOf(p);
  return (
    <li className="rounded-md border border-border p-3 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium">Publication {p.number}</span>
        <Badge tone={statusTone(p.status)}>{STATUS_LABELS[p.status] ?? p.status}</Badge>
        <span className="text-muted-foreground">
          {p.item_count} items · {p.embedding_model ? `semantic (${p.embedding_model}) and keyword` : "keyword only"} ·{" "}
          {new Date(p.created_at).toLocaleString()}
        </span>
      </div>
      {p.blocked_reason ? <p className="mt-1 text-destructive">{p.blocked_reason}</p> : null}
      {report.candidate ? (
        <details className="mt-2">
          <summary className="cursor-pointer">
            Regression test: mean recall {formatRecall(report.candidate.mean_recall)} over {report.candidate.evaluated}{" "}
            {report.candidate.evaluated === 1 ? "query" : "queries"}
            {report.baseline
              ? `, against ${formatRecall(report.baseline.mean_recall)} for publication ${report.baselineNumber}`
              : ""}
          </summary>
          {report.regressions.length ? (
            <Alert tone="warning" className="mt-2">
              Worse than before on: {report.regressions.map((r) => `"${r.query}"`).join(", ")}
            </Alert>
          ) : null}
          <table className="mt-2 w-full text-left text-xs">
            <thead className="text-muted-foreground">
              <tr>
                <th className="py-1 pr-2">Query</th>
                <th className="py-1 pr-2">Mode</th>
                <th className="py-1 pr-2">Recall</th>
                <th className="py-1">Missing</th>
              </tr>
            </thead>
            <tbody>
              {report.candidate.queries.map((q) => (
                <tr key={q.id} className="border-t border-border align-top">
                  <td className="py-1 pr-2">{q.query}</td>
                  <td className="py-1 pr-2">{q.mode ?? "any"}</td>
                  <td className="py-1 pr-2">{q.status === "skipped" ? "skipped" : formatRecall(q.recall)}</td>
                  <td className="py-1">{q.missing?.join(", ") || "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </details>
      ) : null}
    </li>
  );
}

function GoldenQueries() {
  const golden = useGolden();
  const modes = useModes();
  const save = useSaveGolden();
  const remove = useDeleteGolden();
  const [query, setQuery] = useState("");
  const [mode, setMode] = useState("");
  const [expected, setExpected] = useState("");

  function submit(e: FormEvent) {
    e.preventDefault();
    save.mutate(
      {
        body: {
          query,
          mode_slug: mode || null,
          expected_item_slugs: expected
            .split(/[\s,]+/)
            .map((s) => s.trim())
            .filter(Boolean),
          k: 8,
          active: true,
        },
      },
      { onSuccess: () => (setQuery(""), setExpected("")) },
    );
  }

  function toggle(q: Golden) {
    save.mutate({
      id: q.id,
      body: { query: q.query, mode_slug: q.mode_slug, expected_item_slugs: q.expected_item_slugs, k: q.k, active: !q.active },
    });
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>Golden queries</CardTitle>
        <CardDescription>
          Each is a realistic writing request and the knowledge it must retrieve. Publishing is blocked when recall on
          these falls below the floor or drops beyond the tolerance.
        </CardDescription>
      </CardHeader>
      <CardContent className="grid gap-4">
        <form onSubmit={submit} className="grid gap-3 sm:grid-cols-[2fr_1fr_2fr_auto] sm:items-end">
          <FormField id="g-query" label="Request">
            <Input id="g-query" value={query} onChange={(e) => setQuery(e.target.value)} />
          </FormField>
          <FormField id="g-mode" label="Mode">
            <Select id="g-mode" value={mode} onChange={(e) => setMode(e.target.value)}>
              <option value="">Any</option>
              {modes.data?.map((m) => (
                <option key={m.slug} value={m.slug}>
                  {m.name}
                </option>
              ))}
            </Select>
          </FormField>
          <FormField id="g-expected" label="Expected item keys">
            <Input
              id="g-expected"
              placeholder="business-writing.bluf, copywriting.cta-specific-proportionate"
              value={expected}
              onChange={(e) => setExpected(e.target.value)}
            />
          </FormField>
          <Button type="submit" disabled={query.trim().length < 5 || !expected.trim() || save.isPending}>
            Add
          </Button>
        </form>
        {save.isError ? <Alert tone="error">{errorMessage(save.error)}</Alert> : null}
        {remove.isError ? <Alert tone="error">{errorMessage(remove.error)}</Alert> : null}
        <ul className="divide-y divide-border text-sm">
          {golden.data?.map((q) => (
            <li key={q.id} className="flex flex-wrap items-start justify-between gap-2 py-2">
              <div className="grid gap-1">
                <span className={q.active ? "" : "text-muted-foreground line-through"}>{q.query}</span>
                <span className="text-xs text-muted-foreground">
                  {q.mode_slug ?? "any mode"} · expects {q.expected_item_slugs.join(", ")}
                </span>
                {q.unknown_slugs.length ? (
                  <span className="text-xs text-destructive">Unknown keys: {q.unknown_slugs.join(", ")}</span>
                ) : null}
              </div>
              <div className="flex gap-2">
                <Button variant="outline" size="sm" onClick={() => toggle(q)} disabled={save.isPending}>
                  {q.active ? "Pause" : "Resume"}
                </Button>
                <Button variant="ghost" size="sm" onClick={() => remove.mutate(q.id)} disabled={remove.isPending}>
                  Delete
                </Button>
              </div>
            </li>
          ))}
        </ul>
      </CardContent>
    </Card>
  );
}
