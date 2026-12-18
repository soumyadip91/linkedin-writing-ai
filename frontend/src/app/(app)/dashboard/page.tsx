"use client";

import { useMutation, useQuery } from "@tanstack/react-query";

import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { api, unwrap } from "@/lib/api/client";
import { errorMessage } from "@/lib/api/errors";
import { useMe } from "@/lib/auth";

export default function DashboardPage() {
  const me = useMe();
  const jobs = useQuery({ queryKey: ["jobs"], queryFn: () => unwrap(api.GET("/api/v1/jobs")) });
  const resend = useMutation({
    mutationFn: (email: string) => unwrap(api.POST("/api/v1/auth/verify-email/resend", { body: { email } })),
  });

  if (!me.data) return null;
  const { profile, email_verified, email } = me.data;

  return (
    <div className="grid gap-6">
      <div>
        <h1 className="text-2xl font-semibold">Welcome, {profile.display_name}</h1>
        <p className="text-sm text-muted-foreground">Your workspace is ready.</p>
      </div>

      {!email_verified ? (
        <Alert tone="warning" className="flex flex-wrap items-center justify-between gap-3">
          <span>Confirm your email address to secure your account. We sent a link to {email}.</span>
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

      <Card>
        <CardHeader>
          <CardTitle>What you can do today</CardTitle>
          <CardDescription>
            Your account, workspace and resource library are ready. Writing features (your writing profile, research
            and drafting) arrive in the next releases and will appear in the navigation when they are ready.
          </CardDescription>
        </CardHeader>
        <CardContent className="text-sm">
          <ul className="list-disc space-y-1 pl-5">
            <li>
              Build your resource library: upload documents, import web pages and write notes, then decide how each
              may be used.
            </li>
            <li>Update your name, headline, industry and time zone in Settings.</li>
            <li>Choose whether your content may be used to improve the product (off by default).</li>
            <li>Review where you are signed in and sign out other devices.</li>
          </ul>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Background tasks</CardTitle>
          <CardDescription>Long-running work such as imports and analysis will be listed here.</CardDescription>
        </CardHeader>
        <CardContent>
          {jobs.isPending ? <p className="text-sm text-muted-foreground">Loading…</p> : null}
          {jobs.isError ? <Alert tone="error">{errorMessage(jobs.error)}</Alert> : null}
          {jobs.data && jobs.data.length === 0 ? <p className="text-sm text-muted-foreground">No tasks yet.</p> : null}
          {jobs.data && jobs.data.length > 0 ? (
            <ul className="divide-y divide-border text-sm">
              {jobs.data.map((job) => (
                <li key={job.id} className="flex justify-between py-2">
                  <span>{job.type}</span>
                  <span className="text-muted-foreground">
                    {job.status} · {job.progress_pct}%
                  </span>
                </li>
              ))}
            </ul>
          ) : null}
        </CardContent>
      </Card>
    </div>
  );
}
