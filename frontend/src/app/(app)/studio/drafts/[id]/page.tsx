"use client";

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useState } from "react";

import { BudgetTable } from "@/components/studio/budget-table";
import { ReviewPanel } from "@/components/studio/review-panel";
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
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { api, unwrap } from "@/lib/api/client";
import { ApiError, errorMessage } from "@/lib/api/errors";
import {
  CONTENT_TYPE_LABELS,
  MODE_SOURCE_LABELS,
  STEP_LABELS,
  diffWords,
  formatUsd,
  splitMarkers,
  stripMarkers,
  useDraft,
  useProvenance,
  useRestoreVersion,
  useSaveVersion,
  useUpdateDraft,
  useVersion,
  useVersions,
  wordCount,
  type ContentType,
  type DraftDetail,
  type DraftSaveOut,
  type Provenance,
} from "@/lib/content";

const ORIGIN_LABELS: Record<string, string> = {
  ai_generate: "Written by AI",
  ai_refine: "Refined by AI",
  user_edit: "Your edit",
  restore: "Restored",
};

export default function DraftPage() {
  const { id } = useParams<{ id: string }>();
  const draft = useDraft(id);
  const [lastSave, setLastSave] = useState<DraftSaveOut | null>(null);
  if (draft.isPending) return <p className="text-sm text-muted-foreground">Loading…</p>;
  if (draft.isError) return <Alert tone="error">{errorMessage(draft.error)}</Alert>;
  // Remount the editor whenever the current version changes (save, restore), so it starts from that text. The
  // result of the last save is kept here, above the remount, so its notices survive it.
  return (
    <DraftView
      key={draft.data.current_version?.id ?? "none"}
      draft={draft.data}
      lastSave={lastSave}
      onSaved={setLastSave}
    />
  );
}

function DraftView({
  draft,
  lastSave,
  onSaved,
}: {
  draft: DraftDetail;
  lastSave: DraftSaveOut | null;
  onSaved: (out: DraftSaveOut) => void;
}) {
  const router = useRouter();
  const current = draft.current_version;
  const [text, setText] = useState(current?.text ?? "");
  const [note, setNote] = useState("");
  const [viewing, setViewing] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const save = useSaveVersion(draft.id);
  const update = useUpdateDraft(draft.id);
  const dirty = text !== (current?.text ?? "");
  const conflict = save.error instanceof ApiError && save.error.code === "version_conflict";
  // Notices from the save that produced the version on screen.
  const saved = lastSave && lastSave.version.id === current?.id ? lastSave : null;

  async function copyForLinkedIn() {
    await navigator.clipboard.writeText(stripMarkers(text).trim());
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  }

  async function remove() {
    await unwrap(api.DELETE("/api/v1/content/{draft_id}", { params: { path: { draft_id: draft.id } } }));
    router.push("/studio");
  }

  return (
    <div className="grid gap-6">
      <div className="grid gap-2">
        <Link href="/studio" className="text-sm text-primary hover:underline">
          ← Writing Studio
        </Link>
        <TitleEditor draft={draft} />
        <p className="text-sm text-muted-foreground">
          {CONTENT_TYPE_LABELS[draft.content_type as ContentType] ?? draft.content_type}
          {draft.mode ? ` · ${draft.mode}` : ""} · version {current?.version_number ?? "–"} ·{" "}
          {wordCount(text)} words
          {draft.run_id ? (
            <>
              {" · "}
              <Link href={`/studio/runs/${draft.run_id}`} className="underline">
                generation details
              </Link>
            </>
          ) : null}
        </p>
      </div>

      <Card>
        <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-2">
          <CardTitle className="text-base">Draft</CardTitle>
          <div className="flex flex-wrap gap-2">
            <Button size="sm" variant="outline" onClick={copyForLinkedIn}>
              {copied ? "Copied" : "Copy for LinkedIn"}
            </Button>
            <Button size="sm" variant="outline" asChild>
              <a href={`/api/v1/content/${draft.id}/export?format=markdown`}>Download Markdown</a>
            </Button>
            <Button
              size="sm"
              variant="outline"
              disabled={update.isPending}
              onClick={() => update.mutate({ status: draft.status === "final" ? "draft" : "final" })}
            >
              {draft.status === "final" ? "Mark as draft" : "Mark as final"}
            </Button>
          </div>
        </CardHeader>
        <CardContent className="grid gap-3">
          {draft.status === "final" ? <Badge tone="success">Final</Badge> : null}
          <Textarea
            aria-label="Draft text"
            rows={18}
            value={text}
            onChange={(e) => setText(e.target.value)}
            className="font-[inherit] leading-relaxed"
          />
          <p className="text-xs text-muted-foreground">
            Markers like [C1] cite a verified research claim and [R1] a passage from your resources. They are removed
            when you copy for LinkedIn. Deleting a marker removes that citation from the next version.
          </p>
          <div className="flex flex-wrap items-center gap-2">
            <Input
              aria-label="Version note"
              placeholder="What changed (optional)"
              value={note}
              maxLength={300}
              onChange={(e) => setNote(e.target.value)}
              className="max-w-sm"
            />
            <Button
              disabled={!dirty || !current || save.isPending || !text.trim()}
              onClick={() =>
                current &&
                // mutateAsync, not a per-call onSuccess: the save remounts this view (new current version), and
                // React Query skips per-call callbacks of an unmounted observer. Errors show through `save.error`.
                save
                  .mutateAsync({ text, base_version_id: current.id, note: note || null })
                  .then(onSaved)
                  .catch(() => undefined)
              }
            >
              {save.isPending ? "Saving…" : "Save as new version"}
            </Button>
            {dirty ? (
              <Button variant="ghost" onClick={() => setText(current?.text ?? "")}>
                Discard changes
              </Button>
            ) : null}
          </div>
          {conflict ? (
            <Alert tone="warning">
              Someone saved a newer version while you were editing. Copy your text, reload the page and apply your
              changes to the latest version.
            </Alert>
          ) : save.isError ? (
            <Alert tone="error">{errorMessage(save.error)}</Alert>
          ) : null}
          {saved?.unreferenced_markers.length ? (
            <Alert tone="warning">
              These markers have no source and were left as plain text: {saved.unreferenced_markers.join(", ")}.
            </Alert>
          ) : null}
          {saved?.learning_proposals?.length ? (
            <Alert tone="info">
              Your edits keep making the same change ({(saved.learning_proposals ?? []).map((p) => p.title).join(" ")}).{" "}
              <Link href="/dna/learning" className="underline">
                Review the suggested preference
              </Link>
              . Nothing changes in your Writing DNA unless you approve it.
            </Alert>
          ) : null}
          {update.isError ? <Alert tone="error">{errorMessage(update.error)}</Alert> : null}
        </CardContent>
      </Card>

      {current ? (
        <ReviewPanel draftId={draft.id} versionId={current.id} versionText={current.text} isCurrent />
      ) : null}

      {current ? <ProvenancePanel draftId={draft.id} versionId={viewing ?? current.id} /> : null}
      <Versions draft={draft} viewing={viewing} onView={setViewing} />

      <div>
        <Button variant="destructive" size="sm" onClick={remove}>
          Delete draft
        </Button>
      </div>
    </div>
  );
}

