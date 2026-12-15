"use client";

import Link from "next/link";
import { useState } from "react";

import { KnowledgeTable } from "@/components/skills/knowledge-table";
import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { errorMessage } from "@/lib/api/errors";
import {
  KIND_LABELS,
  STATUS_LABELS,
  useDomains,
  useKnowledge,
  useOverview,
  type KnowledgeFilters,
  type Kind,
} from "@/lib/mastery";

const PAGE_SIZE = 50;

export default function KnowledgePage() {
  const [filters, setFilters] = useState<KnowledgeFilters>({ page: 1, page_size: PAGE_SIZE });
  const [search, setSearch] = useState("");
  const overview = useOverview();
  const domains = useDomains();
  const knowledge = useKnowledge(filters);
  const domain = domains.data?.find((d) => d.id === filters.domain_id);
  const update = (patch: Partial<KnowledgeFilters>) => setFilters((f) => ({ ...f, ...patch, page: 1 }));
  const total = knowledge.data?.total ?? 0;
  const page = filters.page ?? 1;

  return (
    <div className="grid gap-6">
      {overview.data ? (
        <Card>
          <CardHeader>
            <CardTitle>Overview</CardTitle>
            <CardDescription>
              {overview.data.domains} domains, {overview.data.skills} skills.{" "}
              {overview.data.active_publication
                ? `Publication ${overview.data.active_publication.number} is live with ${overview.data.active_publication.item_count} items.`
                : "Nothing is published yet, so writing does not use this knowledge."}
            </CardDescription>
          </CardHeader>
          <CardContent className="grid gap-3">
            <dl className="grid grid-cols-2 gap-3 text-sm sm:grid-cols-5">
              {["approved", "in_review", "draft", "retired"].map((s) => (
                <div key={s}>
                  <dt className="text-muted-foreground">{STATUS_LABELS[s]}</dt>
                  <dd className="text-lg font-semibold">{overview.data.items_by_status[s] ?? 0}</dd>
                </div>
              ))}
              <div>
                <dt className="text-muted-foreground">Waiting for review</dt>
                <dd className="text-lg font-semibold">{overview.data.review_queue}</dd>
              </div>
            </dl>
            {overview.data.unpublished_changes ? (
              <Alert tone="warning">
                Approved changes are not live yet. <Link href="/skills/publish" className="underline">Publish</Link> to
                make them available to writing.
              </Alert>
            ) : null}
          </CardContent>
        </Card>
      ) : null}

      <div className="flex flex-wrap items-end gap-3">
        <form
          className="flex gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            update({ q: search.trim() || undefined });
          }}
        >
          <Input
            aria-label="Search knowledge"
            placeholder="Search title or principle"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            className="w-64"
          />
          <Button type="submit" variant="outline">
            Search
          </Button>
        </form>
        <Select
          aria-label="Domain"
          className="w-48"
          value={filters.domain_id ?? ""}
          onChange={(e) => update({ domain_id: e.target.value || undefined, skill_id: undefined })}
        >
          <option value="">All domains</option>
          {domains.data?.map((d) => (
            <option key={d.id} value={d.id}>
              {d.name}
            </option>
          ))}
        </Select>
        <Select
          aria-label="Skill"
          className="w-48"
          value={filters.skill_id ?? ""}
          disabled={!domain}
          onChange={(e) => update({ skill_id: e.target.value || undefined })}
        >
          <option value="">All skills</option>
          {domain?.skills.map((s) => (
            <option key={s.id} value={s.id}>
              {s.name}
            </option>
          ))}
        </Select>
        <Select
          aria-label="Kind"
          className="w-40"
          value={filters.kind ?? ""}
          onChange={(e) => update({ kind: (e.target.value || undefined) as Kind | undefined })}
        >
          <option value="">All kinds</option>
          {Object.entries(KIND_LABELS).map(([k, label]) => (
            <option key={k} value={k}>
              {label}
            </option>
          ))}
        </Select>
        <Select
          aria-label="Status"
          className="w-36"
          value={filters.status ?? ""}
          onChange={(e) => update({ status: (e.target.value || undefined) as KnowledgeFilters["status"] })}
        >
          <option value="">Any status</option>
          {["draft", "in_review", "approved", "retired"].map((s) => (
            <option key={s} value={s}>
              {STATUS_LABELS[s]}
            </option>
          ))}
        </Select>
        <Button asChild className="ml-auto">
          <Link href="/skills/items/new">New knowledge item</Link>
        </Button>
      </div>

      {knowledge.isError ? <Alert tone="error">{errorMessage(knowledge.error)}</Alert> : null}
      {knowledge.isPending ? <p className="text-sm text-muted-foreground">Loading…</p> : null}
      {knowledge.data ? (
        <>
          <p className="text-sm text-muted-foreground">
            {total.toLocaleString()} {total === 1 ? "item" : "items"}
          </p>
          <KnowledgeTable items={knowledge.data.items} />
          {total > PAGE_SIZE ? (
            <div className="flex items-center gap-3">
              <Button variant="outline" size="sm" disabled={page <= 1} onClick={() => setFilters((f) => ({ ...f, page: page - 1 }))}>
                Previous
              </Button>
              <span className="text-sm text-muted-foreground">
                Page {page} of {Math.ceil(total / PAGE_SIZE)}
              </span>
              <Button
                variant="outline"
                size="sm"
                disabled={page * PAGE_SIZE >= total}
                onClick={() => setFilters((f) => ({ ...f, page: page + 1 }))}
              >
                Next
              </Button>
            </div>
          ) : null}
        </>
      ) : null}
    </div>
  );
}
