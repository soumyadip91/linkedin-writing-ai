"use client";

import { useMutation } from "@tanstack/react-query";
import { CheckCircle2, Circle } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState, type FormEvent } from "react";

import { UsageMeters } from "@/components/account/usage-meters";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { libraryHref, libraryStatusLabel, useDashboard, type Dashboard, type LibraryItem } from "@/lib/account";
import { api, unwrap } from "@/lib/api/client";
import { errorMessage } from "@/lib/api/errors";
import { useMe } from "@/lib/auth";
import { CONTENT_TYPE_LABELS, type ContentType } from "@/lib/content";
import { STATUS_COPY } from "@/lib/dna";

export default function DashboardPage() {
  const me = useMe();
  const dashboard = useDashboard();
  const resend = useMutation({
    mutationFn: (email: string) => unwrap(api.POST("/api/v1/auth/verify-email/resend", { body: { email } })),
  });

  if (!me.data) return null;
  const { email_verified, email } = me.data;
  const data = dashboard.data;

  return (
    <div className="grid gap-6">
      <div>
        <h1 className="text-2xl font-semibold">Welcome, {data?.display_name ?? me.data.profile.display_name}</h1>
        <p className="text-sm text-muted-foreground">Your writing, profile and research at a glance.</p>
      </div>

      {!email_verified ? (
        <Alert tone="warning" className="flex flex-wrap items-center justify-between gap-3">
          <span>Confirm your email address to start writing. We sent a link to {email}.</span>
          {resend.isSuccess ? (
            <span className="text-xs">{resend.data.message}</span>
          ) : (
            <Button size="sm" variant="outline" onClick={() => resend.mutate(email)} disabled={resend.isPending}>
              Send the link again
            </Button>
          )}
        </Alert>
      ) : null}
      {resend.isError ? <Alert tone="error">{errorMessage(resend.error)}</Alert> : null}

      {dashboard.isPending ? (
        <p role="status" className="text-sm text-muted-foreground">
          Loading your dashboard…
        </p>
      ) : null}
      {dashboard.isError ? (
        <Alert tone="error" className="flex flex-wrap items-center justify-between gap-3">
          <span>{errorMessage(dashboard.error)}</span>
          <Button size="sm" variant="outline" onClick={() => dashboard.refetch()}>
            Try again
          </Button>
        </Alert>
      ) : null}

      {data ? (
        <>
          {data.onboarding_complete ? null : <Onboarding data={data} />}
          <QuickStart disabled={!email_verified} />
          <div className="grid gap-6 md:grid-cols-2">
            <RecentList
              title="Recent drafts"
              empty="No drafts yet. Start one in the Studio."
              items={data.recent_drafts}
              moreHref="/library?type=draft"
            />
            <RecentList
              title="Recent research"
              empty="No research yet. Research a topic to collect verified claims."
              items={data.recent_research}
              moreHref="/library?type=research"
            />
          </div>
          <div className="grid gap-6 md:grid-cols-3">
            <DnaCard data={data} />
            <ResourcesCard data={data} />
            <LearningCard data={data} />
          </div>
          <Card>
            <CardHeader>
              <CardTitle>Usage</CardTitle>
              <CardDescription>This month, against your workspace limits.</CardDescription>
            </CardHeader>
            <CardContent>
              <UsageMeters usage={data.usage} />
            </CardContent>
          </Card>
        </>
      ) : null}
    </div>
  );
}

function Onboarding({ data }: { data: Dashboard }) {
  const done = data.onboarding.filter((s) => s.done).length;
  return (
    <Card>
      <CardHeader>
        <CardTitle>Get started</CardTitle>
        <CardDescription>
          {done} of {data.onboarding.length} steps done. Your Writing DNA learns only from writing you mark as your
          own.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <ol className="grid gap-2">
          {data.onboarding.map((step) => (
            <li key={step.key} className="flex items-center gap-3 text-sm">
              {step.done ? (
                <CheckCircle2 aria-hidden className="size-5 shrink-0 text-emerald-700" />
              ) : (
                <Circle aria-hidden className="size-5 shrink-0 text-muted-foreground" />
              )}
              {step.done ? (
                <span className="text-muted-foreground line-through">
                  {step.label}
                  <span className="sr-only"> (done)</span>
                </span>
              ) : (
                <Link href={step.href} className="text-primary hover:underline">
                  {step.label}
                </Link>
              )}
            </li>
          ))}
        </ol>
      </CardContent>
    </Card>
  );
}

