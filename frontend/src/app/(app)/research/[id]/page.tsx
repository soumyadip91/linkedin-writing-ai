"use client";

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useEffect, useMemo, useState } from "react";

import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Select } from "@/components/ui/select";
import { ApiError, errorMessage } from "@/lib/api/errors";
import { cn } from "@/lib/utils";
import {
  BRIEF_SECTIONS,
  CLAIM_STATUS,
  CLAIM_TYPE_LABELS,
  FETCH_LABELS,
  SESSION_STATUS_LABELS,
  TIER_LABELS,
  briefGaps,
  briefItems,
  briefSummary,
  countByStatus,
  formatValue,
  hostOf,
  isActive,
  sessionTone,
  useResearch,
  useResearchActions,
  useResearchClaims,
  useResearchSources,
  type ClaimStatus,
  type ResearchClaim,
  type ResearchDetail,
  type ResearchSource,
} from "@/lib/research";

type Tab = "brief" | "claims" | "sources";

export default function ResearchSessionPage() {
  const { id } = useParams<{ id: string }>();
  const research = useResearch(id);

  if (research.isPending)
    return <p className="text-sm text-muted-foreground">Loading…</p>;
  if (research.isError) {
    const notFound =
      research.error instanceof ApiError && research.error.status === 404;
    return (
      <div className="grid gap-4">
        <Alert tone="error">
          {notFound
            ? "This research does not exist or is not in your workspace."
            : errorMessage(research.error)}
        </Alert>
        <Link href="/research" className="text-sm text-primary hover:underline">
          Back to Research Studio
        </Link>
      </div>
    );
  }
  return <SessionView session={research.data} />;
}

function SessionView({ session }: { session: ResearchDetail }) {
  const done = !isActive(session.status);
  // Refetch sources and claims whenever the run moves on, so the lists stay in step with the status.
  const version = `${session.status}-${session.completed_at ?? ""}`;
  const sources = useResearchSources(session.id, true, version);
  const claims = useResearchClaims(session.id, done, version);
  const [tab, setTab] = useState<Tab>("brief");
  const [focus, setFocus] = useState<number | null>(null);

  function showClaim(ordinal: number) {
    setTab("claims");
    setFocus(ordinal);
  }

  return (
    <div className="grid gap-6">
      <Header session={session} />
      {isActive(session.status) ? <Progress session={session} /> : null}
      {session.status === "failed" ? (
        <Alert tone="error">
          {session.error_message ?? "This research run failed."}
        </Alert>
      ) : null}
      {session.status === "cancelled" ? (
        <Alert tone="info">This research run was cancelled.</Alert>
      ) : null}
      {done && claims.data ? (
        <Overview claims={claims.data} session={session} />
      ) : null}

      <div
        role="tablist"
        aria-label="Research results"
        className="flex gap-1 border-b border-border"
      >
        {(
          [
            ["brief", "Brief"],
            [
              "claims",
              `Claims${claims.data ? ` (${claims.data.length})` : ""}`,
            ],
            [
              "sources",
              `Sources${sources.data ? ` (${sources.data.length})` : ""}`,
            ],
          ] as [Tab, string][]
        ).map(([value, label]) => (
          <button
            key={value}
            role="tab"
            type="button"
            aria-selected={tab === value}
            onClick={() => setTab(value)}
            className={cn(
              "-mb-px border-b-2 px-3 py-2 text-sm",
              tab === value
                ? "border-primary font-medium"
                : "border-transparent text-muted-foreground hover:text-foreground",
            )}
          >
            {label}
          </button>
        ))}
      </div>

      {tab === "brief" ? (
        <BriefView
          session={session}
          claims={claims.data ?? []}
          onClaim={showClaim}
        />
      ) : null}
      {tab === "claims" ? (
        claims.isError ? (
          <Alert tone="error">{errorMessage(claims.error)}</Alert>
        ) : (
          <ClaimsView
            claims={claims.data ?? []}
            focus={focus}
            loading={!done || claims.isPending}
          />
        )
      ) : null}
      {tab === "sources" ? (
        sources.isError ? (
          <Alert tone="error">{errorMessage(sources.error)}</Alert>
        ) : (
          <SourcesView session={session} sources={sources.data ?? []} />
        )
      ) : null}
    </div>
  );
}

