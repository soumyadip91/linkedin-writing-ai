"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useState, type ReactNode } from "react";

import { VersionForm, versionValues } from "@/components/skills/version-form";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Textarea } from "@/components/ui/textarea";
import { errorMessage } from "@/lib/api/errors";
import {
  KIND_LABELS,
  SOURCE_TYPE_LABELS,
  STATUS_LABELS,
  statusTone,
  useItem,
  useOverview,
  useUpdateItem,
  useVersions,
  useWorkflow,
  type ItemDetail,
  type KnowledgeVersion,
  type SourceType,
} from "@/lib/mastery";

export default function ItemPage() {
  const { id } = useParams<{ id: string }>();
  const item = useItem(id);
  if (item.isPending) return <p className="text-sm text-muted-foreground">Loading…</p>;
  if (item.isError) return <Alert tone="error">{errorMessage(item.error)}</Alert>;
  return <ItemView item={item.data} />;
}

function ItemView({ item }: { item: ItemDetail }) {
  const overview = useOverview();
  const versions = useVersions(item.id);
  const workflow = useWorkflow(item.id);
  const update = useUpdateItem(item.id);
  const [editing, setEditing] = useState(false);
  const [note, setNote] = useState("");
  const canApprove = overview.data?.can_approve ?? false;
  const latest = item.latest;
  const inReview = latest.validation_status === "in_review";
  const isDraft = latest.validation_status === "draft";
  const retired = item.status === "retired";

  return (
    <div className="grid gap-6">
      <div className="grid gap-2">
        <Link href="/skills" className="text-sm text-muted-foreground hover:underline">
          ← All knowledge
        </Link>
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="text-xl font-semibold">{item.title}</h2>
          <Badge tone={statusTone(item.status)}>{STATUS_LABELS[item.status] ?? item.status}</Badge>
          <Badge>{KIND_LABELS[item.kind as keyof typeof KIND_LABELS] ?? item.kind}</Badge>
        </div>
        <p className="text-sm text-muted-foreground">
          {item.domain_name} › {item.skill_name} · priority {item.priority} · {item.slug}
        </p>
      </div>

      {workflow.isError ? <Alert tone="error">{errorMessage(workflow.error)}</Alert> : null}

      <Card>
        <CardHeader>
          <CardTitle>
            Version {latest.version} <Badge tone={statusTone(latest.validation_status)}>{STATUS_LABELS[latest.validation_status]}</Badge>
          </CardTitle>
          <CardDescription>
            {item.current && item.current.id !== latest.id
              ? `Version ${item.current.version} is the approved version; this one is a proposed change.`
              : item.current
                ? "This is the approved version."
                : "No version of this item has been approved yet."}
          </CardDescription>
        </CardHeader>
        <CardContent className="grid gap-4">
          {editing ? (
            <VersionForm
              initial={versionValues(latest)}
              submitLabel={isDraft ? "Save draft" : "Save as a new draft version"}
              pending={update.isPending}
              error={update.error}
              onSubmit={(values) => update.mutate(values, { onSuccess: () => setEditing(false) })}
            />
          ) : (
            <VersionBody version={latest} />
          )}
          <div className="flex flex-wrap gap-2 border-t border-border pt-4">
            {!retired && !inReview ? (
              <Button variant="outline" onClick={() => setEditing((e) => !e)}>
                {editing ? "Cancel editing" : isDraft ? "Edit draft" : "Propose a change"}
              </Button>
            ) : null}
            {isDraft && !editing ? (
              <Button onClick={() => workflow.mutate({ action: "submit" })} disabled={workflow.isPending}>
                Submit for review
              </Button>
            ) : null}
            {retired ? (
              <Button variant="outline" disabled={!canApprove || workflow.isPending} onClick={() => workflow.mutate({ action: "reinstate" })}>
                Reinstate
              </Button>
            ) : item.current ? (
              <Button variant="outline" disabled={!canApprove || workflow.isPending} onClick={() => workflow.mutate({ action: "retire" })}>
                Retire
              </Button>
            ) : null}
          </div>
          {inReview ? (
            <div className="grid gap-2 rounded-md border border-border p-4">
              <p className="text-sm font-medium">Review</p>
              {!canApprove ? (
                <p className="text-sm text-muted-foreground">Waiting for an approver.</p>
              ) : (
                <>
                  {latest.created_by && !item.can_approve_own ? (
                    <p className="text-xs text-muted-foreground">
                      Another approver must review a version you wrote.
                    </p>
                  ) : null}
                  <Textarea
                    aria-label="Review note"
                    rows={2}
                    placeholder="Note for the author (required to reject)"
                    value={note}
                    onChange={(e) => setNote(e.target.value)}
                  />
                  <div className="flex gap-2">
                    <Button
                      disabled={workflow.isPending}
                      onClick={() => workflow.mutate({ action: "approve", note }, { onSuccess: () => setNote("") })}
                    >
                      Approve
                    </Button>
                    <Button
                      variant="outline"
                      disabled={workflow.isPending || note.trim().length < 3}
                      onClick={() => workflow.mutate({ action: "reject", note }, { onSuccess: () => setNote("") })}
                    >
                      Reject
                    </Button>
                  </div>
                </>
              )}
            </div>
          ) : null}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>History</CardTitle>
          <CardDescription>Versions are never changed after submission; every edit is a new version.</CardDescription>
        </CardHeader>
        <CardContent>
          <ul className="grid gap-2 text-sm">
            {versions.data?.map((v) => (
              <li key={v.id} className="flex flex-wrap items-center gap-2">
                <span className="font-medium">v{v.version}</span>
                <Badge tone={statusTone(v.validation_status)}>{STATUS_LABELS[v.validation_status]}</Badge>
                <span className="text-muted-foreground">{new Date(v.created_at).toLocaleDateString()}</span>
                {v.change_note ? <span>· {v.change_note}</span> : null}
                {v.review_note ? <span className="text-muted-foreground">· Review: {v.review_note}</span> : null}
              </li>
            ))}
          </ul>
        </CardContent>
      </Card>
    </div>
  );
}

function VersionBody({ version }: { version: KnowledgeVersion }) {
  return (
    <dl className="grid gap-3 text-sm">
      <Row label="Principle">{version.principle}</Row>
      <Row label="Why it works">{version.explanation}</Row>
      <Row label="How to apply it">{version.application}</Row>
      {version.examples.length ? (
        <Row label="Examples">
          <ul className="list-disc pl-5">
            {version.examples.map((e) => (
              <li key={e}>{e}</li>
            ))}
          </ul>
        </Row>
      ) : null}
      {version.limitations ? <Row label="Limitations">{version.limitations}</Row> : null}
      <Row label="Source">
        {SOURCE_TYPE_LABELS[version.source_type as SourceType] ?? version.source_type}
        {version.source_title ? ` · ${version.source_title}` : ""}
      </Row>
      <Row label="Applies to">
        {version.applicable_modes.length ? version.applicable_modes.join(", ") : "All modes"} ·{" "}
        {version.applicable_content_types.length ? version.applicable_content_types.join(", ") : "all content types"}
      </Row>
    </dl>
  );
}

function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="grid gap-1 sm:grid-cols-[10rem_1fr]">
      <dt className="text-muted-foreground">{label}</dt>
      <dd>{children}</dd>
    </div>
  );
}