function QuickStart({ disabled }: { disabled: boolean }) {
  const router = useRouter();
  const [topic, setTopic] = useState("");
  const onSubmit = (e: FormEvent) => {
    e.preventDefault();
    const value = topic.trim();
    if (value.length < 3) return;
    router.push(`/studio?topic=${encodeURIComponent(value)}`);
  };
  return (
    <Card>
      <CardHeader>
        <CardTitle>Write something</CardTitle>
        <CardDescription>Start a draft. You can set the format, mode and research on the next screen.</CardDescription>
      </CardHeader>
      <CardContent>
        <form onSubmit={onSubmit} className="flex flex-col gap-3 sm:flex-row sm:items-end">
          <div className="grid flex-1 gap-2">
            <Label htmlFor="quick-topic">Topic</Label>
            <Input
              id="quick-topic"
              value={topic}
              maxLength={500}
              onChange={(e) => setTopic(e.target.value)}
              placeholder="For example: why founders should post from their own account"
              disabled={disabled}
            />
          </div>
          <Button type="submit" disabled={disabled || topic.trim().length < 3}>
            Continue in Studio
          </Button>
        </form>
      </CardContent>
    </Card>
  );
}

function RecentList({
  title,
  empty,
  items,
  moreHref,
}: {
  title: string;
  empty: string;
  items: LibraryItem[];
  moreHref: string;
}) {
  return (
    <Card>
      <CardHeader className="flex-row items-center justify-between">
        <CardTitle>{title}</CardTitle>
        {items.length > 0 ? (
          <Link href={moreHref} className="text-sm text-primary hover:underline">
            See all<span className="sr-only"> {title.toLowerCase()}</span>
          </Link>
        ) : null}
      </CardHeader>
      <CardContent>
        {items.length === 0 ? <p className="text-sm text-muted-foreground">{empty}</p> : null}
        <ul className="divide-y divide-border">
          {items.map((item) => (
            <li key={item.id} className="flex items-center justify-between gap-3 py-2 text-sm">
              <Link href={libraryHref(item)} className="min-w-0 truncate text-primary hover:underline">
                {item.title}
              </Link>
              <span className="shrink-0 text-xs text-muted-foreground">
                {item.content_type ? `${CONTENT_TYPE_LABELS[item.content_type as ContentType] ?? item.content_type} · ` : ""}
                {libraryStatusLabel(item)}
              </span>
            </li>
          ))}
        </ul>
      </CardContent>
    </Card>
  );
}

function DnaCard({ data }: { data: Dashboard }) {
  const copy = STATUS_COPY[data.dna.status];
  return (
    <Card>
      <CardHeader>
        <CardTitle>Writing DNA</CardTitle>
        <CardDescription>{copy?.help}</CardDescription>
      </CardHeader>
      <CardContent className="grid gap-2 text-sm">
        <div>
          <Badge tone={copy?.tone ?? "neutral"}>{copy?.label ?? data.dna.status}</Badge>
          {data.dna.version_number ? (
            <span className="ml-2 text-muted-foreground">Version {data.dna.version_number}</span>
          ) : null}
        </div>
        <p>
          {data.dna.samples} {data.dna.samples === 1 ? "sample" : "samples"} · {data.dna.words.toLocaleString()} words
          of your own writing
        </p>
        <Link href={data.dna.samples < data.dna.min_samples ? "/dna/samples" : "/dna"} className="text-primary hover:underline">
          {data.dna.samples < data.dna.min_samples ? "Add samples" : "Open Writing DNA"}
        </Link>
      </CardContent>
    </Card>
  );
}

function ResourcesCard({ data }: { data: Dashboard }) {
  const r = data.resources;
  return (
    <Card>
      <CardHeader>
        <CardTitle>Resources</CardTitle>
        <CardDescription>Documents, pages and notes your drafts can cite.</CardDescription>
      </CardHeader>
      <CardContent className="grid gap-2 text-sm">
        <p>
          {r.total} total · {r.ready} ready
          {r.processing ? ` · ${r.processing} processing` : ""}
        </p>
        {r.failed ? <p className="text-destructive">{r.failed} could not be processed.</p> : null}
        <Link href="/resources" className="text-primary hover:underline">
          {r.total ? "Open resources" : "Add a resource"}
        </Link>
      </CardContent>
    </Card>
  );
}

function LearningCard({ data }: { data: Dashboard }) {
  return (
    <Card>
      <CardHeader>
        <CardTitle>Learning</CardTitle>
        <CardDescription>Patterns found in your edits. Nothing changes without your approval.</CardDescription>
      </CardHeader>
      <CardContent className="grid gap-2 text-sm">
        <p>
          {data.learning_pending
            ? `${data.learning_pending} ${data.learning_pending === 1 ? "proposal is" : "proposals are"} waiting for you.`
            : "No proposals waiting."}
        </p>
        <Link href="/dna/learning" className="text-primary hover:underline">
          Review proposals
        </Link>
      </CardContent>
    </Card>
  );
}
