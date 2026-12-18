"use client";

import { useState, type FormEvent } from "react";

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
import { Label } from "@/components/ui/label";
import { Select } from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import { errorMessage } from "@/lib/api/errors";
import {
  CONTENT_TYPE_LABELS,
  JOB_ACTIVE,
  PREFERENCE_KIND_LABELS,
  exportUrl,
  useDeleteAll,
  useDnaOptions,
  useDnaProfile,
  useJob,
  useStartTest,
  useUpdateProfile,
  type DnaPreferenceIn,
  type DnaProfile,
} from "@/lib/dna";

const KINDS = Object.keys(PREFERENCE_KIND_LABELS) as DnaPreferenceIn["kind"][];

export default function DnaSettingsPage() {
  const profile = useDnaProfile();
  if (profile.isPending)
    return <p className="text-sm text-muted-foreground">Loading…</p>;
  if (profile.isError)
    return <Alert tone="error">{errorMessage(profile.error)}</Alert>;
  return (
    <div className="grid gap-6">
      <Rules profile={profile.data} />
      <Toggles profile={profile.data} />
      <TestPanel profile={profile.data} />
      <DataCard />
    </div>
  );
}

function asRules(preferences: DnaProfile["preferences"]): DnaPreferenceIn[] {
  return preferences.map((p) => ({
    kind: p.kind as DnaPreferenceIn["kind"],
    value: p.value,
  }));
}

/** Order-insensitive identity of a rule list, for detecting unsaved changes. */
function ruleSignature(rules: { kind: string; value: string }[]): string {
  return JSON.stringify(
    rules.map((r) => `${r.kind}\u0000${r.value.toLowerCase()}`).sort(),
  );
}

function Rules({ profile }: { profile: DnaProfile }) {
  const update = useUpdateProfile();
  // Initialised once from the loaded profile; replaced with the server's copy after each save.
  const [items, setItems] = useState<DnaPreferenceIn[]>(() =>
    asRules(profile.preferences),
  );
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const dirty = ruleSignature(items) !== ruleSignature(profile.preferences);
  const learned = new Set(
    profile.preferences
      .filter((p) => p.source === "learned_approved")
      .map((p) => `${p.kind}\u0000${p.value}`),
  );

  function add(kind: DnaPreferenceIn["kind"], event: FormEvent) {
    event.preventDefault();
    const value = (drafts[kind] ?? "").trim();
    if (
      !value ||
      items.some(
        (i) => i.kind === kind && i.value.toLowerCase() === value.toLowerCase(),
      )
    )
      return;
    setItems((list) => [...list, { kind, value }]);
    setDrafts((d) => ({ ...d, [kind]: "" }));
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>Your rules</CardTitle>
        <CardDescription>
          Explicit rules always apply, even before your profile has enough
          samples, and are never dropped to save space.
        </CardDescription>
      </CardHeader>
      <CardContent className="grid gap-5">
        {KINDS.map((kind) => {
          const meta = PREFERENCE_KIND_LABELS[kind] ?? {
            label: kind,
            help: "",
            placeholder: "",
          };
          const list = items.filter((i) => i.kind === kind);
          return (
            <section
              key={kind}
              className="grid gap-2"
              aria-labelledby={`rules-${kind}`}
            >
              <div>
                <h3 id={`rules-${kind}`} className="text-sm font-medium">
                  {meta.label}
                </h3>
                <p className="text-xs text-muted-foreground">{meta.help}</p>
              </div>
              {list.length ? (
                <ul className="flex flex-wrap gap-2">
                  {list.map((item) => (
                    <li
                      key={item.value}
                      className="flex items-center gap-1 rounded-full border border-border px-3 py-1 text-sm"
                    >
                      {item.value}
                      {learned.has(`${kind}\u0000${item.value}`) ? (
                        <span
                          className="text-xs text-muted-foreground"
                          title="Learned from your edits after you approved it"
                        >
                          (learned)
                        </span>
                      ) : null}
                      <button
                        type="button"
                        className="ml-1 text-muted-foreground hover:text-destructive"
                        aria-label={`Remove ${item.value}`}
                        onClick={() =>
                          setItems((all) =>
                            all.filter(
                              (i) =>
                                !(i.kind === kind && i.value === item.value),
                            ),
                          )
                        }
                      >
                        ×
                      </button>
                    </li>
                  ))}
                </ul>
              ) : null}
              <form className="flex gap-2" onSubmit={(e) => add(kind, e)}>
                <Input
                  aria-label={`Add to ${meta.label.toLowerCase()}`}
                  placeholder={meta.placeholder}
                  maxLength={300}
                  value={drafts[kind] ?? ""}
                  onChange={(e) =>
                    setDrafts((d) => ({ ...d, [kind]: e.target.value }))
                  }
                  className="max-w-md"
                />
                <Button type="submit" variant="outline" size="sm">
                  Add
                </Button>
              </form>
            </section>
          );
        })}
        <div className="flex items-center gap-3">
          <Button
            onClick={() =>
              update.mutate(
                { preferences: items },
                { onSuccess: (data) => setItems(asRules(data.preferences)) },
              )
            }
            disabled={!dirty || update.isPending}
          >
            {update.isPending ? "Saving…" : "Save rules"}
          </Button>
          {update.isSuccess && !dirty ? (
            <span className="text-sm text-muted-foreground">Saved.</span>
          ) : null}
        </div>
        {update.isError ? (
          <Alert tone="error">{errorMessage(update.error)}</Alert>
        ) : null}
      </CardContent>
    </Card>
  );
}