function Header({ session }: { session: ResearchDetail }) {
  const router = useRouter();
  const actions = useResearchActions(session.id);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const active = isActive(session.status);
  const error =
    actions.cancel.error ?? actions.rerun.error ?? actions.remove.error;

  return (
    <div className="grid gap-3">
      <Link href="/research" className="text-sm text-primary hover:underline">
        ← Research Studio
      </Link>
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="grid gap-1">
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="text-2xl font-semibold">{session.topic}</h1>
            <Badge tone={sessionTone(session.status)}>
              {SESSION_STATUS_LABELS[session.status] ?? session.status}
            </Badge>
          </div>
          <p className="text-sm text-muted-foreground">
            {session.depth} research · started{" "}
            {new Date(session.created_at).toLocaleString()}
            {session.recency_days ? ` · last ${session.recency_days} days` : ""}
            {session.search_calls
              ? ` · ${session.search_calls} searches ($${Number(session.search_cost_usd).toFixed(3)})`
              : ""}
          </p>
          {session.focus_questions.length ? (
            <ul className="list-disc pl-5 text-sm text-muted-foreground">
              {session.focus_questions.map((q) => (
                <li key={q}>{q}</li>
              ))}
            </ul>
          ) : null}
        </div>
        <div className="flex flex-wrap gap-2">
          {active ? (
            <Button
              variant="outline"
              size="sm"
              disabled={actions.cancel.isPending}
              onClick={() => actions.cancel.mutate()}
            >
              Cancel
            </Button>
          ) : (
            <>
              <Button
                variant="outline"
                size="sm"
                disabled={actions.rerun.isPending}
                onClick={() =>
                  actions.rerun.mutate(undefined, {
                    onSuccess: (next) => router.push(`/research/${next.id}`),
                  })
                }
              >
                Run again
              </Button>
              {confirmDelete ? (
                <Button
                  variant="destructive"
                  size="sm"
                  disabled={actions.remove.isPending}
                  onClick={() =>
                    actions.remove.mutate(undefined, {
                      onSuccess: () => router.push("/research"),
                    })
                  }
                >
                  Confirm delete
                </Button>
              ) : (
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => setConfirmDelete(true)}
                >
                  Delete
                </Button>
              )}
            </>
          )}
        </div>
      </div>
      {error ? <Alert tone="error">{errorMessage(error)}</Alert> : null}
    </div>
  );
}

function Progress({ session }: { session: ResearchDetail }) {
  const pct = session.progress_pct ?? 0;
  return (
    <Card>
      <CardContent className="grid gap-2 pt-6">
        <div className="flex justify-between text-sm">
          <span>{session.stage_message ?? "Working"}</span>
          <span className="text-muted-foreground">{pct}%</span>
        </div>
        <div
          className="h-2 overflow-hidden rounded-full bg-muted"
          role="progressbar"
          aria-valuenow={pct}
          aria-valuemin={0}
          aria-valuemax={100}
          aria-label="Research progress"
        >
          <div
            className="h-full bg-primary transition-all"
            style={{ width: `${pct}%` }}
          />
        </div>
      </CardContent>
    </Card>
  );
}

function Overview({
  claims,
  session,
}: {
  claims: ResearchClaim[];
  session: ResearchDetail;
}) {
  const counts = countByStatus(claims);
  const stats = session.stats ?? {};
  return (
    <div className="grid gap-3 sm:grid-cols-5">
      {(Object.keys(CLAIM_STATUS) as ClaimStatus[]).map((s) => (
        <Card key={s}>
          <CardContent className="grid gap-1 pt-4">
            <span className="text-2xl font-semibold">{counts[s]}</span>
            <span
              className="text-xs text-muted-foreground"
              title={CLAIM_STATUS[s].help}
            >
              {CLAIM_STATUS[s].label}
            </span>
          </CardContent>
        </Card>
      ))}
      <p className="text-xs text-muted-foreground sm:col-span-5">
        {String(stats.sources_fetched ?? 0)} sources read,{" "}
        {String(stats.sources_failed ?? 0)} could not be read ·{" "}
        {String(stats.quotes_verified ?? 0)} of{" "}
        {String(stats.quotes_checked ?? 0)} quotes found in their sources
      </p>
    </div>
  );
}

