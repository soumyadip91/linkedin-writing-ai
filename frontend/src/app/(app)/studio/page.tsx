"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useState, type FormEvent } from "react";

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
import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import { errorMessage } from "@/lib/api/errors";
import {
  CONTENT_TYPE_LABELS,
  RUN_STATUS,
  formatUsd,
  isRunActive,
  useContentStatus,
  useCreateProject,
  useDeleteProject,
  useDrafts,
  useGenerate,
  useHistory,
  useModes,
  useProjects,
  useRecommendMode,
  type ContentStatus,
  type ContentType,
} from "@/lib/content";
import { useMe, type Me } from "@/lib/auth";
import { useResearchHistory } from "@/lib/research";

type ResearchChoice = "none" | "existing" | "new";

export default function StudioPage() {
  const status = useContentStatus();
  const me = useMe();
  return (
    <div className="grid gap-6">
      <div className="grid gap-1">
        <h1 className="text-2xl font-semibold">Writing Studio</h1>
        <p className="text-sm text-muted-foreground">
          Describe what you want to write. The draft draws on four separate
          sources: professional writing knowledge, your Writing DNA, your
          resources and verified research. Every source used is listed with
          the draft.
        </p>
      </div>
      {status.isError ? (
        <Alert tone="error">{errorMessage(status.error)}</Alert>
      ) : null}
      {status.isPending || me.isPending ? (
        <p role="status" className="text-sm text-muted-foreground">
          Loading the Studio…
        </p>
      ) : null}
      {status.data && me.data ? (
        <Suspense>
          <RequestForm status={status.data} me={me.data} />
        </Suspense>
      ) : null}
      <RecentDrafts />
      <Projects />
      <RunHistory />
    </div>
  );
}

