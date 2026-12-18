"use client";

import { useState, type FormEvent } from "react";

import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { errorMessage } from "@/lib/api/errors";
import { useCreateDomain, useCreateSkill, useDomains } from "@/lib/mastery";

function slugify(text: string): string {
  return text
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 64);
}

export default function TaxonomyPage() {
  const domains = useDomains();
  if (domains.isPending) return <p className="text-sm text-muted-foreground">Loading…</p>;
  if (domains.isError) return <Alert tone="error">{errorMessage(domains.error)}</Alert>;
  return (
    <div className="grid gap-6">
      <div className="grid gap-4 md:grid-cols-2">
        <NewDomain />
        <NewSkill domains={domains.data.map((d) => ({ id: d.id, name: d.name }))} />
      </div>
      {domains.data.map((d) => (
        <Card key={d.id}>
          <CardHeader>
            <CardTitle>{d.name}</CardTitle>
            <CardDescription>{d.description}</CardDescription>
          </CardHeader>
          <CardContent>
            <ul className="grid gap-2 text-sm sm:grid-cols-2">
              {d.skills.map((s) => (
                <li key={s.id}>
                  <span className="font-medium">{s.name}</span>{" "}
                  <span className="text-muted-foreground">
                    · {s.approved_items} approved of {s.total_items ?? s.approved_items}
                  </span>
                  <p className="text-xs text-muted-foreground">{s.description}</p>
                </li>
              ))}
            </ul>
          </CardContent>
        </Card>
      ))}
    </div>
  );
}

function NewDomain() {
  const create = useCreateDomain();
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  function submit(e: FormEvent) {
    e.preventDefault();
    create.mutate(
      { name, slug: slugify(name), description, sort_order: 100 },
      { onSuccess: () => (setName(""), setDescription("")) },
    );
  }
  return (
    <Card>
      <CardHeader>
        <CardTitle>Add a domain</CardTitle>
      </CardHeader>
      <CardContent>
        <form onSubmit={submit} className="grid gap-3">
          <FormField id="domain-name" label="Name">
            <Input id="domain-name" value={name} onChange={(e) => setName(e.target.value)} />
          </FormField>
          <FormField id="domain-description" label="Description">
            <Input id="domain-description" value={description} onChange={(e) => setDescription(e.target.value)} />
          </FormField>
          {create.isError ? <Alert tone="error">{errorMessage(create.error)}</Alert> : null}
          <div>
            <Button type="submit" disabled={name.trim().length < 2 || create.isPending}>
              Add domain
            </Button>
          </div>
        </form>
      </CardContent>
    </Card>
  );
}

function NewSkill({ domains }: { domains: { id: string; name: string }[] }) {
  const create = useCreateSkill();
  const [domainId, setDomainId] = useState("");
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  function submit(e: FormEvent) {
    e.preventDefault();
    create.mutate(
      { domain_id: domainId, name, slug: slugify(name), description, sort_order: 100 },
      { onSuccess: () => (setName(""), setDescription("")) },
    );
  }
  return (
    <Card>
      <CardHeader>
        <CardTitle>Add a skill</CardTitle>
      </CardHeader>
      <CardContent>
        <form onSubmit={submit} className="grid gap-3">
          <FormField id="skill-domain" label="Domain">
            <Select id="skill-domain" value={domainId} onChange={(e) => setDomainId(e.target.value)}>
              <option value="">Choose a domain</option>
              {domains.map((d) => (
                <option key={d.id} value={d.id}>
                  {d.name}
                </option>
              ))}
            </Select>
          </FormField>
          <FormField id="skill-name" label="Name">
            <Input id="skill-name" value={name} onChange={(e) => setName(e.target.value)} />
          </FormField>
          <FormField id="skill-description" label="Description">
            <Input id="skill-description" value={description} onChange={(e) => setDescription(e.target.value)} />
          </FormField>
          {create.isError ? <Alert tone="error">{errorMessage(create.error)}</Alert> : null}
          <div>
            <Button type="submit" disabled={!domainId || name.trim().length < 2 || create.isPending}>
              Add skill
            </Button>
          </div>
        </form>
      </CardContent>
    </Card>
  );
}
