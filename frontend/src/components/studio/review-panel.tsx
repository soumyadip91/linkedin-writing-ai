"use client";

import { useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useEffect, useState } from "react";

import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { errorMessage } from "@/lib/api/errors";
import {
  FINDING_SOURCE_LABELS,
  REVISION_STATUS,
  RUN_STATUS,
  VERDICT,
  VOICE_STATUS,
  contentKeys,
  criterionFindings,
  formatUsd,
  highlightSpans,
  isRunActive,
  problemFindings,
  useEvaluation,
  useFeedback,
  useReview,
  useRun,
  type Finding,
} from "@/lib/content";

type VoiceSummary = { status?: string; deviations?: { feature: string; observed: number; profile_range: number[] }[] };

/**
 * The latest review of one version: overall status, the editor's criteria, every problem the automatic checks
 * found (highlighted in the text), the voice comparison, and the user's own rating. "Check again" re-reviews;
 * "Improve with AI" fixes what failed and saves the result as a new version.
 */
export function ReviewPanel({
  draftId,
  versionId,
  versionText,
  isCurrent,
}: {
  draftId: string;
  versionId: string;
  versionText: string;
  isCurrent: boolean;
}) {
  const evaluation = useEvaluation(draftId, versionId);
  const review = useReview(draftId);
  const [runId, setRunId] = useState<string | null>(null);
  const [cycles, setCycles] = useState(1);

  function start(refine: boolean) {
    review.mutate(
      { version_id: versionId, refine, max_refinement_cycles: cycles },
      { onSuccess: (out) => setRunId(out.run.id) },
    );
  }

  const data = evaluation.data;
  const e = data?.evaluation ?? null;
  const status = e ? REVISION_STATUS[e.revision_status] : null;
  const voice = (e?.result.voice ?? null) as VoiceSummary | null;
  const voiceStatus = voice?.status ? VOICE_STATUS[voice.status] : null;
  const problems = e ? problemFindings(e.findings) : [];
  const criteria = e ? criterionFindings(e.findings) : [];
  const strengths = (e?.result.strengths ?? []) as string[];
  const weaknesses = (e?.result.weaknesses ?? []) as string[];

  return (
    <Card>
      <CardHeader className="flex flex-row flex-wrap items-start justify-between gap-3">
        <div className="grid gap-1">
          <CardTitle className="text-base">Review</CardTitle>
          <CardDescription>
            An editor model scores the draft against the writing mode&apos;s rubric. Automatic checks look for
            unsupported claims, stock phrases, repetition and drift from your voice. Suggestions never change your
            text unless you ask for an improvement.
          </CardDescription>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button size="sm" variant="outline" disabled={review.isPending || Boolean(runId)} onClick={() => start(false)}>
            Check again
          </Button>
          {isCurrent ? (
            <>
              <label className="flex items-center gap-1 text-xs text-muted-foreground">
                Rounds
                <Input
                  type="number"
                  min={1}
                  max={3}
                  value={cycles}
                  onChange={(ev) => setCycles(Math.min(3, Math.max(1, Number(ev.target.value) || 1)))}
                  className="h-8 w-14"
                  aria-label="Improvement rounds"
                />
              </label>
              <Button size="sm" disabled={review.isPending || Boolean(runId)} onClick={() => start(true)}>
                Improve with AI
              </Button>
            </>
          ) : null}
        </div>
      </CardHeader>
      <CardContent className="grid gap-5">
        {review.isError ? <Alert tone="error">{errorMessage(review.error)}</Alert> : null}
        {review.data && runId ? (
          <RunWatcher
            runId={runId}
            draftId={draftId}
            estimate={review.data.estimated_cost_usd}
            onDone={() => setRunId(null)}
          />
        ) : null}
        {evaluation.isPending ? <p className="text-sm text-muted-foreground">Loading review…</p> : null}
        {evaluation.isError ? <Alert tone="error">{errorMessage(evaluation.error)}</Alert> : null}
        {data && !e ? (
          <p className="text-sm text-muted-foreground">
            This version has not been reviewed yet. Choose &ldquo;Check again&rdquo; to review it.
          </p>
        ) : null}

        {e && status ? (
          <>
            <div className="flex flex-wrap items-center gap-2 text-sm">
              <Badge tone={status.tone}>{status.label}</Badge>
              <span className="text-muted-foreground">{status.hint}</span>
              {voiceStatus ? <Badge tone={voiceStatus.tone}>{voiceStatus.label}</Badge> : null}
              <span className="text-xs text-muted-foreground">
                Reviewed {new Date(e.created_at).toLocaleString()}
                {e.critic_model ? ` by ${e.critic_model}` : ""}
              </span>
            </div>
            {!e.critic_available ? (
              <Alert tone="warning">
                The editor model could not review this version, so only the automatic checks ran. Check again later
                for the full review.
              </Alert>
            ) : null}
            {typeof e.result.overall_assessment === "string" && e.result.overall_assessment ? (
              <p className="text-sm">{e.result.overall_assessment}</p>
            ) : null}
            {strengths.length || weaknesses.length ? (
              <div className="grid gap-3 sm:grid-cols-2">
                <List title="Strengths" items={strengths} />
                <List title="Weaknesses" items={weaknesses} />
              </div>
            ) : null}

            {criteria.length ? (
              <section className="grid gap-2">
                <h3 className="text-sm font-semibold">Rubric</h3>
                <ul className="divide-y divide-border rounded-md border border-border">
                  {criteria.map((c) => {
                    const v = VERDICT[c.verdict] ?? { label: c.verdict, tone: "neutral" as const };
                    return (
                      <li key={c.id} className="grid gap-1 p-3 text-sm">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="font-medium">{String(c.data.name ?? c.criterion_key)}</span>
                          <Badge tone={v.tone}>{v.label}</Badge>
                          {c.data.blocking_criterion ? <Badge tone="neutral">Must pass</Badge> : null}
                          {c.resolved_in_version_id ? <Badge tone="success">Fixed in a later version</Badge> : null}
                        </div>
                        <p className="text-muted-foreground">{c.explanation}</p>
                        {c.direction ? <p>Direction: {c.direction}</p> : null}
                      </li>
                    );
                  })}
                </ul>
              </section>
            ) : null}

            <section className="grid gap-2">
              <h3 className="text-sm font-semibold">Problems found ({problems.length})</h3>
              {problems.length ? (
                <>
                  <HighlightedText text={versionText} findings={problems} />
                  <ul className="grid gap-2">
                    {problems.map((f, n) => (
                      <FindingRow key={f.id} draftId={draftId} versionId={versionId} finding={f} number={n + 1} />
                    ))}
                  </ul>
                </>
              ) : (
                <p className="text-sm text-muted-foreground">Nothing to fix.</p>
              )}
            </section>

            {voice?.deviations?.length ? (
              <p className="text-xs text-muted-foreground">
                Voice compared on your consistent style measures. Differences:{" "}
                {voice.deviations
                  .map((d) => `${d.feature.replaceAll("_", " ")} ${d.observed} (usually ${d.profile_range.join("–")})`)
                  .join("; ")}
                .
              </p>
            ) : null}
          </>
        ) : null}

        <RatingRow draftId={draftId} versionId={versionId} rating={data?.rating ?? null} thumbs={data?.thumbs ?? null} />
      </CardContent>
    </Card>
  );
}

