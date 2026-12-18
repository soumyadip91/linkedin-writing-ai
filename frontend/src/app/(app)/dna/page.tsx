"use client";

import Link from "next/link";
import { useState } from "react";

import { ObservationCard } from "@/components/dna/observation-card";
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
import { errorMessage } from "@/lib/api/errors";
import {
  CONTENT_TYPE_LABELS,
  LAYER_LABELS,
  STATUS_COPY,
  groupByLayer,
  thresholdProgress,
  useAnalyze,
  useDnaOptions,
  useDnaProfile,
  type DnaProfile,
} from "@/lib/dna";

export default function DnaProfilePage() {
  const profile = useDnaProfile();
  const options = useDnaOptions();

  if (profile.isPending)
    return <p className="text-sm text-muted-foreground">Loading…</p>;
  if (profile.isError)
    return <Alert tone="error">{errorMessage(profile.error)}</Alert>;
  const p = profile.data;

  return (
    <div className="grid gap-6">
      {options.data && !options.data.llm_configured ? (
        <Alert tone="info">
          AI analysis is not configured on this server (no Anthropic API key).
          Analysis still measures formatting, structure and language from your
          samples, but voice, editorial habits and thinking need the AI layer.
        </Alert>
      ) : null}
      <StatusCard profile={p} thresholds={options.data?.thresholds} />
      {p.version ? <Observations profile={p} /> : null}
      {p.version ? <BriefCard profile={p} /> : null}
      {p.version && p.positions.length ? <Positions profile={p} /> : null}
    </div>
  );
}

function Meter({
  label,
  value,
  detail,
}: {
  label: string;
  value: number;
  detail: string;
}) {
  const pct = Math.round(value * 100);
  return (
    <div className="grid gap-1">
      <div className="flex justify-between text-xs text-muted-foreground">
        <span>{label}</span>
        <span>{detail}</span>
      </div>
      <div
        className="h-2 rounded-full bg-muted"
        role="progressbar"
        aria-label={label}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={pct}
      >
        <div
          className="h-2 rounded-full bg-primary"
          style={{ width: `${pct}%` }}
        />
      </div>
    </div>
  );
}

function StatusCard({
  profile: p,
  thresholds,
}: {
  profile: DnaProfile;
  thresholds?: Record<string, number>;
}) {
  const analyze = useAnalyze();
  const status = STATUS_COPY[p.status] ?? {
    label: p.status,
    tone: "info" as const,
    help: "",
  };
  const stats = p.sample_stats;
  const sampleStatus = STATUS_COPY[stats.status];
  const busy = p.analysis.state === "queued" || p.analysis.state === "running";
  const canAnalyse =
    stats.status !== "insufficient" && stats.pending === 0 && !busy;
  const progress = thresholds
    ? thresholdProgress(stats, thresholds, stats.status)
    : null;
  const established = stats.status === "established";
  const validity = p.quality?.evidence_validity as number | null | undefined;

  return (
    <Card>
      <CardHeader>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <CardTitle>Your profile</CardTitle>
          <Badge tone={status.tone}>
            {p.version ? status.label : "Not analysed yet"}
          </Badge>
        </div>
        <CardDescription>
          {p.version
            ? `Version ${p.version.version_number}, from ${p.version.sample_count} samples, analysed ${new Date(p.version.created_at).toLocaleString()}. ${status.help}`
            : "Add samples of your own writing, then analyse them to build your profile."}
        </CardDescription>
      </CardHeader>
      <CardContent className="grid gap-4">
        <p className="text-sm">
          {stats.samples} samples · {stats.words.toLocaleString()} words of your
          own
          {stats.content_types.length
            ? ` · ${stats.content_types.map((t) => CONTENT_TYPE_LABELS[t] ?? t).join(", ")}`
            : ""}
          {stats.excluded ? ` · ${stats.excluded} excluded` : ""}
          {stats.pending ? ` · ${stats.pending} still processing` : ""}
        </p>
        {progress && thresholds && !established ? (
          <div className="grid gap-2">
            <p className="text-xs text-muted-foreground">
              Towards{" "}
              {progress.target === "established"
                ? "an established"
                : "a provisional"}{" "}
              profile
            </p>
            <Meter
              label="Samples"
              value={progress.samples}
              detail={`${stats.samples} of ${progress.target === "established" ? thresholds.established_samples : thresholds.min_samples}`}
            />
            <Meter
              label="Words"
              value={progress.words}
              detail={`${stats.words.toLocaleString()} of ${(progress.target === "established" ? thresholds.established_words : thresholds.min_words)?.toLocaleString()}`}
            />
          </div>
        ) : null}
        {stats.next_requirements.length ? (
          <ul className="list-disc pl-5 text-sm text-muted-foreground">
            {stats.next_requirements.map((r) => (
              <li key={r}>{r}</li>
            ))}
          </ul>
        ) : null}

        {busy ? (
          <Alert tone="info" aria-live="polite">
            {p.analysis.message ?? "Analysing your samples"}
            {p.analysis.progress_pct != null
              ? ` (${p.analysis.progress_pct}%)`
              : ""}
            . This page updates automatically.
          </Alert>
        ) : null}
        {p.analysis.state === "failed" ? (
          <Alert tone="error">
            {p.analysis.error_message ?? "The last analysis failed."}
          </Alert>
        ) : null}
        {p.version && validity != null ? (
          <p className="text-xs text-muted-foreground">
            Evidence check: {Math.round(validity * 100)}% of quotes proposed by
            the AI were found verbatim in your own words. Anything that was not
            found was removed before saving.
          </p>
        ) : null}

        <div className="flex flex-wrap items-center gap-2">
          {stats.samples === 0 ? (
            <Button asChild>
              <Link href="/dna/samples">Add your first samples</Link>
            </Button>
          ) : (
            <Button
              onClick={() => analyze.mutate(Boolean(p.version))}
              disabled={!canAnalyse || analyze.isPending}
            >
              {p.version ? "Analyse again" : "Analyse my writing"}
            </Button>
          )}
          {sampleStatus &&
          stats.samples > 0 &&
          stats.status === "insufficient" ? (
            <span className="text-xs text-muted-foreground">
              Add more samples to analyse.
            </span>
          ) : null}
        </div>
        {analyze.isError ? (
          <Alert tone="error">{errorMessage(analyze.error)}</Alert>
        ) : null}
      </CardContent>
    </Card>
  );
}