function Toggles({ profile }: { profile: DnaProfile }) {
  const update = useUpdateProfile();
  const toggles = [
    {
      id: "single-type",
      field: "single_content_type" as const,
      label: "I only write one kind of content",
      help: "Lets your profile become established without samples from two content types.",
    },
    {
      id: "past-positions",
      field: "use_past_positions" as const,
      label: "Use positions I have taken before",
      help: "Drafts may stay consistent with stances found in your samples. Off by default.",
    },
  ];
  return (
    <Card>
      <CardHeader>
        <CardTitle>Profile settings</CardTitle>
      </CardHeader>
      <CardContent className="grid gap-3">
        {toggles.map((t) => (
          <div key={t.id} className="flex items-start gap-3">
            <input
              id={t.id}
              type="checkbox"
              className="mt-1 h-4 w-4"
              checked={profile[t.field]}
              disabled={update.isPending}
              onChange={(e) => update.mutate({ [t.field]: e.target.checked })}
            />
            <div>
              <Label htmlFor={t.id}>{t.label}</Label>
              <p className="text-xs text-muted-foreground">{t.help}</p>
            </div>
          </div>
        ))}
        {update.isError ? (
          <Alert tone="error">{errorMessage(update.error)}</Alert>
        ) : null}
      </CardContent>
    </Card>
  );
}

interface TestResult {
  draft: string;
  applied: { key: string; statement: string; how: string }[];
  banned_phrase_violations: string[];
  version_number: number;
  profile_status: string;
  model: string;
}