function RequestForm({ status, me }: { status: ContentStatus; me: Me }) {
  const router = useRouter();
  const params = useSearchParams();
  // Writing defaults from Settings pre-fill the form; a topic can arrive from the dashboard's quick start.
  const defaults = me.profile;
  const modes = useModes();
  const projects = useProjects();
  const research = useResearchHistory();
  const generate = useGenerate();
  const recommend = useRecommendMode();

  const [topic, setTopic] = useState(() => (params.get("topic") ?? "").slice(0, 500));
  const [contentType, setContentType] = useState<ContentType>(
    () => defaults.default_content_type ?? "linkedin_post",
  );
  const [mode, setMode] = useState(() => defaults.default_mode ?? "");
  const [audience, setAudience] = useState(() => defaults.default_audience ?? "");
  const [objective, setObjective] = useState("");
  const [tone, setTone] = useState("");
  const [notes, setNotes] = useState("");
  const [projectId, setProjectId] = useState("");
  const [researchChoice, setResearchChoice] = useState<ResearchChoice>("none");
  const [sessionId, setSessionId] = useState("");
  const [depth, setDepth] = useState<"quick" | "standard" | "deep">("standard");
  const [anglesFirst, setAnglesFirst] = useState(false);

  const completedResearch = (research.data ?? []).filter(
    (s) => s.status === "completed",
  );
  const estimate = status.estimates[contentType];
  const atLimit =
    status.runs_this_month >= status.monthly_limit ||
    status.active_runs >= status.active_limit;
  const canSubmit =
    topic.trim().length >= 3 &&
    !generate.isPending &&
    !atLimit &&
    (researchChoice !== "existing" || sessionId !== "");

  function askRecommendation() {
    recommend.mutate(
      {
        topic: topic.trim(),
        content_type: contentType,
        objective: objective || null,
        audience: audience || null,
        notes: notes || null,
      },
      { onSuccess: (r) => setMode(r.mode) },
    );
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    generate.mutate(
      {
        topic: topic.trim(),
        content_type: contentType,
        mode: mode || null,
        project_id: projectId || null,
        audience: audience || null,
        objective: objective || null,
        tone: tone || null,
        notes: notes || null,
        angles_first: anglesFirst,
        max_refinement_cycles: 2,
        resource_ids: [],
        research:
          researchChoice === "existing"
            ? { enabled: false, session_id: sessionId, depth: "standard" }
            : researchChoice === "new"
              ? { enabled: true, depth }
              : { enabled: false, depth: "standard" },
      },
      { onSuccess: (out) => router.push(`/studio/runs/${out.run.id}`) },
    );
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>New draft</CardTitle>
        <CardDescription>
          {status.runs_this_month} of {status.monthly_limit} drafts this month ·{" "}
          {status.active_runs} of {status.active_limit} running now
        </CardDescription>
      </CardHeader>
      <CardContent>
        {!status.available ? (
          <Alert tone="warning">
            Drafting is not available on this server:{" "}
            {status.missing.join(" and ")} not configured. An administrator
            needs to add the key before drafts can be written.
          </Alert>
        ) : (
          <form className="grid gap-4" onSubmit={submit}>
            <FormField
              id="topic"
              label="What do you want to write about?"
              hint="For example: Why most B2B onboarding emails fail, and what we changed."
            >
              <Textarea
                id="topic"
                rows={2}
                value={topic}
                onChange={(e) => setTopic(e.target.value)}
                minLength={3}
                maxLength={500}
                required
              />
            </FormField>
            <div className="grid gap-4 sm:grid-cols-2">
              <FormField id="content-type" label="Format">
                <Select
                  id="content-type"
                  value={contentType}
                  onChange={(e) =>
                    setContentType(e.target.value as ContentType)
                  }
                >
                  {Object.entries(CONTENT_TYPE_LABELS).map(([v, l]) => (
                    <option key={v} value={v}>
                      {l}
                    </option>
                  ))}
                </Select>
              </FormField>
              <FormField
                id="mode"
                label="Writing mode"
                hint="Leave on automatic to let the request decide."
              >
                <div className="flex gap-2">
                  <Select
                    id="mode"
                    value={mode}
                    onChange={(e) => setMode(e.target.value)}
                  >
                    <option value="">Automatic</option>
                    {(modes.data ?? []).map((m) => (
                      <option key={m.slug} value={m.slug}>
                        {m.name}
                      </option>
                    ))}
                  </Select>
                  <Button
                    type="button"
                    variant="outline"
                    onClick={askRecommendation}
                    disabled={recommend.isPending || topic.trim().length < 3}
                  >
                    {recommend.isPending ? "Thinking…" : "Recommend"}
                  </Button>
                </div>
              </FormField>
            </div>
            {recommend.data ? (
              <Alert tone="info">
                Recommended: <strong>{recommend.data.name}</strong>.{" "}
                {recommend.data.rationale}
                {recommend.data.source === "heuristic"
                  ? " (suggested from keywords; the AI recommendation was unavailable)"
                  : ""}
              </Alert>
            ) : null}
            {recommend.isError ? (
              <Alert tone="error">{errorMessage(recommend.error)}</Alert>
            ) : null}
            {mode && modes.data ? (
              <p className="text-sm text-muted-foreground">
                {modes.data.find((m) => m.slug === mode)?.purpose}
              </p>
            ) : null}
            <div className="grid gap-4 sm:grid-cols-3">
              <FormField id="audience" label="Audience (optional)">
                <Input
                  id="audience"
                  value={audience}
                  maxLength={300}
                  onChange={(e) => setAudience(e.target.value)}
                />
              </FormField>
              <FormField id="objective" label="Objective (optional)">
                <Input
                  id="objective"
                  value={objective}
                  maxLength={500}
                  onChange={(e) => setObjective(e.target.value)}
                />
              </FormField>
              <FormField id="tone" label="Tone (optional)">
                <Input
                  id="tone"
                  value={tone}
                  maxLength={120}
                  onChange={(e) => setTone(e.target.value)}
                />
              </FormField>
            </div>
            <FormField
              id="notes"
              label="Notes (optional)"
              hint="Points to include, a story to tell, things to avoid."
            >
              <Textarea
                id="notes"
                rows={3}
                value={notes}
                maxLength={4000}
                onChange={(e) => setNotes(e.target.value)}
              />
            </FormField>
            <div className="grid gap-4 sm:grid-cols-2">
              <FormField id="project" label="Project (optional)">
                <Select
                  id="project"
                  value={projectId}
                  onChange={(e) => setProjectId(e.target.value)}
                >
                  <option value="">No project</option>
                  {(projects.data ?? []).map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.title}
                    </option>
                  ))}
                </Select>
              </FormField>
              <FormField
                id="research"
                label="Research"
                hint={
                  status.research_available
                    ? "Verified claims are cited in the draft."
                    : "New research is not configured on this server."
                }
              >
                <Select
                  id="research"
                  value={researchChoice}
                  onChange={(e) =>
                    setResearchChoice(e.target.value as ResearchChoice)
                  }
                >
                  <option value="none">No research</option>
                  <option
                    value="existing"
                    disabled={completedResearch.length === 0}
                  >
                    Use completed research
                  </option>
                  <option value="new" disabled={!status.research_available}>
                    Research first, then write
                  </option>
                </Select>
              </FormField>
            </div>
            {researchChoice === "existing" ? (
              <FormField id="session" label="Research session">
                <Select
                  id="session"
                  value={sessionId}
                  onChange={(e) => setSessionId(e.target.value)}
                  required
                >
                  <option value="">Choose…</option>
                  {completedResearch.map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.topic}
                    </option>
                  ))}
                </Select>
              </FormField>
            ) : null}
            {researchChoice === "new" ? (
              <FormField id="depth" label="Research depth">
                <Select
                  id="depth"
                  value={depth}
                  onChange={(e) =>
                    setDepth(e.target.value as "quick" | "standard" | "deep")
                  }
                >
                  <option value="quick">Quick</option>
                  <option value="standard">Standard</option>
                  <option value="deep">Deep</option>
                </Select>
              </FormField>
            ) : null}
            <label className="flex items-center gap-2 text-sm">
              <input
                type="checkbox"
                checked={anglesFirst}
                onChange={(e) => setAnglesFirst(e.target.checked)}
              />
              Let me choose the angle before the draft is written
            </label>
            {estimate ? (
              <p className="text-sm text-muted-foreground">
                Estimated cost about {formatUsd(estimate.typical_usd)}, at most{" "}
                {formatUsd(estimate.max_usd)}
                {researchChoice === "new" ? ", plus the research run" : ""}.
              </p>
            ) : null}
            {atLimit ? (
              <Alert tone="warning">
                You have reached the drafting limit. Wait for a running draft
                to finish or for next month.
              </Alert>
            ) : null}
            {generate.isError ? (
              <Alert tone="error">{errorMessage(generate.error)}</Alert>
            ) : null}
            <div>
              <Button type="submit" disabled={!canSubmit}>
                {generate.isPending ? "Starting…" : "Write draft"}
              </Button>
            </div>
          </form>
        )}
      </CardContent>
    </Card>
  );
}