function RunWatcher({
  runId,
  draftId,
  estimate,
  onDone,
}: {
  runId: string;
  draftId: string;
  estimate: string;
  onDone: () => void;
}) {
  const run = useRun(runId);
  const qc = useQueryClient();
  const finished = run.data ? !isRunActive(run.data.status) : false;
  useEffect(() => {
    if (finished) {
      void qc.invalidateQueries({ queryKey: contentKeys.draft(draftId) });
      void qc.invalidateQueries({ queryKey: contentKeys.all });
    }
  }, [finished, qc, draftId]);
  if (!run.data) return null;
  const s = RUN_STATUS[run.data.status] ?? { label: run.data.status, tone: "neutral" as const };
  return (
    <Alert tone={run.data.status === "failed" ? "error" : finished ? "success" : "info"}>
      <div className="flex flex-wrap items-center gap-2">
        <span>
          {finished
            ? run.data.status === "completed"
              ? run.data.kind === "refine"
                ? "Improvement finished. The draft shows the best version."
                : "Review finished."
              : `${s.label}. ${run.data.error_message ?? ""}`
            : `${run.data.stage_message ?? "Working"}… (estimated ${formatUsd(estimate)})`}
        </span>
        <Link href={`/studio/runs/${runId}`} className="underline">
          Details
        </Link>
        {finished ? (
          <Button size="sm" variant="ghost" onClick={onDone}>
            Dismiss
          </Button>
        ) : null}
      </div>
      {finished && run.data.warnings.length ? (
        <ul className="mt-2 list-disc pl-4">
          {run.data.warnings.map((w) => (
            <li key={w}>{w}</li>
          ))}
        </ul>
      ) : null}
    </Alert>
  );
}

function HighlightedText({ text, findings }: { text: string; findings: Finding[] }) {
  return (
    <p className="whitespace-pre-wrap rounded-md border border-border bg-muted/40 p-3 text-sm leading-relaxed">
      {highlightSpans(text, findings).map((part, i) =>
        part.kind === "text" ? (
          <span key={i}>{part.text}</span>
        ) : (
          <mark
            key={i}
            title={part.findings.map((n) => findings[n]?.explanation ?? "").join("\n")}
            className={
              part.findings.some((n) => findings[n]?.blocking)
                ? "rounded bg-destructive/15 px-0.5"
                : "rounded bg-amber-100 px-0.5"
            }
          >
            {part.text}
            <sup className="ml-0.5 text-[10px] text-muted-foreground">{part.findings.map((n) => n + 1).join(",")}</sup>
          </mark>
        ),
      )}
    </p>
  );
}

