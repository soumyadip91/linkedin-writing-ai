"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";

import { VersionForm, emptyVersion } from "@/components/skills/version-form";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { KIND_LABELS, useCreateItem, useDomains, type Kind } from "@/lib/mastery";

export default function NewItemPage() {
  const router = useRouter();
  const domains = useDomains();
  const create = useCreateItem();
  const [skillId, setSkillId] = useState("");
  const [slug, setSlug] = useState("");
  const [kind, setKind] = useState<Kind>("principle");
  const [priority, setPriority] = useState(3);
  const domainSlug = domains.data?.find((d) => d.skills.some((s) => s.id === skillId))?.slug;

  return (
    <Card>
      <CardHeader>
        <CardTitle>New knowledge item</CardTitle>
        <CardDescription>
          It starts as a draft. Submit it for review when it is ready; it is used for writing only after approval and
          publication.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <VersionForm
          initial={emptyVersion()}
          submitLabel="Create draft"
          pending={create.isPending}
          error={create.error}
          onSubmit={(values) =>
            create.mutate(
              { ...values, skill_id: skillId, slug, kind, priority },
              { onSuccess: (item) => router.push(`/skills/items/${item.id}`) },
            )
          }
          before={
            <div className="grid gap-4 sm:grid-cols-2">
              <FormField id="skill" label="Skill">
                <Select id="skill" value={skillId} onChange={(e) => setSkillId(e.target.value)} required>
                  <option value="">Choose a skill</option>
                  {domains.data?.map((d) => (
                    <optgroup key={d.id} label={d.name}>
                      {d.skills.map((s) => (
                        <option key={s.id} value={s.id}>
                          {s.name}
                        </option>
                      ))}
                    </optgroup>
                  ))}
                </Select>
              </FormField>
              <FormField
                id="slug"
                label="Key"
                hint={`A stable identifier, for example ${domainSlug ?? "copywriting"}.one-idea-per-post.`}
              >
                <Input id="slug" value={slug} onChange={(e) => setSlug(e.target.value.toLowerCase())} required />
              </FormField>
              <FormField id="kind" label="Kind">
                <Select id="kind" value={kind} onChange={(e) => setKind(e.target.value as Kind)}>
                  {Object.entries(KIND_LABELS).map(([k, label]) => (
                    <option key={k} value={k}>
                      {label}
                    </option>
                  ))}
                </Select>
              </FormField>
              <FormField id="priority" label="Priority" hint="5 is applied first when a mode requires the skill.">
                <Select id="priority" value={priority} onChange={(e) => setPriority(Number(e.target.value))}>
                  {[5, 4, 3, 2, 1].map((p) => (
                    <option key={p} value={p}>
                      {p}
                    </option>
                  ))}
                </Select>
              </FormField>
            </div>
          }
        />
      </CardContent>
    </Card>
  );
}