function TestPanel({ profile }: { profile: DnaProfile }) {
  const options = useDnaOptions();
  const start = useStartTest();
  const [jobId, setJobId] = useState<string | null>(null);
  const job = useJob(jobId);
  const [topic, setTopic] = useState("");
  const [notes, setNotes] = useState("");
  const [contentType, setContentType] = useState("linkedin_post");
  const unavailable = options.data && !options.data.llm_configured;
  const noProfile = !profile.version || profile.status === "insufficient";
  const running = job.data ? JOB_ACTIVE.has(job.data.status) : Boolean(jobId);
  const result =
    job.data?.status === "succeeded"
      ? (job.data.result as unknown as TestResult)
      : null;

  function submit(event: FormEvent) {
    event.preventDefault();
    start.mutate(
      {
        topic: topic.trim(),
        notes: notes.trim() || null,
        content_type: contentType as "linkedin_post",
      },
      { onSuccess: (data) => setJobId(data.job_id) },
    );
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>Test your profile</CardTitle>
        <CardDescription>
          Write a short practice draft with your current profile and see which
          observations it used. Nothing is saved as a draft.
        </CardDescription>
      </CardHeader>
      <CardContent className="grid gap-3">
        {unavailable ? (
          <Alert tone="info">
            Text generation is not configured on this server, so testing is
            unavailable.
          </Alert>
        ) : null}
        {!unavailable && noProfile ? (
          <Alert tone="info">
            Analyse enough samples first to test your profile.
          </Alert>
        ) : null}
        <form className="grid gap-3" onSubmit={submit}>
          <div className="grid gap-3 sm:grid-cols-[2fr_1fr]">
            <div className="grid gap-1">
              <Label htmlFor="test-topic">Topic</Label>
              <Input
                id="test-topic"
                value={topic}
                minLength={3}
                maxLength={300}
                onChange={(e) => setTopic(e.target.value)}
                placeholder="Why most onboarding checklists fail"
              />
            </div>
            <div className="grid gap-1">
              <Label htmlFor="test-type">Content type</Label>
              <Select
                id="test-type"
                value={contentType}
                onChange={(e) => setContentType(e.target.value)}
              >
                {Object.entries(CONTENT_TYPE_LABELS).map(([value, label]) => (
                  <option key={value} value={value}>
                    {label}
                  </option>
                ))}
              </Select>
            </div>
          </div>
          <div className="grid gap-1">
            <Label htmlFor="test-notes">Notes (optional)</Label>
            <Textarea
              id="test-notes"
              rows={2}
              maxLength={1000}
              value={notes}
              onChange={(e) => setNotes(e.target.value)}
            />
          </div>
          <div>
            <Button
              type="submit"
              disabled={
                Boolean(unavailable) ||
                noProfile ||
                topic.trim().length < 3 ||
                start.isPending ||
                running
              }
            >
              {running ? "Writing…" : "Write a test draft"}
            </Button>
          </div>
        </form>
        {start.isError ? (
          <Alert tone="error">{errorMessage(start.error)}</Alert>
        ) : null}
        {running && job.data ? (
          <Alert tone="info" aria-live="polite">
            {job.data.message ?? "Working"} ({job.data.progress_pct}%)
          </Alert>
        ) : null}
        {job.data?.status === "failed" ? (
          <Alert tone="error">
            {job.data.error_message ?? "The test failed."}
          </Alert>
        ) : null}
        {result ? (
          <div className="grid gap-3">
            <div className="flex flex-wrap gap-2 text-xs">
              <Badge>Version {result.version_number}</Badge>
              <Badge>{result.profile_status}</Badge>
              <Badge>{result.model}</Badge>
              {result.banned_phrase_violations.length ? (
                <Badge tone="error">
                  Used banned: {result.banned_phrase_violations.join(", ")}
                </Badge>
              ) : (
                <Badge tone="success">No banned phrases</Badge>
              )}
            </div>
            <pre className="rounded-md border border-border p-3 text-sm whitespace-pre-wrap">
              {result.draft}
            </pre>
            {result.applied.length ? (
              <section>
                <h3 className="text-sm font-medium">What it applied</h3>
                <ul className="mt-1 grid gap-1 text-sm">
                  {result.applied.map((a) => (
                    <li key={a.key}>
                      <span className="font-medium">{a.statement}</span>
                      <span className="text-muted-foreground"> — {a.how}</span>
                    </li>
                  ))}
                </ul>
              </section>
            ) : null}
          </div>
        ) : null}
      </CardContent>
    </Card>
  );
}

function DataCard() {
  const remove = useDeleteAll();
  const [password, setPassword] = useState("");
  const [confirming, setConfirming] = useState(false);
  return (
    <Card>
      <CardHeader>
        <CardTitle>Your data</CardTitle>
        <CardDescription>
          Export everything, or delete your Writing DNA permanently.
        </CardDescription>
      </CardHeader>
      <CardContent className="grid gap-4">
        <div className="flex flex-wrap gap-2">
          <Button variant="outline" asChild>
            <a href={exportUrl("json")} download>
              Export as JSON
            </a>
          </Button>
          <Button variant="outline" asChild>
            <a href={exportUrl("markdown")} download>
              Export as Markdown
            </a>
          </Button>
        </div>
        {remove.isSuccess ? (
          <Alert tone="success">
            Your Writing DNA, samples, uploaded files and rules were deleted.
          </Alert>
        ) : confirming ? (
          <form
            className="grid max-w-md gap-2"
            onSubmit={(e) => {
              e.preventDefault();
              remove.mutate(password, { onSuccess: () => setPassword("") });
            }}
          >
            <Alert tone="warning">
              This deletes every sample, uploaded file, version, correction and
              rule. It cannot be undone. Resources in your library are not
              affected.
            </Alert>
            <Label htmlFor="delete-password">
              Enter your password to confirm
            </Label>
            <Input
              id="delete-password"
              type="password"
              autoComplete="current-password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
            <div className="flex gap-2">
              <Button
                type="submit"
                variant="destructive"
                disabled={!password || remove.isPending}
              >
                Delete permanently
              </Button>
              <Button
                type="button"
                variant="ghost"
                onClick={() => setConfirming(false)}
              >
                Cancel
              </Button>
            </div>
            {remove.isError ? (
              <Alert tone="error">{errorMessage(remove.error)}</Alert>
            ) : null}
          </form>
        ) : (
          <div>
            <Button variant="destructive" onClick={() => setConfirming(true)}>
              Delete my Writing DNA
            </Button>
          </div>
        )}
      </CardContent>
    </Card>
  );
}
