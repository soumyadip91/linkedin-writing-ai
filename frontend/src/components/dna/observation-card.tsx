"use client";

import { useState } from "react";

import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { errorMessage } from "@/lib/api/errors";
import {
  CLASSIFICATION_LABELS,
  CONTENT_TYPE_LABELS,
  NOT_APPLIED_LABELS,
  useOverride,
  type DnaEvidence,
  type DnaObservation,
} from "@/lib/dna";

const METRIC_LABELS: Record<string, string> = {
  uses_emoji: "uses emoji",
  uses_hashtags: "uses hashtags",
  uses_lists: "uses lists",
  uses_headings: "uses headings",
  uses_styled_text: "uses styled text",
};

function EvidenceItem({ item }: { item: DnaEvidence }) {
  const source = item.sample_available
    ? item.sample_title
    : "a sample you have since removed";
  if (item.kind === "metric") {
    const metric = item.metric
      ? (METRIC_LABELS[item.metric] ?? item.metric.replaceAll("_", " "))
      : "value";
    return (
      <li className="text-sm text-muted-foreground">
        Measured in{" "}
        <span className="font-medium text-foreground">{source}</span>: {metric}{" "}
        = {Number(item.value ?? 0).toLocaleString()}
      </li>
    );
  }
  return (
    <li className="text-sm">
      <blockquote className="border-l-2 border-border pl-3 italic whitespace-pre-line">
        {item.quote}
      </blockquote>
      <p className="mt-1 pl-3 text-xs text-muted-foreground">From {source}</p>
    </li>
  );
}

export function ObservationCard({
  observation: o,
  editable = true,
}: {
  observation: DnaObservation;
  editable?: boolean;
}) {
  const [showEvidence, setShowEvidence] = useState(false);
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(o.statement);
  const override = useOverride();
  const cls = CLASSIFICATION_LABELS[o.classification] ?? {
    label: o.classification,
    tone: "neutral" as const,
  };
  const evidenceId = `evidence-${o.key.replaceAll(".", "-")}`;

  const act = (action: "accept" | "reject" | "edit" | null, edited?: string) =>
    override.mutate(
      {
        key: o.key,
        body: { action, edited_statement: edited ?? null, reason: null },
      },
      { onSuccess: () => setEditing(false) },
    );

  return (
    <article
      className={`rounded-md border p-4 ${o.applied ? "border-border" : "border-dashed border-border bg-muted/40"}`}
      aria-label={o.statement}
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <p
          className={`text-sm ${o.override === "reject" ? "text-muted-foreground line-through" : ""}`}
        >
          {o.statement}
        </p>
        <div className="flex flex-wrap gap-1">
          <Badge tone={cls.tone}>{cls.label}</Badge>
          <Badge>{o.confidence} confidence</Badge>
          {o.override ? (
            <Badge tone="info">
              {o.override === "reject"
                ? "Rejected by you"
                : o.override === "edit"
                  ? "Edited by you"
                  : "Confirmed by you"}
            </Badge>
          ) : null}
        </div>
      </div>
      <p className="mt-2 text-xs text-muted-foreground">
        Seen in {o.support_count} of {o.sample_count} samples ·{" "}
        {o.source === "stylometry" ? "measured" : "read by AI, quotes verified"}
        {o.applies_to.length
          ? ` · mainly in ${o.applies_to.map((t) => CONTENT_TYPE_LABELS[t] ?? t).join(", ")}`
          : ""}
      </p>
      {o.override === "edit" ? (
        <p className="mt-1 text-xs text-muted-foreground">
          Observed: {o.observed_statement}
        </p>
      ) : null}
      {!o.applied && o.not_applied_reason ? (
        <p className="mt-1 text-xs text-amber-800">
          {NOT_APPLIED_LABELS[o.not_applied_reason] ?? o.not_applied_reason}
        </p>
      ) : null}

      <div className="mt-3 flex flex-wrap gap-2">
        <Button
          size="sm"
          variant="ghost"
          aria-expanded={showEvidence}
          aria-controls={evidenceId}
          onClick={() => setShowEvidence((v) => !v)}
        >
          {showEvidence
            ? "Hide evidence"
            : `Show evidence (${o.evidence.length})`}
        </Button>
        {editable ? (
          <>
            {o.override !== "accept" ? (
              <Button
                size="sm"
                variant="outline"
                onClick={() => act("accept")}
                disabled={override.isPending}
              >
                This is right
              </Button>
            ) : null}
            <Button
              size="sm"
              variant="outline"
              onClick={() => setEditing((v) => !v)}
              disabled={override.isPending}
            >
              Correct it
            </Button>
            {o.override !== "reject" ? (
              <Button
                size="sm"
                variant="outline"
                onClick={() => act("reject")}
                disabled={override.isPending}
              >
                Not me
              </Button>
            ) : null}
            {o.override ? (
              <Button
                size="sm"
                variant="ghost"
                onClick={() => act(null)}
                disabled={override.isPending}
              >
                Undo my change
              </Button>
            ) : null}
          </>
        ) : null}
      </div>

      {editing ? (
        <form
          className="mt-3 grid gap-2"
          onSubmit={(event) => {
            event.preventDefault();
            if (draft.trim()) act("edit", draft.trim());
          }}
        >
          <Label htmlFor={`edit-${o.key}`}>Corrected statement</Label>
          <Textarea
            id={`edit-${o.key}`}
            value={draft}
            maxLength={1000}
            onChange={(e) => setDraft(e.target.value)}
          />
          <div className="flex gap-2">
            <Button
              size="sm"
              type="submit"
              disabled={override.isPending || !draft.trim()}
            >
              Save correction
            </Button>
            <Button
              size="sm"
              variant="ghost"
              type="button"
              onClick={() => setEditing(false)}
            >
              Cancel
            </Button>
          </div>
        </form>
      ) : null}
      {override.isError ? (
        <Alert tone="error" className="mt-2">
          {errorMessage(override.error)}
        </Alert>
      ) : null}

      {showEvidence ? (
        <ul id={evidenceId} className="mt-3 grid gap-3">
          {o.evidence.map((item, i) => (
            <EvidenceItem key={`${item.example_id}-${i}`} item={item} />
          ))}
        </ul>
      ) : null}
    </article>
  );
}
