"use client";

import Link from "next/link";

import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { errorMessage } from "@/lib/api/errors";
import { LEARNING_STATUS, useDecideLearning, useLearningEvents, type LearningEvent } from "@/lib/content";

const KIND_LABELS: Record<string, string> = {
  banned_phrase: "Phrase to avoid",
  formatting_rule: "Formatting rule",
  preference: "Preference",
  content_rule: "Content rule",
};

export default function LearningPage() {
  const events = useLearningEvents();
  const decide = useDecideLearning();
  if (events.isPending) return <p className="text-sm text-muted-foreground">Loading…</p>;
  if (events.isError) return <Alert tone="error">{errorMessage(events.error)}</Alert>;
  const open = events.data.filter((e) => e.status === "proposed");
  const decided = events.data.filter((e) => e.status !== "proposed");

  return (
    <div className="grid gap-6">
      <Card>
        <CardHeader>
          <CardTitle className="text-base">Suggested from your edits</CardTitle>
          <CardDescription>
            When you make the same change to several AI drafts, such as deleting a phrase or every emoji, it is
            suggested here as a rule. Nothing changes until you approve it. Approving adds the rule to your
            preferences and saves a new Writing DNA version; rejecting means it will not be suggested again.
          </CardDescription>
        </CardHeader>
        <CardContent className="grid gap-3">
          {decide.isError ? <Alert tone="error">{errorMessage(decide.error)}</Alert> : null}
          {open.length ? (
            <ul className="grid gap-3">
              {open.map((e) => (
                <li key={e.id} className="grid gap-2 rounded-md border border-border p-4">
                  <Proposal event={e} />
                  <div className="flex gap-2">
                    <Button
                      size="sm"
                      disabled={decide.isPending}
                      onClick={() => decide.mutate({ id: e.id, approve: true })}
                    >
                      Approve
                    </Button>
                    <Button
                      size="sm"
                      variant="outline"
                      disabled={decide.isPending}
                      onClick={() => decide.mutate({ id: e.id, approve: false })}
                    >
                      Reject
                    </Button>
                  </div>
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-sm text-muted-foreground">
              No suggestions right now. They appear after you edit several AI drafts in the same way.
            </p>
          )}
        </CardContent>
      </Card>

      {decided.length ? (
        <Card>
          <CardHeader>
            <CardTitle className="text-base">Decided</CardTitle>
            <CardDescription>
              Approved rules are listed with your preferences under{" "}
              <Link href="/dna/settings" className="underline">
                Rules, test and data
              </Link>
              , where you can remove them at any time.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <ul className="divide-y divide-border">
              {decided.map((e) => (
                <li key={e.id} className="grid gap-1 py-3">
                  <Proposal event={e} />
                  {e.decided_at ? (
                    <p className="text-xs text-muted-foreground">
                      Decided {new Date(e.decided_at).toLocaleString()}
                      {e.resulting_dna_version_id ? (
                        <>
                          {" · "}
                          <Link href="/dna/versions" className="underline">
                            new Writing DNA version
                          </Link>
                        </>
                      ) : null}
                    </p>
                  ) : null}
                </li>
              ))}
            </ul>
          </CardContent>
        </Card>
      ) : null}
    </div>
  );
}

function Proposal({ event }: { event: LearningEvent }) {
  const pref = (event.payload.preference ?? {}) as { kind?: string; value?: string };
  const status = LEARNING_STATUS[event.status] ?? { label: event.status, tone: "neutral" as const };
  return (
    <div className="grid gap-1 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium">{event.title}</span>
        <Badge tone={status.tone}>{status.label}</Badge>
        {pref.kind ? <Badge tone="neutral">{KIND_LABELS[pref.kind] ?? pref.kind}</Badge> : null}
      </div>
      <p className="text-muted-foreground">{event.description}</p>
    </div>
  );
}
