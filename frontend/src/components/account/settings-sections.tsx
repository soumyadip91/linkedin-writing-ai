"use client";

import { useQuery } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";

import { UsageMeters } from "@/components/account/usage-meters";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import {
  EXPORT_STATUS,
  exportDownloadUrl,
  formatBytes,
  useDeleteAccount,
  useExports,
  useRequestExport,
  useUpdateProfile,
  useUsage,
} from "@/lib/account";
import { api, unwrap, type Schemas } from "@/lib/api/client";
import { errorMessage } from "@/lib/api/errors";
import { CONTENT_TYPE_LABELS, useModes, type ContentType } from "@/lib/content";

// --------------------------------------------------------------------------------------------- defaults

export function WritingDefaultsSection() {
  const profile = useQuery({ queryKey: ["profile"], queryFn: () => unwrap(api.GET("/api/v1/account/profile")) });
  return (
    <Card>
      <CardHeader>
        <CardTitle>Writing defaults</CardTitle>
        <CardDescription>Pre-fill the Studio with the format, mode and audience you use most.</CardDescription>
      </CardHeader>
      <CardContent>
        {profile.isPending ? <p className="text-sm text-muted-foreground">Loading…</p> : null}
        {profile.isError ? <Alert tone="error">{errorMessage(profile.error)}</Alert> : null}
        {profile.data ? <DefaultsForm initial={profile.data} /> : null}
      </CardContent>
    </Card>
  );
}

function DefaultsForm({ initial }: { initial: Schemas["ProfileOut"] }) {
  const modes = useModes();
  const update = useUpdateProfile();
  const [contentType, setContentType] = useState(initial.default_content_type ?? "");
  const [mode, setMode] = useState(initial.default_mode ?? "");
  const [audience, setAudience] = useState(initial.default_audience ?? "");
  const [saved, setSaved] = useState(false);

  const onSubmit = (e: FormEvent) => {
    e.preventDefault();
    setSaved(false);
    update.mutate(
      {
        default_content_type: (contentType || null) as ContentType | null,
        default_mode: mode || null,
        default_audience: audience.trim() || null,
      },
      { onSuccess: () => setSaved(true) },
    );
  };

  return (
    <form onSubmit={onSubmit} className="grid gap-4">
      <div className="grid gap-4 sm:grid-cols-2">
        <FormField id="default-content-type" label="Format">
          <Select id="default-content-type" value={contentType} onChange={(e) => setContentType(e.target.value)}>
            <option value="">No default (LinkedIn post)</option>
            {(Object.keys(CONTENT_TYPE_LABELS) as ContentType[]).map((t) => (
              <option key={t} value={t}>
                {CONTENT_TYPE_LABELS[t]}
              </option>
            ))}
          </Select>
        </FormField>
        <FormField id="default-mode" label="Writing mode">
          <Select id="default-mode" value={mode} onChange={(e) => setMode(e.target.value)} disabled={modes.isPending}>
            <option value="">Choose automatically</option>
            {(modes.data ?? []).map((m) => (
              <option key={m.slug} value={m.slug}>
                {m.name}
              </option>
            ))}
          </Select>
        </FormField>
      </div>
      <FormField id="default-audience" label="Audience" hint="For example: founders of B2B software companies">
        <Input id="default-audience" value={audience} maxLength={300} onChange={(e) => setAudience(e.target.value)} />
      </FormField>
      {modes.isError ? <Alert tone="error">{errorMessage(modes.error)}</Alert> : null}
      {update.isError ? <Alert tone="error">{errorMessage(update.error)}</Alert> : null}
      {saved ? <Alert tone="success">Writing defaults saved.</Alert> : null}
      <div>
        <Button type="submit" disabled={update.isPending}>
          {update.isPending ? "Saving…" : "Save defaults"}
        </Button>
      </div>
    </form>
  );
}

// ------------------------------------------------------------------------------------------------ usage

export function UsageSection() {
  const usage = useUsage();
  return (
    <Card>
      <CardHeader>
        <CardTitle>Usage</CardTitle>
        <CardDescription>What your workspace has used this month, and the limits of your plan.</CardDescription>
      </CardHeader>
      <CardContent>
        {usage.isPending ? <p className="text-sm text-muted-foreground">Loading…</p> : null}
        {usage.isError ? <Alert tone="error">{errorMessage(usage.error)}</Alert> : null}
        {usage.data ? <UsageMeters usage={usage.data} /> : null}
      </CardContent>
    </Card>
  );
}

