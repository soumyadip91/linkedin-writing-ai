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
import {
  linesToList,
  listToLines,
  structuresToText,
  textToStructures,
  useDomains,
  useModes,
  useUpdateMode,
  useUpdateRubric,
  type CriterionIn,
  type Domain,
  type Mode,
} from "@/lib/mastery";

export default function ModesPage() {
  const modes = useModes();
  const domains = useDomains();
  const [slug, setSlug] = useState<string | null>(null);
  if (modes.isPending || domains.isPending) return <p className="text-sm text-muted-foreground">Loading…</p>;
  if (modes.isError) return <Alert tone="error">{errorMessage(modes.error)}</Alert>;
  if (domains.isError) return <Alert tone="error">{errorMessage(domains.error)}</Alert>;
  const mode = modes.data.find((m) => m.slug === (slug ?? modes.data[0]?.slug));
  return (
    <div className="grid gap-6">
      <FormField id="mode-pick" label="Writing mode">
        <Select id="mode-pick" value={mode?.slug ?? ""} onChange={(e) => setSlug(e.target.value)} className="max-w-sm">
          {modes.data.map((m) => (
            <option key={m.slug} value={m.slug}>
              {m.name}
              {m.active ? "" : " (inactive)"}
            </option>
          ))}
        </Select>
      </FormField>
      {mode ? (
        <>
          {/* Keyed by mode only: after a save the form already holds what was saved, and its message stays. */}
          <ModeEditor key={mode.slug} mode={mode} domains={domains.data} />
          <RubricEditor key={mode.rubric.id} mode={mode} />
        </>
      ) : null}
    </div>
  );
}

function ModeEditor({ mode, domains }: { mode: Mode; domains: Domain[] }) {
  const save = useUpdateMode(mode.slug);
  const [name, setName] = useState(mode.name);
  const [purpose, setPurpose] = useState(mode.purpose);
  const [audience, setAudience] = useState(mode.audience_guidance);
  const [objectives, setObjectives] = useState(listToLines(mode.objectives));
  const [techniques, setTechniques] = useState(listToLines(mode.techniques));
  const [editorial, setEditorial] = useState(listToLines(mode.editorial_requirements));
  const [structures, setStructures] = useState(structuresToText(mode.structures));
  const [active, setActive] = useState(mode.active);
  const [skills, setSkills] = useState<Record<string, "required" | "optional">>(
    Object.fromEntries(mode.skills.map((s) => [s.skill_id, s.required ? "required" : "optional"])),
  );
  const [localError, setLocalError] = useState<string | null>(null);

  function submit(e: FormEvent) {
    e.preventDefault();
    const parsed = textToStructures(structures);
    if (parsed.error) return setLocalError(parsed.error);
    setLocalError(null);
    save.mutate({
      name,
      purpose,
      audience_guidance: audience,
      objectives: linesToList(objectives),
      techniques: linesToList(techniques),
      editorial_requirements: linesToList(editorial),
      structures: parsed.structures,
      output_format: mode.output_format as Record<string, Record<string, number>>,
      active,
      required_skill_ids: Object.keys(skills).filter((k) => skills[k] === "required"),
      optional_skill_ids: Object.keys(skills).filter((k) => skills[k] === "optional"),
    });
  }

  function setSkill(id: string, value: string) {
    setSkills((prev) => {
      const next = { ...prev };
      if (value === "required" || value === "optional") next[id] = value;
      else delete next[id];
      return next;
    });
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>
          {mode.name} <Badge>version {mode.version}</Badge>
        </CardTitle>
        <CardDescription>
          Saving creates the next version; who changed what is kept in the audit log. Required skills always contribute
          their top knowledge to a draft in this mode.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <form onSubmit={submit} className="grid gap-4">
          <div className="grid gap-4 sm:grid-cols-2">
            <FormField id="m-name" label="Name">
              <Input id="m-name" value={name} onChange={(e) => setName(e.target.value)} />
            </FormField>
            <label className="flex items-center gap-2 self-end text-sm">
              <input type="checkbox" checked={active} onChange={(e) => setActive(e.target.checked)} />
              Available to writers
            </label>
          </div>
          <FormField id="m-purpose" label="Purpose">
            <Textarea id="m-purpose" rows={2} value={purpose} onChange={(e) => setPurpose(e.target.value)} />
          </FormField>
          <FormField id="m-audience" label="Audience">
            <Textarea id="m-audience" rows={2} value={audience} onChange={(e) => setAudience(e.target.value)} />
          </FormField>
          <div className="grid gap-4 md:grid-cols-3">
            <FormField id="m-objectives" label="Objectives" hint="One per line.">
              <Textarea id="m-objectives" rows={5} value={objectives} onChange={(e) => setObjectives(e.target.value)} />
            </FormField>
            <FormField id="m-techniques" label="Techniques" hint="One per line.">
              <Textarea id="m-techniques" rows={5} value={techniques} onChange={(e) => setTechniques(e.target.value)} />
            </FormField>
            <FormField id="m-editorial" label="Editorial requirements" hint="One per line.">
              <Textarea id="m-editorial" rows={5} value={editorial} onChange={(e) => setEditorial(e.target.value)} />
            </FormField>
          </div>
          <FormField id="m-structures" label="Structures" hint='One per line: "Name: step > step > step".'>
            <Textarea id="m-structures" rows={3} value={structures} onChange={(e) => setStructures(e.target.value)} />
          </FormField>
          <details className="rounded-md border border-border p-3">
            <summary className="cursor-pointer text-sm font-medium">
              Skills ({Object.values(skills).filter((v) => v === "required").length} required,{" "}
              {Object.values(skills).filter((v) => v === "optional").length} optional)
            </summary>
            <div className="mt-3 grid gap-4 md:grid-cols-2">
              {domains.map((d) => (
                <fieldset key={d.id} className="grid gap-1">
                  <legend className="text-sm font-medium">{d.name}</legend>
                  {d.skills.map((s) => (
                    <label key={s.id} className="flex items-center justify-between gap-2 text-sm">
                      <span>{s.name}</span>
                      <Select
                        aria-label={`${s.name} in ${mode.name}`}
                        className="h-8 w-32"
                        value={skills[s.id] ?? ""}
                        onChange={(e) => setSkill(s.id, e.target.value)}
                      >
                        <option value="">Not used</option>
                        <option value="required">Required</option>
                        <option value="optional">Optional</option>
                      </Select>
                    </label>
                  ))}
                </fieldset>
              ))}
            </div>
          </details>
          {localError ? <Alert tone="error">{localError}</Alert> : null}
          {save.isError ? <Alert tone="error">{errorMessage(save.error)}</Alert> : null}
          {save.isSuccess ? <Alert tone="success">Saved as version {save.data.version}.</Alert> : null}
          <div>
            <Button type="submit" disabled={save.isPending}>
              {save.isPending ? "Saving…" : "Save mode"}
            </Button>
          </div>
        </form>
      </CardContent>
    </Card>
  );
}

