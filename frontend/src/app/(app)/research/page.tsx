"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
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
import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import { errorMessage } from "@/lib/api/errors";
import {
  RECENCY_OPTIONS,
  SESSION_STATUS_LABELS,
  isActive,
  parseQuestions,
  sessionTone,
  useResearchHistory,
  useResearchStatus,
  useStartResearch,
  type Depth,
  type ResearchStatus,
} from "@/lib/research";

export default function ResearchStudioPage() {
  const status = useResearchStatus();
  return (
    <div className="grid gap-6">
      <div className="grid gap-1">
        <h1 className="text-2xl font-semibold">Research Studio</h1>
        <p className="text-sm text-muted-foreground">
          Search the web, read the sources and get a brief where every claim
          links to a stored source and a verified quote. Claims whose quotes
          cannot be found are labelled unverified.
        </p>
      </div>
      {status.isError ? (
        <Alert tone="error">{errorMessage(status.error)}</Alert>
      ) : null}
      {status.data ? <StartForm status={status.data} /> : null}
      <History />
    </div>
  );
}

function StartForm({ status }: { status: ResearchStatus }) {
  const router = useRouter();
  const start = useStartResearch();
  const [topic, setTopic] = useState("");
  const [questions, setQuestions] = useState("");
  const [depth, setDepth] = useState<Depth>("standard");
  const [recency, setRecency] = useState("");
  const atLimit =
    status.runs_this_month >= status.monthly_limit ||
    status.active_runs >= status.active_limit;

  function submit(event: FormEvent) {
    event.preventDefault();
    start.mutate(
      {
        topic: topic.trim(),
        questions: parseQuestions(questions),
        depth,
        recency_days: recency ? Number(recency) : null,
      },
      { onSuccess: (session) => router.push(`/research/${session.id}`) },
    );
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>New research</CardTitle>
        <CardDescription>
          {status.runs_this_month} of {status.monthly_limit} runs used this
          month · {status.active_runs} of {status.active_limit} running now
        </CardDescription>
      </CardHeader>
      <CardContent>
        {!status.available ? (
          <Alert tone="warning">
            Research is not available on this server:{" "}
            {status.missing.join(" and ")} not configured. An administrator
            needs to add the keys before research can run.
          </Alert>
        ) : (
          <form className="grid gap-4" onSubmit={submit}>
            <FormField
              id="topic"
              label="Topic"
              hint="What should the research cover? For example: How B2B buyers use LinkedIn content."
            >
              <Input
                id="topic"
                value={topic}
                onChange={(e) => setTopic(e.target.value)}
                minLength={3}
                maxLength={500}
                required
              />
            </FormField>
            <FormField
              id="questions"
              label="Questions (optional)"
              hint="One per line, up to five."
            >
              <Textarea
                id="questions"
                rows={3}
                value={questions}
                onChange={(e) => setQuestions(e.target.value)}
              />
            </FormField>
            <div className="grid gap-4 sm:grid-cols-2">
              <FormField id="depth" label="Depth">
                <Select
                  id="depth"
                  value={depth}
                  onChange={(e) => setDepth(e.target.value as Depth)}
                >
                  {status.depths.map((d) => (
                    <option key={d.value} value={d.value}>
                      {d.label}
                    </option>
                  ))}
                </Select>
              </FormField>
              <FormField id="recency" label="Date window">
                <Select
                  id="recency"
                  value={recency}
                  onChange={(e) => setRecency(e.target.value)}
                >
                  {RECENCY_OPTIONS.map((o) => (
                    <option key={o.value} value={o.value}>
                      {o.label}
                    </option>
                  ))}
                </Select>
              </FormField>
            </div>
            {start.isError ? (
              <Alert tone="error">{errorMessage(start.error)}</Alert>
            ) : null}
            <div>
              <Button
                type="submit"
                disabled={start.isPending || atLimit || topic.trim().length < 3}
              >
                {start.isPending ? "Starting…" : "Start research"}
              </Button>
            </div>
          </form>
        )}
      </CardContent>
    </Card>
  );
}

function History() {
  const history = useResearchHistory();
  return (
    <Card>
      <CardHeader>
        <CardTitle>History</CardTitle>
      </CardHeader>
      <CardContent>
        {history.isPending ? (
          <p className="text-sm text-muted-foreground">Loading…</p>
        ) : history.isError ? (
          <Alert tone="error">{errorMessage(history.error)}</Alert>
        ) : history.data.length === 0 ? (
          <p className="text-sm text-muted-foreground">
            No research yet. Start one above.
          </p>
        ) : (
          <ul className="divide-y divide-border">
            {history.data.map((s) => {
              const claims = (s.stats?.claims as number | undefined) ?? null;
              const sources =
                (s.stats?.sources_fetched as number | undefined) ?? null;
              return (
                <li
                  key={s.id}
                  className="flex flex-wrap items-center justify-between gap-2 py-3"
                >
                  <div className="grid gap-0.5">
                    <Link
                      href={`/research/${s.id}`}
                      className="font-medium text-primary hover:underline"
                    >
                      {s.topic}
                    </Link>
                    <span className="text-xs text-muted-foreground">
                      {new Date(s.created_at).toLocaleString()} · {s.depth}
                      {sources !== null ? ` · ${sources} sources` : ""}
                      {claims !== null ? ` · ${claims} claims` : ""}
                    </span>
                  </div>
                  <Badge tone={sessionTone(s.status)}>
                    {SESSION_STATUS_LABELS[s.status] ?? s.status}
                    {isActive(s.status) && s.progress_pct !== null
                      ? ` · ${s.progress_pct}%`
                      : ""}
                  </Badge>
                </li>
              );
            })}
          </ul>
        )}
      </CardContent>
    </Card>
  );
}