function FindingRow({
  draftId,
  versionId,
  finding,
  number,
}: {
  draftId: string;
  versionId: string;
  finding: Finding;
  number: number;
}) {
  const feedback = useFeedback(draftId);
  const respond = (accepted: boolean) =>
    feedback.mutate({
      kind: accepted ? "suggestion_accepted" : "suggestion_rejected",
      version_id: versionId,
      finding_id: finding.id,
      rating: null,
      thumbs: null,
      comment: null,
    });
  const name = finding.source === "rubric" ? String(finding.data.name ?? finding.criterion_key) : null;
  return (
    <li className="grid gap-1 rounded-md border border-border p-3 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-xs text-muted-foreground">{number}.</span>
        <Badge tone="neutral">{FINDING_SOURCE_LABELS[finding.source] ?? finding.source}</Badge>
        {name ? <span className="font-medium">{name}</span> : null}
        {finding.blocking ? <Badge tone="error">Blocking</Badge> : null}
        {finding.resolved_in_version_id ? <Badge tone="success">Fixed in a later version</Badge> : null}
        {finding.user_response ? (
          <Badge tone={finding.user_response === "accepted" ? "success" : "neutral"}>
            {finding.user_response === "accepted" ? "You agreed" : "You dismissed this"}
          </Badge>
        ) : null}
      </div>
      {finding.excerpt ? (
        <blockquote className="border-l-2 border-border pl-3 text-muted-foreground">{finding.excerpt}</blockquote>
      ) : null}
      <p>{finding.explanation}</p>
      {finding.direction ? <p className="text-muted-foreground">Suggestion: {finding.direction}</p> : null}
      <div className="flex gap-2">
        <Button size="sm" variant="ghost" disabled={feedback.isPending} onClick={() => respond(true)}>
          Agree
        </Button>
        <Button size="sm" variant="ghost" disabled={feedback.isPending} onClick={() => respond(false)}>
          Dismiss
        </Button>
      </div>
      {feedback.isError ? <Alert tone="error">{errorMessage(feedback.error)}</Alert> : null}
    </li>
  );
}

function RatingRow({
  draftId,
  versionId,
  rating,
  thumbs,
}: {
  draftId: string;
  versionId: string;
  rating: number | null;
  thumbs: "up" | "down" | null;
}) {
  const feedback = useFeedback(draftId);
  const [comment, setComment] = useState("");
  const send = (
    body: { kind: "rating" | "thumbs" | "comment"; rating?: number; thumbs?: "up" | "down"; comment?: string },
    onSuccess?: () => void,
  ) =>
    feedback.mutate(
      { version_id: versionId, rating: null, thumbs: null, comment: null, finding_id: null, ...body },
      { onSuccess },
    );
  return (
    <section className="grid gap-2 border-t border-border pt-4">
      <h3 className="text-sm font-semibold">Your rating</h3>
      <div className="flex flex-wrap items-center gap-1" role="group" aria-label="Rate this version">
        {[1, 2, 3, 4, 5].map((n) => (
          <Button
            key={n}
            size="sm"
            variant={rating === n ? "default" : "outline"}
            aria-pressed={rating === n}
            disabled={feedback.isPending}
            onClick={() => send({ kind: "rating", rating: n })}
          >
            {n}
          </Button>
        ))}
        <span className="mx-2 text-muted-foreground">·</span>
        <Button
          size="sm"
          variant={thumbs === "up" ? "default" : "outline"}
          aria-pressed={thumbs === "up"}
          onClick={() => send({ kind: "thumbs", thumbs: "up" })}
        >
          Useful
        </Button>
        <Button
          size="sm"
          variant={thumbs === "down" ? "default" : "outline"}
          aria-pressed={thumbs === "down"}
          onClick={() => send({ kind: "thumbs", thumbs: "down" })}
        >
          Not useful
        </Button>
      </div>
      <div className="flex flex-wrap gap-2">
        <Input
          aria-label="Comment on this version"
          placeholder="A note on this version (optional)"
          value={comment}
          maxLength={2000}
          onChange={(ev) => setComment(ev.target.value)}
          className="max-w-md"
        />
        <Button
          size="sm"
          variant="outline"
          disabled={!comment.trim() || feedback.isPending}
          onClick={() => send({ kind: "comment", comment: comment.trim() }, () => setComment(""))}
        >
          Add note
        </Button>
      </div>
      {feedback.isSuccess && feedback.data.kind === "comment" ? (
        <p className="text-xs text-muted-foreground">Note saved.</p>
      ) : null}
      {feedback.isError ? <Alert tone="error">{errorMessage(feedback.error)}</Alert> : null}
      <p className="text-xs text-muted-foreground">
        Ratings and notes are kept with this version. They never change your Writing DNA on their own.
      </p>
    </section>
  );
}

function List({ title, items }: { title: string; items: string[] }) {
  if (!items.length) return null;
  return (
    <div className="grid gap-1 text-sm">
      <h4 className="font-medium">{title}</h4>
      <ul className="list-disc pl-5 text-muted-foreground">
        {items.map((s) => (
          <li key={s}>{s}</li>
        ))}
      </ul>
    </div>
  );
}