function Observations({ profile: p }: { profile: DnaProfile }) {
  const groups = groupByLayer(p.observations);
  const applied = p.observations.filter((o) => o.applied).length;
  if (!groups.length) {
    return (
      <Alert tone="info">
        This version has no observations yet. Add more samples and analyse
        again.
      </Alert>
    );
  }
  return (
    <section className="grid gap-4" aria-labelledby="observations-heading">
      <div>
        <h2 id="observations-heading" className="text-lg font-semibold">
          What we noticed
        </h2>
        <p className="text-sm text-muted-foreground">
          {applied} of {p.observations.length} observations are applied to your
          writing. Confirm, correct or reject any of them; your changes carry
          over to future versions.
        </p>
      </div>
      {groups.map(([layer, items]) => (
        <Card key={layer}>
          <CardHeader>
            <CardTitle>{LAYER_LABELS[layer]?.label ?? layer}</CardTitle>
            <CardDescription>{LAYER_LABELS[layer]?.help}</CardDescription>
          </CardHeader>
          <CardContent className="grid gap-3">
            {items.map((o) => (
              <ObservationCard key={o.key} observation={o} />
            ))}
          </CardContent>
        </Card>
      ))}
    </section>
  );
}

function BriefCard({ profile: p }: { profile: DnaProfile }) {
  const [open, setOpen] = useState(false);
  return (
    <Card>
      <CardHeader>
        <CardTitle>Writing brief</CardTitle>
        <CardDescription>
          The compact instructions that will guide drafts in your voice (about{" "}
          {p.brief.token_estimate} tokens).
          {p.brief.omitted_keys.length
            ? ` ${p.brief.omitted_keys.length} lower-priority observations did not fit and are left out.`
            : ""}
        </CardDescription>
      </CardHeader>
      <CardContent className="grid gap-2">
        <Button
          size="sm"
          variant="outline"
          className="w-fit"
          aria-expanded={open}
          onClick={() => setOpen((v) => !v)}
        >
          {open ? "Hide brief" : "Show brief"}
        </Button>
        {open ? (
          <pre className="max-h-96 overflow-auto rounded-md bg-muted p-3 text-xs whitespace-pre-wrap">
            {p.brief.text || "Nothing is applied yet."}
          </pre>
        ) : null}
      </CardContent>
    </Card>
  );
}

function Positions({ profile: p }: { profile: DnaProfile }) {
  return (
    <Card>
      <CardHeader>
        <CardTitle>Positions you have taken</CardTitle>
        <CardDescription>
          Stances found in your samples, with the quote and date.{" "}
          {p.use_past_positions
            ? "They may be referenced in drafts."
            : "They are not used in drafts; you can change this under Rules, test and data."}
        </CardDescription>
      </CardHeader>
      <CardContent>
        <ul className="grid gap-3">
          {p.positions.map((pos, i) => (
            <li key={`${pos.example_id}-${i}`} className="text-sm">
              <p>
                <span className="font-medium">{pos.topic}:</span> {pos.stance}
              </p>
              {pos.evidence.quote ? (
                <blockquote className="mt-1 border-l-2 border-border pl-3 text-xs italic text-muted-foreground">
                  {pos.evidence.quote}
                </blockquote>
              ) : null}
              <p className="mt-1 text-xs text-muted-foreground">
                {pos.sample_title ?? "Removed sample"}
                {pos.written_at ? ` · ${pos.written_at}` : ""}
              </p>
            </li>
          ))}
        </ul>
      </CardContent>
    </Card>
  );
}