function RecentDrafts() {
  const drafts = useDrafts();
  return (
    <Card>
      <CardHeader>
        <CardTitle>Drafts</CardTitle>
      </CardHeader>
      <CardContent>
        {drafts.isPending ? (
          <p className="text-sm text-muted-foreground">Loading…</p>
        ) : drafts.isError ? (
          <Alert tone="error">{errorMessage(drafts.error)}</Alert>
        ) : drafts.data.length === 0 ? (
          <p className="text-sm text-muted-foreground">No drafts yet.</p>
        ) : (
          <ul className="divide-y divide-border">
            {drafts.data.map((d) => (
              <li
                key={d.id}
                className="flex flex-wrap items-center justify-between gap-2 py-3"
              >
                <div className="grid gap-0.5">
                  <Link
                    href={`/studio/drafts/${d.id}`}
                    className="font-medium text-primary hover:underline"
                  >
                    {d.title}
                  </Link>
                  <span className="text-xs text-muted-foreground">
                    {CONTENT_TYPE_LABELS[d.content_type as ContentType] ??
                      d.content_type}{" "}
                    · {d.word_count} words · {d.version_count} version
                    {d.version_count === 1 ? "" : "s"} · updated{" "}
                    {new Date(d.updated_at).toLocaleString()}
                  </span>
                </div>
                <Badge tone={d.status === "final" ? "success" : "neutral"}>
                  {d.status === "final" ? "Final" : "Draft"}
                </Badge>
              </li>
            ))}
          </ul>
        )}
      </CardContent>
    </Card>
  );
}