function ClaimRefs({
  ids,
  onClaim,
}: {
  ids: number[];
  onClaim: (n: number) => void;
}) {
  return (
    <span className="ml-1 inline-flex flex-wrap gap-1">
      {ids.map((n) => (
        <button
          key={n}
          type="button"
          onClick={() => onClaim(n)}
          className="rounded bg-muted px-1 text-xs text-primary hover:underline"
          title={`Show claim ${n}`}
        >
          C{n}
          <span className="sr-only"> (show claim {n})</span>
        </button>
      ))}
    </span>
  );
}

function BriefView({
  session,
  claims,
  onClaim,
}: {
  session: ResearchDetail;
  claims: ResearchClaim[];
  onClaim: (n: number) => void;
}) {
  const [copied, setCopied] = useState(false);
  const brief = session.brief;
  if (!brief) {
    return (
      <p className="text-sm text-muted-foreground">
        {isActive(session.status)
          ? "The brief appears here when the research is complete."
          : "No brief was produced for this run."}
      </p>
    );
  }
  const content = brief.content as Record<string, unknown>;
  const summary = briefSummary(content);
  const gaps = briefGaps(content);
  const statistics = claims.filter(
    (c) =>
      c.claim_type === "statistic" &&
      c.status !== "unverified" &&
      c.value !== null,
  );
  const unverified = claims.filter((c) => c.status === "unverified");

  async function copy() {
    await navigator.clipboard.writeText(brief!.markdown);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  }

  function download() {
    const blob = new Blob([brief!.markdown], { type: "text/markdown" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `research-brief-${session.id.slice(0, 8)}.md`;
    a.click();
    URL.revokeObjectURL(url);
  }

  return (
    <div className="grid gap-4">
      <Alert
        tone={brief.generated_by === "ai" ? "info" : "warning"}
        className="flex flex-wrap items-center justify-between gap-2"
      >
        <span>
          {brief.generated_by === "ai"
            ? "AI-written synthesis of the verified claims. Every point cites the claims it relies on; check them before publishing."
            : "This brief was assembled from verified claims without AI synthesis, so it lists the evidence but does not interpret it."}
        </span>
        <span className="flex gap-2">
          <Button size="sm" variant="outline" onClick={copy}>
            {copied ? "Copied" : "Copy Markdown"}
          </Button>
          <Button size="sm" variant="outline" onClick={download}>
            Download .md
          </Button>
        </span>
      </Alert>

      {summary ? (
        <Card>
          <CardHeader>
            <CardTitle>Summary</CardTitle>
          </CardHeader>
          <CardContent className="text-sm leading-relaxed">
            {summary.text}
            <ClaimRefs ids={summary.claim_ids} onClaim={onClaim} />
          </CardContent>
        </Card>
      ) : null}

      {BRIEF_SECTIONS.map(([key, title]) => {
        const items = briefItems(content, key);
        if (!items.length) return null;
        return (
          <Card key={key}>
            <CardHeader>
              <CardTitle>{title}</CardTitle>
            </CardHeader>
            <CardContent>
              <ul className="grid gap-2 text-sm">
                {items.map((item, i) => (
                  <li key={i} className="leading-relaxed">
                    {item.text}
                    <ClaimRefs ids={item.claim_ids} onClaim={onClaim} />
                  </li>
                ))}
              </ul>
            </CardContent>
          </Card>
        );
      })}

      {statistics.length ? (
        <Card>
          <CardHeader>
            <CardTitle>Statistics</CardTitle>
            <CardDescription>
              Values come from the stored claims, not from the AI text.
            </CardDescription>
          </CardHeader>
          <CardContent className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="text-xs text-muted-foreground">
                <tr>
                  <th className="py-1 pr-3">Claim</th>
                  <th className="py-1 pr-3">Value</th>
                  <th className="py-1 pr-3">As of</th>
                  <th className="py-1">Status</th>
                </tr>
              </thead>
              <tbody>
                {statistics.map((c) => (
                  <tr key={c.id} className="border-t border-border align-top">
                    <td className="py-2 pr-3">
                      {c.statement}
                      <ClaimRefs ids={[c.ordinal]} onClaim={onClaim} />
                    </td>
                    <td className="py-2 pr-3 font-medium">{formatValue(c)}</td>
                    <td className="py-2 pr-3">{c.as_of ?? "–"}</td>
                    <td className="py-2">
                      <StatusBadge status={c.status} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </CardContent>
        </Card>
      ) : null}

      {gaps.length ? (
        <Card>
          <CardHeader>
            <CardTitle>Open questions</CardTitle>
          </CardHeader>
          <CardContent>
            <ul className="list-disc pl-5 text-sm">
              {gaps.map((g) => (
                <li key={g}>{g}</li>
              ))}
            </ul>
          </CardContent>
        </Card>
      ) : null}

      {unverified.length ? (
        <Alert tone="warning">
          {unverified.length} claim{unverified.length === 1 ? "" : "s"} could
          not be verified and {unverified.length === 1 ? "is" : "are"} left out
          of the brief. See the Claims tab, filtered by
          &ldquo;Unverified&rdquo;.
        </Alert>
      ) : null}
    </div>
  );
}

function StatusBadge({ status }: { status: string }) {
  const meta = CLAIM_STATUS[status as ClaimStatus];
  return (
    <Badge tone={meta?.tone ?? "neutral"} title={meta?.help}>
      {meta?.label ?? status}
    </Badge>
  );
}

function ClaimsView({
  claims,
  focus,
  loading,
}: {
  claims: ResearchClaim[];
  focus: number | null;
  loading: boolean;
}) {
  const [status, setStatus] = useState("");
  const [type, setType] = useState("");
  const visible = useMemo(
    () =>
      claims.filter(
        (c) =>
          (!status || c.status === status) && (!type || c.claim_type === type),
      ),
    [claims, status, type],
  );

  useEffect(() => {
    if (focus === null) return;
    document
      .getElementById(`claim-${focus}`)
      ?.scrollIntoView({ behavior: "smooth", block: "center" });
  }, [focus, claims]);

  if (loading)
    return (
      <p className="text-sm text-muted-foreground">
        Claims appear when the research is complete.
      </p>
    );
  if (!claims.length)
    return (
      <p className="text-sm text-muted-foreground">No claims were found.</p>
    );

  return (
    <div className="grid gap-4">
      <div className="flex flex-wrap gap-3">
        <Select
          aria-label="Filter by status"
          value={status}
          onChange={(e) => setStatus(e.target.value)}
          className="w-48"
        >
          <option value="">All statuses</option>
          {(Object.keys(CLAIM_STATUS) as ClaimStatus[]).map((s) => (
            <option key={s} value={s}>
              {CLAIM_STATUS[s].label}
            </option>
          ))}
        </Select>
        <Select
          aria-label="Filter by type"
          value={type}
          onChange={(e) => setType(e.target.value)}
          className="w-48"
        >
          <option value="">All types</option>
          {Object.entries(CLAIM_TYPE_LABELS).map(([v, l]) => (
            <option key={v} value={v}>
              {l}
            </option>
          ))}
        </Select>
      </div>
      {visible.map((c) => (
        <Card
          key={c.id}
          id={`claim-${c.ordinal}`}
          className={cn(focus === c.ordinal && "ring-2 ring-primary")}
        >
          <CardHeader className="gap-2">
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-xs font-semibold text-muted-foreground">
                C{c.ordinal}
              </span>
              <StatusBadge status={c.status} />
              <Badge>{CLAIM_TYPE_LABELS[c.claim_type] ?? c.claim_type}</Badge>
              {formatValue(c) ? (
                <Badge tone="info">{formatValue(c)}</Badge>
              ) : null}
              {c.as_of ? (
                <span className="text-xs text-muted-foreground">
                  as of {c.as_of}
                </span>
              ) : null}
              {c.flags.map((f) => (
                <Badge key={f} tone="warning">
                  {f.replaceAll("_", " ")}
                </Badge>
              ))}
            </div>
            <CardTitle className="text-base font-medium leading-snug">
              {c.statement}
            </CardTitle>
            <CardDescription>{c.status_reason}</CardDescription>
          </CardHeader>
          <CardContent className="grid gap-3">
            {c.evidence.map((e, i) => (
              <figure
                key={`${e.source_id}-${i}`}
                className={cn(
                  "grid gap-1 rounded-md border-l-4 bg-muted/50 px-3 py-2 text-sm",
                  e.quote_verified
                    ? "border-emerald-500"
                    : "border-destructive",
                )}
              >
                <blockquote>
                  {e.quote_verified && e.context_before ? (
                    <span className="text-muted-foreground">
                      …{e.context_before.slice(-80)}
                    </span>
                  ) : null}
                  <mark
                    className={cn(
                      "bg-transparent",
                      e.quote_verified
                        ? "font-medium"
                        : "line-through decoration-destructive/60",
                    )}
                  >
                    &ldquo;{e.verbatim_quote}&rdquo;
                  </mark>
                  {e.quote_verified && e.context_after ? (
                    <span className="text-muted-foreground">
                      {e.context_after.slice(0, 80)}…
                    </span>
                  ) : null}
                </blockquote>
                <figcaption className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                  {e.quote_verified ? (
                    <Badge tone="success">Quote found in source</Badge>
                  ) : (
                    <Badge tone="error">Quote not found in source</Badge>
                  )}
                  <a
                    href={e.source_url}
                    target="_blank"
                    rel="noopener noreferrer nofollow"
                    className="text-primary hover:underline"
                  >
                    {e.source_number ? `[${e.source_number}] ` : ""}
                    {e.source_title ?? hostOf(e.source_url)}
                  </a>
                  <Badge
                    tone={TIER_LABELS[e.authority_tier]?.tone ?? "neutral"}
                  >
                    {TIER_LABELS[e.authority_tier]?.label}
                  </Badge>
                  {e.published_at ? <span>{e.published_at}</span> : null}
                </figcaption>
              </figure>
            ))}
          </CardContent>
        </Card>
      ))}
    </div>
  );
}

function SourcesView({
  session,
  sources,
}: {
  session: ResearchDetail;
  sources: ResearchSource[];
}) {
  const actions = useResearchActions(session.id);
  const [savingId, setSavingId] = useState<string | null>(null);
  if (!sources.length)
    return (
      <p className="text-sm text-muted-foreground">
        Sources appear once the search has run.
      </p>
    );
  return (
    <div className="grid gap-3">
      {actions.save.isError ? (
        <Alert tone="error">{errorMessage(actions.save.error)}</Alert>
      ) : null}
      {sources.map((s) => (
        <Card key={s.id}>
          <CardContent className="grid gap-2 pt-4">
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div className="grid gap-0.5">
                <a
                  href={s.final_url ?? s.url}
                  target="_blank"
                  rel="noopener noreferrer nofollow"
                  className="font-medium text-primary hover:underline"
                >
                  {s.number ? `[${s.number}] ` : ""}
                  {s.title ?? hostOf(s.url)}
                </a>
                <span className="text-xs text-muted-foreground">
                  {s.publisher ?? s.owner_domain}
                  {s.author ? ` · ${s.author}` : ""}
                  {s.published_at ? ` · ${s.published_at}` : ""}
                  {s.retrieved_at
                    ? ` · retrieved ${new Date(s.retrieved_at).toLocaleDateString()}`
                    : ""}
                </span>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <Badge
                  tone={TIER_LABELS[s.authority_tier]?.tone ?? "neutral"}
                  title={s.tier_reason}
                >
                  {TIER_LABELS[s.authority_tier]?.label}
                </Badge>
                <Badge
                  tone={
                    s.fetch_status === "fetched"
                      ? "success"
                      : s.fetch_status === "pending"
                        ? "neutral"
                        : "error"
                  }
                >
                  {FETCH_LABELS[s.fetch_status] ?? s.fetch_status}
                  {s.fetch_error
                    ? ` (${s.fetch_error.replaceAll("_", " ")})`
                    : ""}
                </Badge>
                {s.fetch_status === "fetched" ? (
                  <span className="text-xs text-muted-foreground">
                    {s.claim_count} claims
                  </span>
                ) : null}
                {s.saved_resource_id ? (
                  <Link
                    href={`/resources/${s.saved_resource_id}`}
                    className="text-xs text-primary hover:underline"
                  >
                    In your library
                  </Link>
                ) : s.fetch_status === "fetched" &&
                  !isActive(session.status) ? (
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={actions.save.isPending && savingId === s.id}
                    onClick={() => {
                      setSavingId(s.id);
                      actions.save.mutate(s.id);
                    }}
                  >
                    Save to resources
                  </Button>
                ) : null}
              </div>
            </div>
            <p className="text-xs text-muted-foreground">{s.tier_reason}</p>
            {s.search_query ? (
              <p className="text-xs text-muted-foreground">
                Found by: &ldquo;{s.search_query}&rdquo; (rank {s.search_rank})
              </p>
            ) : null}
          </CardContent>
        </Card>
      ))}
    </div>
  );
}
