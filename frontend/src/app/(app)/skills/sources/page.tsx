"use client";

import { useState, type FormEvent } from "react";

import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import { errorMessage } from "@/lib/api/errors";
import { RIGHTS_LABELS, useDeleteSource, useSaveSource, useSources, type SourceIn } from "@/lib/mastery";

const NEEDS_LICENCE = new Set<SourceIn["rights"]>(["licensed", "cc_by", "cc_by_sa"]);

export default function SourcesPage() {
  const sources = useSources();
  const remove = useDeleteSource();
  return (
    <div className="grid gap-6">
      <Alert tone="info">
        Only original writing may enter the knowledge base without a source. Anything adapted from a book, article or
        course must cite a source registered here with evidence that we have the right to use it.
      </Alert>
      <SourceForm />
      {remove.isError ? <Alert tone="error">{errorMessage(remove.error)}</Alert> : null}
      <Card>
        <CardHeader>
          <CardTitle>Registered sources</CardTitle>
        </CardHeader>
        <CardContent>
          {sources.data?.length ? (
            <ul className="divide-y divide-border text-sm">
              {sources.data.map((s) => (
                <li key={s.id} className="flex flex-wrap items-start justify-between gap-2 py-3">
                  <div className="grid gap-1">
                    <span className="font-medium">
                      {s.title} <Badge>{RIGHTS_LABELS[s.rights]}</Badge>
                    </span>
                    <span className="text-muted-foreground">{[s.author, s.publisher].filter(Boolean).join(" · ")}</span>
                    <span className="text-xs text-muted-foreground">Evidence: {s.rights_evidence}</span>
                    <span className="text-xs text-muted-foreground">
                      Cited by {s.used_by} {s.used_by === 1 ? "version" : "versions"}
                    </span>
                  </div>
                  <Button
                    variant="outline"
                    size="sm"
                    disabled={s.used_by > 0 || remove.isPending}
                    title={s.used_by > 0 ? "Sources that are cited cannot be deleted." : undefined}
                    onClick={() => remove.mutate(s.id)}
                  >
                    Delete
                  </Button>
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-sm text-muted-foreground">No sources yet. The seed corpus is original writing.</p>
          )}
        </CardContent>
      </Card>
    </div>
  );
}

function SourceForm() {
  const save = useSaveSource();
  const [form, setForm] = useState<SourceIn>({ title: "", rights: "owned", rights_evidence: "" });
  const set = <K extends keyof SourceIn>(k: K, v: SourceIn[K]) => setForm((f) => ({ ...f, [k]: v }));
  function submit(e: FormEvent) {
    e.preventDefault();
    save.mutate(
      {
        body: {
          ...form,
          author: form.author || null,
          publisher: form.publisher || null,
          source_url: form.source_url || null,
          license_url: form.license_url || null,
          notes: form.notes || null,
        },
      },
      { onSuccess: () => setForm({ title: "", rights: "owned", rights_evidence: "" }) },
    );
  }
  return (
    <Card>
      <CardHeader>
        <CardTitle>Register a source</CardTitle>
        <CardDescription>Record who owns it and why we may use it.</CardDescription>
      </CardHeader>
      <CardContent>
        <form onSubmit={submit} className="grid gap-3 sm:grid-cols-2">
          <FormField id="src-title" label="Title">
            <Input id="src-title" value={form.title} onChange={(e) => set("title", e.target.value)} />
          </FormField>
          <FormField id="src-author" label="Author">
            <Input id="src-author" value={form.author ?? ""} onChange={(e) => set("author", e.target.value)} />
          </FormField>
          <FormField id="src-rights" label="Rights">
            <Select id="src-rights" value={form.rights} onChange={(e) => set("rights", e.target.value as SourceIn["rights"])}>
              {Object.entries(RIGHTS_LABELS).map(([k, label]) => (
                <option key={k} value={k}>
                  {label}
                </option>
              ))}
            </Select>
          </FormField>
          <FormField id="src-url" label="Source URL">
            <Input id="src-url" type="url" value={form.source_url ?? ""} onChange={(e) => set("source_url", e.target.value)} />
          </FormField>
          {NEEDS_LICENCE.has(form.rights) ? (
            <FormField id="src-licence" label="Licence URL">
              <Input
                id="src-licence"
                type="url"
                value={form.license_url ?? ""}
                onChange={(e) => set("license_url", e.target.value)}
              />
            </FormField>
          ) : null}
          <div className="sm:col-span-2">
            <FormField
              id="src-evidence"
              label="Rights evidence"
              hint="For example the contract reference, or where the licence notice appears."
            >
              <Textarea
                id="src-evidence"
                rows={2}
                value={form.rights_evidence}
                onChange={(e) => set("rights_evidence", e.target.value)}
              />
            </FormField>
          </div>
          {save.isError ? <Alert tone="error" className="sm:col-span-2">{errorMessage(save.error)}</Alert> : null}
          <div>
            <Button
              type="submit"
              disabled={form.title.trim().length < 2 || form.rights_evidence.trim().length < 10 || save.isPending}
            >
              Register source
            </Button>
          </div>
        </form>
      </CardContent>
    </Card>
  );
}