function Projects() {
  const projects = useProjects();
  const create = useCreateProject();
  const remove = useDeleteProject();
  const [title, setTitle] = useState("");

  function submit(event: FormEvent) {
    event.preventDefault();
    create.mutate(
      { title: title.trim(), content_type: "linkedin_post" },
      { onSuccess: () => setTitle("") },
    );
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>Projects</CardTitle>
        <CardDescription>
          Group drafts, and limit resources to the projects they belong to.
        </CardDescription>
      </CardHeader>
      <CardContent className="grid gap-4">
        <form className="flex gap-2" onSubmit={submit}>
          <Input
            aria-label="Project title"
            placeholder="New project title"
            value={title}
            maxLength={200}
            onChange={(e) => setTitle(e.target.value)}
          />
          <Button
            type="submit"
            variant="outline"
            disabled={!title.trim() || create.isPending}
          >
            Add
          </Button>
        </form>
        {create.isError ? (
          <Alert tone="error">{errorMessage(create.error)}</Alert>
        ) : null}
        {remove.isError ? (
          <Alert tone="error">{errorMessage(remove.error)}</Alert>
        ) : null}
        {projects.data?.length ? (
          <ul className="divide-y divide-border">
            {projects.data.map((p) => (
              <li
                key={p.id}
                className="flex items-center justify-between gap-2 py-2"
              >
                <span className="text-sm">
                  {p.title}{" "}
                  <span className="text-muted-foreground">
                    · {p.draft_count} draft{p.draft_count === 1 ? "" : "s"}
                  </span>
                </span>
                <Button
                  size="sm"
                  variant="ghost"
                  disabled={remove.isPending}
                  onClick={() => remove.mutate(p.id)}
                >
                  Delete
                </Button>
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-sm text-muted-foreground">No projects yet.</p>
        )}
      </CardContent>
    </Card>
  );
}

function RunHistory() {
  const history = useHistory();
  if (!history.data?.length) return null;
  return (
    <Card>
      <CardHeader>
        <CardTitle>Generation history</CardTitle>
      </CardHeader>
      <CardContent>
        <ul className="divide-y divide-border">
          {history.data.map((r) => {
            const s = RUN_STATUS[r.status] ?? {
              label: r.status,
              tone: "neutral" as const,
            };
            return (
              <li
                key={r.id}
                className="flex flex-wrap items-center justify-between gap-2 py-3"
              >
                <div className="grid gap-0.5">
                  <Link
                    href={`/studio/runs/${r.id}`}
                    className="font-medium text-primary hover:underline"
                  >
                    {r.topic}
                  </Link>
                  <span className="text-xs text-muted-foreground">
                    {new Date(r.created_at).toLocaleString()} ·{" "}
                    {r.mode ?? "automatic mode"} · {formatUsd(r.cost_usd)}
                  </span>
                </div>
                <Badge tone={s.tone}>
                  {s.label}
                  {isRunActive(r.status) && r.current_step
                    ? ` · ${r.current_step}`
                    : ""}
                </Badge>
              </li>
            );
          })}
        </ul>
      </CardContent>
    </Card>
  );
}
