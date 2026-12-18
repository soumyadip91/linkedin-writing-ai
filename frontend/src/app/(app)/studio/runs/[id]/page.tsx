"use client";

import Link from "next/link";
import { useParams } from "next/navigation";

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
import { BudgetTable } from "@/components/studio/budget-table";
import { errorMessage } from "@/lib/api/errors";
import {
  CONTENT_TYPE_LABELS,
  MODE_SOURCE_LABELS,
  RUN_STATUS,
  STEP_LABELS,
  formatUsd,
  isRunActive,
  runAngles,
  useCancelRun,
  useDraftStream,
  useRun,
  useSelectAngle,
  type BudgetReport,
  type ContentType,
  type RunDetail,
} from "@/lib/content";

const STEP_TONE: Record<string, "neutral" | "info" | "success" | "warning" | "error"> = {
  running: "info",
  completed: "success",
  skipped: "neutral",
  failed: "error",
};

export default function RunPage() {
  const { id } = useParams<{ id: string }>();
  const run = useRun(id);

  if (run.isPending) return <p className="text-sm text-muted-foreground">Loading…</p>;
  if (run.isError) return <Alert tone="error">{errorMessage(run.error)}</Alert>;
  return <RunView run={run.data} />;
}

function RunView({ run }: { run: RunDetail }) {
  const status = RUN_STATUS[run.status] ?? { label: run.status, tone: "neutral" as const };
  const active = isRunActive(run.status);
  const cancel = useCancelRun(run.id);
  const selection = run.mode_selection as { name?: string; source?: string; rationale?: string } | null;

  return (
    <div className="grid gap-6">
      <div className="grid gap-2">
        <Link href="/studio" className="text-sm text-primary hover:underline">
          ← Writing Studio
        </Link>
        <div className="flex flex-wrap items-center gap-3">
          <h1 className="text-2xl font-semibold">{run.topic}</h1>
          <Badge tone={status.tone}>{status.label}</Badge>
        </div>
        <p className="text-sm text-muted-foreground">
          {CONTENT_TYPE_LABELS[run.content_type as ContentType] ?? run.content_type}
          {selection?.name
            ? ` · ${selection.name} (${MODE_SOURCE_LABELS[selection.source ?? ""] ?? selection.source})`
            : ""}
          {" · "}cost so far {formatUsd(run.cost_usd)} of about {formatUsd(run.estimated_cost_usd)} estimated
        </p>
        {selection?.rationale ? <p className="text-sm">{selection.rationale}</p> : null}
      </div>

      {run.stage_message && active ? <Alert tone="info">{run.stage_message}</Alert> : null}
      {run.status === "failed" ? (
        <Alert tone="error">
          {run.error_message ?? "The draft could not be written."}
          {run.error_code ? ` (${run.error_code})` : ""}
        </Alert>
      ) : null}
      {run.warnings.length ? (
        <Alert tone="warning">
          <ul className="list-disc pl-4">
            {run.warnings.map((w) => (
              <li key={w}>{w}</li>
            ))}
          </ul>
        </Alert>
      ) : null}
      {run.status === "waiting_research" && run.research_session_id ? (
        <Alert tone="info">
          Research runs first.{" "}
          <Link href={`/research/${run.research_session_id}`} className="underline">
            Follow the research
          </Link>
          ; the draft starts when it finishes.
        </Alert>
      ) : null}

      {run.draft_id ? (
        <div>
          <Button asChild>
            <Link href={`/studio/drafts/${run.draft_id}`}>Open the draft</Link>
          </Button>
        </div>
      ) : null}

      {run.status === "awaiting_angle" ? <AngleChooser run={run} /> : null}
      <DraftPreview run={run} />
      <Steps run={run} />
      <BudgetTable report={run.budget as BudgetReport | null} />

      {active ? (
        <div className="grid gap-2">
          {cancel.isError ? <Alert tone="error">{errorMessage(cancel.error)}</Alert> : null}
          <div>
            <Button variant="outline" onClick={() => cancel.mutate()} disabled={cancel.isPending}>
              Cancel
            </Button>
          </div>
        </div>
      ) : null}
    </div>
  );
}

function DraftPreview({ run }: { run: RunDetail }) {
  const writing = run.status === "running" && run.current_step === "draft";
  const text = useDraftStream(run.job_id, writing, run.partial_text);
  if (!writing && !text) return null;
  if (run.draft_id) return null;
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">Draft as it is written</CardTitle>
        <CardDescription>Citation markers are checked against the sources when the draft is saved.</CardDescription>
      </CardHeader>
      <CardContent>
        <p aria-live="polite" className="whitespace-pre-wrap text-sm leading-relaxed">
          {text || "Starting…"}
        </p>
      </CardContent>
    </Card>
  );
}

function AngleChooser({ run }: { run: RunDetail }) {
  const angles = runAngles(run);
  const select = useSelectAngle(run.id);
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">Choose an angle</CardTitle>
        <CardDescription>The draft is written from the angle you pick.</CardDescription>
      </CardHeader>
      <CardContent className="grid gap-4">
        {select.isError ? <Alert tone="error">{errorMessage(select.error)}</Alert> : null}
        {angles.map((a, i) => (
          <div key={`${a.title}-${i}`} className="grid gap-2 rounded-md border border-border p-4">
            <h3 className="font-medium">{a.title || `Angle ${i + 1}`}</h3>
            <p className="text-sm">{a.thesis}</p>
            {a.hook ? <p className="text-sm text-muted-foreground">Hook: {a.hook}</p> : null}
            {a.arguments.length ? (
              <ul className="list-disc pl-5 text-sm">
                {a.arguments.map((arg) => (
                  <li key={arg}>{arg}</li>
                ))}
              </ul>
            ) : null}
            {a.counterargument ? (
              <p className="text-sm text-muted-foreground">Counterpoint: {a.counterargument}</p>
            ) : null}
            <div>
              <Button size="sm" onClick={() => select.mutate(i)} disabled={select.isPending}>
                Write this angle
              </Button>
            </div>
          </div>
        ))}
      </CardContent>
    </Card>
  );
}

function Steps({ run }: { run: RunDetail }) {
  if (!run.steps.length) return null;
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">Steps</CardTitle>
        <CardDescription>
          Each step is saved, so a failed run resumes where it stopped. Total {formatUsd(run.cost_usd)} ·{" "}
          {run.tokens_in.toLocaleString()} tokens in · {run.tokens_out.toLocaleString()} out
        </CardDescription>
      </CardHeader>
      <CardContent>
        <ol className="divide-y divide-border">
          {run.steps.map((s) => (
            <li key={s.step_key} className="flex flex-wrap items-center justify-between gap-2 py-2 text-sm">
              <span>{STEP_LABELS[s.step_key] ?? s.step_key}</span>
              <span className="flex items-center gap-3 text-muted-foreground">
                {s.model ? <span>{s.model}</span> : null}
                {Number(s.cost_usd) > 0 ? <span>{formatUsd(s.cost_usd)}</span> : null}
                {s.latency_ms !== null ? <span>{(s.latency_ms / 1000).toFixed(1)} s</span> : null}
                <Badge tone={STEP_TONE[s.status] ?? "neutral"}>
                  {s.status}
                  {s.error_code ? ` · ${s.error_code}` : ""}
                </Badge>
              </span>
            </li>
          ))}
        </ol>
      </CardContent>
    </Card>
  );
}