// ----------------------------------------------------------------------------------------------- export

export function ExportSection({ emailVerified }: { emailVerified: boolean }) {
  const exports = useExports();
  const request = useRequestExport();
  const busy = exports.data?.some((e) => e.status === "queued" || e.status === "running") ?? false;
  return (
    <Card>
      <CardHeader>
        <CardTitle>Export your data</CardTitle>
        <CardDescription>
          A ZIP file with everything in your account: drafts and every version, Writing DNA samples and profile,
          resources and the files you uploaded, research, feedback and history. It stays available for 7 days.
        </CardDescription>
      </CardHeader>
      <CardContent className="grid gap-4">
        <div>
          <Button onClick={() => request.mutate()} disabled={request.isPending || busy || !emailVerified}>
            {busy ? "Preparing your export…" : "Request an export"}
          </Button>
          {!emailVerified ? (
            <p className="mt-2 text-xs text-muted-foreground">Confirm your email address to export your data.</p>
          ) : null}
        </div>
        {request.isError ? <Alert tone="error">{errorMessage(request.error)}</Alert> : null}
        {exports.isError ? <Alert tone="error">{errorMessage(exports.error)}</Alert> : null}
        {exports.data && exports.data.length > 0 ? (
          <ul className="divide-y divide-border text-sm" aria-live="polite">
            {exports.data.map((e) => {
              const status = EXPORT_STATUS[e.status];
              return (
                <li key={e.id} className="flex flex-wrap items-center justify-between gap-3 py-2">
                  <span className="flex items-center gap-2">
                    <Badge tone={status.tone}>{status.label}</Badge>
                    <span>Requested {new Date(e.created_at).toLocaleString()}</span>
                  </span>
                  {e.status === "ready" ? (
                    <span className="flex items-center gap-3">
                      <span className="text-xs text-muted-foreground">
                        {e.size_bytes ? formatBytes(e.size_bytes) : ""}
                        {e.expires_at ? ` · until ${new Date(e.expires_at).toLocaleDateString()}` : ""}
                      </span>
                      <Button asChild size="sm" variant="outline">
                        <a href={exportDownloadUrl(e.id)} download>
                          Download
                        </a>
                      </Button>
                    </span>
                  ) : null}
                  {e.status === "failed" && e.error_message ? (
                    <span className="text-xs text-destructive">{e.error_message}</span>
                  ) : null}
                </li>
              );
            })}
          </ul>
        ) : null}
      </CardContent>
    </Card>
  );
}

// --------------------------------------------------------------------------------------------- deletion

export function DeleteAccountSection() {
  const remove = useDeleteAccount();
  const [open, setOpen] = useState(false);
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const ready = password.length > 0 && confirm === "DELETE";

  const onSubmit = (e: FormEvent) => {
    e.preventDefault();
    if (ready) remove.mutate(password);
  };

  return (
    <Card className="border-destructive/40">
      <CardHeader>
        <CardTitle>Delete your account</CardTitle>
        <CardDescription>
          Deletes your account and everything in it: drafts, Writing DNA, resources, research and files. You are
          signed out everywhere at once and the data is erased within 24 hours. This cannot be undone. Export your
          data first if you want a copy.
        </CardDescription>
      </CardHeader>
      <CardContent>
        {open ? (
          <form onSubmit={onSubmit} className="grid max-w-md gap-4">
            <FormField id="delete-password" label="Your password">
              <Input
                id="delete-password"
                type="password"
                autoComplete="current-password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
              />
            </FormField>
            <FormField id="delete-confirm" label="Type DELETE to confirm">
              <Input
                id="delete-confirm"
                value={confirm}
                autoComplete="off"
                onChange={(e) => setConfirm(e.target.value)}
              />
            </FormField>
            {remove.isError ? <Alert tone="error">{errorMessage(remove.error)}</Alert> : null}
            <div className="flex flex-wrap gap-2">
              <Button type="submit" variant="destructive" disabled={!ready || remove.isPending}>
                {remove.isPending ? "Deleting…" : "Delete my account"}
              </Button>
              <Button
                type="button"
                variant="outline"
                onClick={() => {
                  setOpen(false);
                  setPassword("");
                  setConfirm("");
                  remove.reset();
                }}
              >
                Cancel
              </Button>
            </div>
          </form>
        ) : (
          <Button variant="outline" className="text-destructive" onClick={() => setOpen(true)}>
            Delete account…
          </Button>
        )}
      </CardContent>
    </Card>
  );
}