function TitleEditor({ draft }: { draft: DraftDetail }) {
  const [title, setTitle] = useState(draft.title);
  const update = useUpdateDraft(draft.id);
  return (
    <div className="flex flex-wrap items-center gap-2">
      <Input
        aria-label="Draft title"
        value={title}
        maxLength={300}
        onChange={(e) => setTitle(e.target.value)}
        className="max-w-xl text-lg font-semibold"
      />
      {title.trim() && title !== draft.title ? (
        <Button size="sm" variant="outline" onClick={() => update.mutate({ title: title.trim() })}>
          Save title
        </Button>
      ) : null}
    </div>
  );
}

function Versions({
  draft,
  viewing,
  onView,
}: {
  draft: DraftDetail;
  viewing: string | null;
  onView: (id: string | null) => void;
}) {
  const versions = useVersions(draft.id);
  const version = useVersion(draft.id, viewing);
  const restore = useRestoreVersion(draft.id);
  const [comparing, setComparing] = useState<string | null>(null);
  const compared = (versions.data ?? []).find((v) => v.id === comparing);
  const parentId = compared?.parent_version_id ?? null;
  const left = useVersion(draft.id, comparing ? parentId : null);
  const right = useVersion(draft.id, comparing);
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">Versions</CardTitle>
        <CardDescription>Every save is kept. Restoring creates a new version from an old one.</CardDescription>
      </CardHeader>
      <CardContent className="grid gap-3">
        {restore.isError ? <Alert tone="error">{errorMessage(restore.error)}</Alert> : null}
        <ul className="divide-y divide-border">
          {(versions.data ?? []).map((v) => {
            const isCurrent = v.id === draft.current_version?.id;
            return (
              <li key={v.id} className="flex flex-wrap items-center justify-between gap-2 py-2 text-sm">
                <span>
                  Version {v.version_number} · {ORIGIN_LABELS[v.origin] ?? v.origin} · {v.word_count} words ·{" "}
                  {new Date(v.created_at).toLocaleString()}
                  {v.note ? <span className="text-muted-foreground"> · {v.note}</span> : null}
                </span>
                <span className="flex gap-2">
                  {isCurrent ? <Badge tone="info">Current</Badge> : null}
                  <Button size="sm" variant="ghost" onClick={() => onView(viewing === v.id ? null : v.id)}>
                    {viewing === v.id ? "Hide" : "View"}
                  </Button>
                  {v.parent_version_id ? (
                    <Button
                      size="sm"
                      variant="ghost"
                      onClick={() => setComparing(comparing === v.id ? null : v.id)}
                    >
                      {comparing === v.id ? "Hide changes" : "Changes"}
                    </Button>
                  ) : null}
                  {!isCurrent ? (
                    <Button
                      size="sm"
                      variant="outline"
                      disabled={restore.isPending}
                      onClick={() => restore.mutate(v.id, { onSuccess: () => onView(null) })}
                    >
                      Restore
                    </Button>
                  ) : null}
                </span>
              </li>
            );
          })}
        </ul>
        {comparing && left.data && right.data ? (
          <div className="rounded-md border border-border p-4">
            <p className="mb-2 text-xs text-muted-foreground">
              Changes from version {left.data.version_number} to version {right.data.version_number}:{" "}
              <span className="rounded bg-emerald-100 px-1">added</span>{" "}
              <span className="rounded bg-destructive/15 px-1 line-through">removed</span>
            </p>
            <p className="whitespace-pre-wrap text-sm leading-relaxed">
              {diffWords(left.data.text, right.data.text).map((part, i) =>
                part.kind === "same" ? (
                  <span key={i}>{part.text}</span>
                ) : part.kind === "added" ? (
                  <ins key={i} className="rounded bg-emerald-100 no-underline">
                    {part.text}
                  </ins>
                ) : (
                  <del key={i} className="rounded bg-destructive/15">
                    {part.text}
                  </del>
                ),
              )}
            </p>
          </div>
        ) : null}
        {viewing && version.data ? (
          <div className="rounded-md border border-border bg-muted/40 p-4">
            <p className="mb-2 text-xs text-muted-foreground">
              Version {version.data.version_number}. Sources below are for this version.
            </p>
            <MarkedText text={version.data.text} />
          </div>
        ) : null}
        {viewing && version.data && viewing !== draft.current_version?.id ? (
          <ReviewPanel
            draftId={draft.id}
            versionId={viewing}
            versionText={version.data.text}
            isCurrent={false}
          />
        ) : null}
      </CardContent>
    </Card>
  );
}