function RubricEditor({ mode }: { mode: Mode }) {
  const save = useUpdateRubric(mode.rubric.id);
  const [name, setName] = useState(mode.rubric.name);
  const [criteria, setCriteria] = useState<CriterionIn[]>(
    mode.rubric.criteria.map(({ key, name: n, description, guidance, blocking }) => ({
      key,
      name: n,
      description,
      guidance,
      blocking,
    })),
  );
  const patch = (i: number, p: Partial<CriterionIn>) =>
    setCriteria((list) => list.map((c, j) => (j === i ? { ...c, ...p } : c)));

  return (
    <Card>
      <CardHeader>
        <CardTitle>
          {mode.rubric.name} <Badge>version {mode.rubric.version}</Badge>
        </CardTitle>
        <CardDescription>
          The Writing Critic grades drafts in this mode against these criteria: pass, needs work or fail. A blocking
          criterion that fails stops a draft from being presented as finished.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <form
          className="grid gap-4"
          onSubmit={(e) => {
            e.preventDefault();
            save.mutate({ name, description: mode.rubric.description, criteria });
          }}
        >
          <FormField id="r-name" label="Rubric name">
            <Input id="r-name" value={name} onChange={(e) => setName(e.target.value)} />
          </FormField>
          {criteria.map((c, i) => (
            <fieldset key={i} className="grid gap-2 rounded-md border border-border p-3">
              <legend className="px-1 text-sm font-medium">Criterion {i + 1}</legend>
              <div className="grid gap-2 sm:grid-cols-3">
                <Input aria-label="Key" value={c.key} onChange={(e) => patch(i, { key: e.target.value })} />
                <Input aria-label="Name" value={c.name} onChange={(e) => patch(i, { name: e.target.value })} />
                <label className="flex items-center gap-2 text-sm">
                  <input type="checkbox" checked={c.blocking ?? false} onChange={(e) => patch(i, { blocking: e.target.checked })} />
                  Blocking
                </label>
              </div>
              <Textarea
                aria-label="Description"
                rows={2}
                value={c.description}
                onChange={(e) => patch(i, { description: e.target.value })}
              />
              <Textarea
                aria-label="Grading guidance"
                rows={2}
                placeholder="When to grade needs work or fail"
                value={c.guidance ?? ""}
                onChange={(e) => patch(i, { guidance: e.target.value })}
              />
              <div>
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  disabled={criteria.length <= 1}
                  onClick={() => setCriteria((list) => list.filter((_, j) => j !== i))}
                >
                  Remove criterion
                </Button>
              </div>
            </fieldset>
          ))}
          {save.isError ? <Alert tone="error">{errorMessage(save.error)}</Alert> : null}
          {save.isSuccess ? <Alert tone="success">Saved as version {save.data.version}.</Alert> : null}
          <div className="flex gap-2">
            <Button
              type="button"
              variant="outline"
              onClick={() =>
                setCriteria((list) => [...list, { key: "", name: "", description: "", guidance: "", blocking: false }])
              }
            >
              Add criterion
            </Button>
            <Button type="submit" disabled={save.isPending}>
              {save.isPending ? "Saving…" : "Save rubric"}
            </Button>
          </div>
        </form>
      </CardContent>
    </Card>
  );
}
