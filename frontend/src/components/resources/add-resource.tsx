"use client";

import { useState, type FormEvent } from "react";

import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { errorMessage } from "@/lib/api/errors";
import { checkFile, splitTags, useCreateNote, useImportUrl, useResourceOptions, useUpload } from "@/lib/resources";
import { cn } from "@/lib/utils";

import { ClassificationPicker } from "./classification-picker";

type Mode = "file" | "url" | "note";

const MODES: { key: Mode; label: string }[] = [
  { key: "file", label: "Upload a file" },
  { key: "url", label: "Import a web page" },
  { key: "note", label: "Write a note" },
];

export function AddResource({ onCreated }: { onCreated: (id: string) => void }) {
  const options = useResourceOptions();
  const upload = useUpload();
  const importUrl = useImportUrl();
  const createNote = useCreateNote();

  const [mode, setMode] = useState<Mode>("file");
  const [file, setFile] = useState<File | null>(null);
  const [url, setUrl] = useState("");
  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");
  const [tags, setTags] = useState("");
  const [classifications, setClassifications] = useState<string[]>([]);
  const [localError, setLocalError] = useState<string | null>(null);

  const pending = upload.isPending || importUrl.isPending || createNote.isPending;
  const serverError = upload.error ?? importUrl.error ?? createNote.error;

  function reset() {
    setFile(null);
    setUrl("");
    setTitle("");
    setBody("");
    setTags("");
    setClassifications([]);
    upload.reset();
    importUrl.reset();
    createNote.reset();
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    setLocalError(null);
    const fields = {
      title: title.trim() || undefined,
      tags: splitTags(tags),
      usage_classifications: classifications.length ? classifications : undefined,
    };
    try {
      if (mode === "file") {
        if (!file) return setLocalError("Choose a file to upload.");
        const check = checkFile(file, options.data?.upload_max_bytes ?? 25 * 1024 * 1024, options.data?.accepted_extensions ?? [".pdf", ".docx", ".txt", ".md", ".markdown"]);
        if (!check.ok) return setLocalError(check.message ?? "This file cannot be uploaded.");
        const created = await upload.mutateAsync({ file, fields });
        reset();
        onCreated(created.resource.id);
      } else if (mode === "url") {
        if (!/^https?:\/\//i.test(url.trim())) return setLocalError("Enter a full web address starting with https://");
        const created = await importUrl.mutateAsync({ url: url.trim(), fields });
        reset();
        onCreated(created.resource.id);
      } else {
        if (!title.trim()) return setLocalError("Give the note a title.");
        if (body.trim().length < 20) return setLocalError("A note needs at least 20 characters of text.");
        const created = await createNote.mutateAsync({ title: title.trim(), body, fields });
        reset();
        onCreated(created.resource.id);
      }
    } catch {
      // Shown from the mutation's error state.
    }
  }

  return (
    <form onSubmit={submit} className="grid gap-4" noValidate>
      <div role="tablist" aria-label="How to add a resource" className="flex flex-wrap gap-2">
        {MODES.map((m) => (
          <button
            key={m.key}
            type="button"
            role="tab"
            aria-selected={mode === m.key}
            onClick={() => {
              setMode(m.key);
              setLocalError(null);
            }}
            className={cn(
              "rounded-md border border-border px-3 py-1.5 text-sm",
              mode === m.key ? "bg-primary text-primary-foreground" : "bg-background hover:bg-muted",
            )}
          >
            {m.label}
          </button>
        ))}
      </div>

      {mode === "file" ? (
        <FormField
          id="resource-file"
          label="File"
          hint={`PDF, Word (.docx), text or Markdown, up to ${Math.round((options.data?.upload_max_bytes ?? 26214400) / 1048576)} MB. Scanned PDFs without selectable text are not supported yet.`}
        >
          <Input
            id="resource-file"
            type="file"
            accept={(options.data?.accepted_extensions ?? [".pdf", ".docx", ".txt", ".md"]).join(",")}
            onChange={(e) => setFile(e.target.files?.[0] ?? null)}
          />
        </FormField>
      ) : null}

      {mode === "url" ? (
        <FormField
          id="resource-url"
          label="Web address"
          hint="Public pages only. Pages behind a login or paywall, and sites that disallow automated access, cannot be imported."
        >
          <Input
            id="resource-url"
            type="url"
            inputMode="url"
            placeholder="https://"
            value={url}
            onChange={(e) => setUrl(e.target.value)}
          />
        </FormField>
      ) : null}

      <FormField
        id="resource-title"
        label={mode === "note" ? "Title" : "Title (optional)"}
        hint={mode === "note" ? undefined : "Leave empty to use the title found in the document."}
      >
        <Input id="resource-title" value={title} maxLength={300} onChange={(e) => setTitle(e.target.value)} />
      </FormField>

      {mode === "note" ? (
        <FormField id="resource-body" label="Note" hint="Markdown headings (#, ##) help structure long notes.">
          <Textarea id="resource-body" rows={8} value={body} onChange={(e) => setBody(e.target.value)} />
        </FormField>
      ) : null}

      <FormField id="resource-tags" label="Tags (optional)" hint="Separate tags with commas.">
        <Input id="resource-tags" value={tags} onChange={(e) => setTags(e.target.value)} />
      </FormField>

      <details className="rounded-md border border-border p-3">
        <summary className="cursor-pointer text-sm font-medium">Usage (optional)</summary>
        <p className="mt-2 text-xs text-muted-foreground">
          If you skip this, the resource is treated as general reference: it is used only when you select it
          explicitly. You can change this at any time.
        </p>
        <div className="mt-3">
          <ClassificationPicker idPrefix="new" value={classifications} onChange={setClassifications} />
        </div>
      </details>

      {localError ? <Alert tone="error">{localError}</Alert> : null}
      {!localError && serverError ? <Alert tone="error">{errorMessage(serverError)}</Alert> : null}

      <div>
        <Button type="submit" disabled={pending}>
          {pending ? "Adding…" : "Add to library"}
        </Button>
      </div>
    </form>
  );
}
