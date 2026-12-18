"use client";

import { useState, type FormEvent, type ReactNode } from "react";

import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import { ApiError, errorMessage } from "@/lib/api/errors";
import { CONTENT_TYPE_LABELS } from "@/lib/dna";
import {
  SOURCE_TYPE_FOR_RIGHTS,
  SOURCE_TYPE_LABELS,
  linesToList,
  listToLines,
  useModes,
  useSources,
  type ItemUpdate,
  type KnowledgeVersion,
  type SourceType,
} from "@/lib/mastery";

export type VersionValues = Omit<ItemUpdate, "priority" | "skill_id">;

type ContentType = NonNullable<VersionValues["applicable_content_types"]>[number];

export function emptyVersion(): VersionValues {
  return {
    title: "",
    principle: "",
    explanation: "",
    application: "",
    examples: [],
    limitations: "",
    source_type: "original",
    knowledge_resource_id: null,
    applicable_modes: [],
    applicable_content_types: [],
    change_note: null,
  };
}

export function versionValues(v: KnowledgeVersion): VersionValues {
  return {
    title: v.title,
    principle: v.principle,
    explanation: v.explanation,
    application: v.application,
    examples: v.examples,
    limitations: v.limitations,
    source_type: v.source_type as SourceType,
    knowledge_resource_id: v.knowledge_resource_id,
    applicable_modes: v.applicable_modes,
    applicable_content_types: v.applicable_content_types as ContentType[],
    change_note: null,
  };
}

/** The content of a knowledge version: principle, explanation, application, examples, limits and its source. */
export function VersionForm({
  initial,
  submitLabel,
  pending,
  error,
  onSubmit,
  before,
}: {
  initial: VersionValues;
  submitLabel: string;
  pending: boolean;
  error: unknown;
  onSubmit: (values: VersionValues) => void;
  before?: ReactNode;
}) {
  const [v, setV] = useState<VersionValues>(initial);
  const [examples, setExamples] = useState(listToLines(initial.examples));
  const sources = useSources();
  const modes = useModes();
  const fieldErrors = error instanceof ApiError ? error.errors : [];
  const fieldError = (name: string) => fieldErrors.find((e) => e.field.endsWith(name))?.message;

  const set = <K extends keyof VersionValues>(key: K, value: VersionValues[K]) =>
    setV((prev) => ({ ...prev, [key]: value }));

  function chooseSource(id: string) {
    const source = sources.data?.find((s) => s.id === id);
    setV((prev) => ({
      ...prev,
      knowledge_resource_id: id || null,
      source_type: source ? SOURCE_TYPE_FOR_RIGHTS[source.rights] : "original",
    }));
  }

  function toggle<T extends string>(list: T[] | undefined, value: T): T[] {
    const current = list ?? [];
    return current.includes(value) ? current.filter((x) => x !== value) : [...current, value];
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    onSubmit({ ...v, examples: linesToList(examples) });
  }

  return (
    <form onSubmit={submit} className="grid gap-4" noValidate>
      {before}
      <FormField id="title" label="Title" error={fieldError("title")}>
        <Input id="title" value={v.title} maxLength={200} onChange={(e) => set("title", e.target.value)} required />
      </FormField>
      <FormField id="principle" label="Principle" hint="One sentence a writer can act on." error={fieldError("principle")}>
        <Textarea id="principle" rows={2} value={v.principle} onChange={(e) => set("principle", e.target.value)} />
      </FormField>
      <FormField id="explanation" label="Why it works" error={fieldError("explanation")}>
        <Textarea id="explanation" rows={3} value={v.explanation} onChange={(e) => set("explanation", e.target.value)} />
      </FormField>
      <FormField id="application" label="How to apply it" error={fieldError("application")}>
        <Textarea id="application" rows={3} value={v.application} onChange={(e) => set("application", e.target.value)} />
      </FormField>
      <FormField id="examples" label="Examples" hint="One per line. Write original examples only.">
        <Textarea id="examples" rows={3} value={examples} onChange={(e) => setExamples(e.target.value)} />
      </FormField>
      <FormField id="limitations" label="Limitations" hint="When the principle does not apply.">
        <Textarea id="limitations" rows={2} value={v.limitations ?? ""} onChange={(e) => set("limitations", e.target.value)} />
      </FormField>
      <div className="grid gap-4 sm:grid-cols-2">
        <FormField
          id="source"
          label="Source"
          hint="Original writing needs no source. Anything else must cite a registered source with its rights."
        >
          <Select id="source" value={v.knowledge_resource_id ?? ""} onChange={(e) => chooseSource(e.target.value)}>
            <option value="">None (original writing)</option>
            {sources.data?.map((s) => (
              <option key={s.id} value={s.id}>
                {s.title}
              </option>
            ))}
          </Select>
        </FormField>
        <FormField id="source-type" label="Source type">
          <Input id="source-type" value={SOURCE_TYPE_LABELS[(v.source_type ?? "original") as SourceType]} readOnly />
        </FormField>
      </div>
      <fieldset className="grid gap-2">
        <legend className="text-sm font-medium">Writing modes</legend>
        <p className="text-xs text-muted-foreground">Leave all unticked to apply to every mode.</p>
        <div className="flex flex-wrap gap-x-4 gap-y-2">
          {modes.data?.map((m) => (
            <label key={m.slug} className="flex items-center gap-2 text-sm">
              <input
                type="checkbox"
                checked={(v.applicable_modes ?? []).includes(m.slug)}
                onChange={() => set("applicable_modes", toggle(v.applicable_modes, m.slug))}
              />
              {m.name}
            </label>
          ))}
        </div>
      </fieldset>
      <fieldset className="grid gap-2">
        <legend className="text-sm font-medium">Content types</legend>
        <p className="text-xs text-muted-foreground">Leave all unticked to apply to every content type.</p>
        <div className="flex flex-wrap gap-x-4 gap-y-2">
          {(Object.keys(CONTENT_TYPE_LABELS) as ContentType[]).map((ct) => (
            <label key={ct} className="flex items-center gap-2 text-sm">
              <input
                type="checkbox"
                checked={(v.applicable_content_types ?? []).includes(ct)}
                onChange={() => set("applicable_content_types", toggle(v.applicable_content_types, ct))}
              />
              {CONTENT_TYPE_LABELS[ct]}
            </label>
          ))}
        </div>
      </fieldset>
      <FormField id="change-note" label="Change note" hint="What changed and why, for the reviewer.">
        <Input
          id="change-note"
          value={v.change_note ?? ""}
          maxLength={1000}
          onChange={(e) => set("change_note", e.target.value || null)}
        />
      </FormField>
      {error ? <Alert tone="error">{errorMessage(error)}</Alert> : null}
      <div>
        <Button type="submit" disabled={pending}>
          {pending ? "Saving…" : submitLabel}
        </Button>
      </div>
    </form>
  );
}