/** Draft text with citation markers rendered as links to their entry in the sources panel. */
function MarkedText({ text }: { text: string }) {
  return (
    <p className="whitespace-pre-wrap text-sm leading-relaxed">
      {splitMarkers(text).map((part, i) =>
        part.kind === "text" ? (
          <span key={i}>{part.text}</span>
        ) : (
          <a
            key={i}
            href={`#source-${part.marker}`}
            className="mx-0.5 rounded bg-primary/10 px-1 text-xs font-medium text-primary"
          >
            {part.marker}
          </a>
        ),
      )}
    </p>
  );
}

function ProvenancePanel({ draftId, versionId }: { draftId: string; versionId: string }) {
  const prov = useProvenance(draftId, versionId);
  if (prov.isPending) return null;
  if (prov.isError) return <Alert tone="error">{errorMessage(prov.error)}</Alert>;
  const p: Provenance = prov.data;
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">Where this draft came from</CardTitle>
        <CardDescription>
          Version {p.version_number}. The four sources are kept separate: knowledge shapes structure, your Writing
          DNA shapes voice, and only research claims and your resources supply facts.
        </CardDescription>
      </CardHeader>
      <CardContent className="grid gap-6">
        <Section title="Professional knowledge">
          {p.knowledge.length ? (
            <ul className="grid gap-2">
              {p.knowledge.map((k) => (
                <li key={k.version_id} className="text-sm">
                  <span className="font-medium">{k.title}</span>{" "}
                  <span className="text-muted-foreground">
                    · {k.kind} v{k.version} · {k.purpose === "required_skill" ? "required by the mode" : "retrieved"}
                  </span>
                  {k.principle ? <p className="text-muted-foreground">{k.principle}</p> : null}
                </li>
              ))}
            </ul>
          ) : (
            <Empty>No professional knowledge items were used.</Empty>
          )}
        </Section>

        <Section title="Writing DNA">
          {p.writing_dna.version_id ? (
            <div className="grid gap-1 text-sm">
              <p>
                Profile version {p.writing_dna.version_number}
                {p.writing_dna.status ? ` (${p.writing_dna.status})` : ""}
                {p.writing_dna.applied_traits !== undefined ? ` · ${p.writing_dna.applied_traits} traits applied` : ""}
              </p>
              {p.writing_dna.exemplars.length ? (
                <p className="text-muted-foreground">
                  Voice examples:{" "}
                  {p.writing_dna.exemplars
                    .map((e) => (e.available ? (e.title ?? "Untitled sample") : "a sample since deleted"))
                    .join(", ")}
                  . Examples guide voice only; their content is not reused.
                </p>
              ) : null}
            </div>
          ) : (
            <Empty>
              No Writing DNA profile yet, so the draft uses neutral style.{" "}
              <Link href="/dna" className="underline">
                Build your profile
              </Link>
              .
            </Empty>
          )}
        </Section>

        <Section title="Research claims">
          {p.research_claims.length ? (
            <ul className="grid gap-3">
              {p.research_claims.map((c) => (
                <li key={c.marker} id={`source-${c.marker}`} className="grid gap-1 text-sm">
                  <p>
                    <Badge tone="info">{c.marker}</Badge> {c.statement}
                  </p>
                  <p className="text-xs text-muted-foreground">
                    {c.status_when_used.replace("_", " ")} when used
                    {c.status_now && c.status_now !== c.status_when_used ? ` · now ${c.status_now.replace("_", " ")}` : ""}
                    {!c.available ? " · the claim has since been deleted" : ""}
                  </p>
                  {c.sources.map((s) => (
                    <blockquote key={s.url} className="border-l-2 border-border pl-3 text-xs text-muted-foreground">
                      “{s.quote}” —{" "}
                      <a href={s.url} target="_blank" rel="noopener noreferrer nofollow" className="underline">
                        {s.title || s.publisher || s.url}
                      </a>
                      {s.published_at ? `, ${new Date(s.published_at).toLocaleDateString()}` : ""}
                    </blockquote>
                  ))}
                </li>
              ))}
            </ul>
          ) : (
            <Empty>No research claims are cited.</Empty>
          )}
        </Section>

        <Section title="Your resources">
          {p.resources.length ? (
            <ul className="grid gap-3">
              {p.resources.map((r) => (
                <li key={r.marker} id={`source-${r.marker}`} className="grid gap-1 text-sm">
                  <p>
                    <Badge tone="info">{r.marker}</Badge>{" "}
                    {r.available && r.resource_id ? (
                      <Link href={`/resources/${r.resource_id}`} className="underline">
                        {r.title ?? "Untitled resource"}
                      </Link>
                    ) : (
                      <span className="text-muted-foreground">A resource since deleted or no longer permitted</span>
                    )}
                    {r.heading_path ? <span className="text-muted-foreground"> · {r.heading_path}</span> : null}
                    {r.page ? <span className="text-muted-foreground"> · page {r.page}</span> : null}
                  </p>
                  {r.excerpt ? (
                    <blockquote className="border-l-2 border-border pl-3 text-xs text-muted-foreground">
                      {r.excerpt}
                    </blockquote>
                  ) : null}
                </li>
              ))}
            </ul>
          ) : (
            <Empty>No resource passages are cited.</Empty>
          )}
        </Section>

        {p.run ? (
          <Section title="Generation">
            <div className="grid gap-2 text-sm">
              <p>
                {p.run.mode_selection
                  ? `${p.run.mode_selection.name} (${MODE_SOURCE_LABELS[p.run.mode_selection.source] ?? p.run.mode_selection.source}) · `
                  : ""}
                {formatUsd(p.run.cost_usd)} · {p.run.tokens_in.toLocaleString()} tokens in ·{" "}
                {p.run.tokens_out.toLocaleString()} out
                {p.run.research_topic ? ` · research: ${p.run.research_topic}` : ""}
              </p>
              <ul className="grid gap-1 text-xs text-muted-foreground">
                {p.run.steps
                  .filter((s) => s.model)
                  .map((s) => (
                    <li key={s.step_key}>
                      {STEP_LABELS[s.step_key] ?? s.step_key}: {s.model} · {formatUsd(s.cost_usd)}
                    </li>
                  ))}
              </ul>
              {p.run.warnings.length ? (
                <Alert tone="warning">
                  <ul className="list-disc pl-4">
                    {p.run.warnings.map((w) => (
                      <li key={w}>{w}</li>
                    ))}
                  </ul>
                </Alert>
              ) : null}
            </div>
            <BudgetTable report={p.run.budget} />
          </Section>
        ) : null}
      </CardContent>
    </Card>
  );
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="grid gap-2">
      <h3 className="text-sm font-semibold">{title}</h3>
      {children}
    </section>
  );
}

function Empty({ children }: { children: React.ReactNode }) {
  return <p className="text-sm text-muted-foreground">{children}</p>;
}
