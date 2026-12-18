"use client";

import { useState } from "react";

import { ObservationCard } from "@/components/dna/observation-card";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Label } from "@/components/ui/label";
import { Select } from "@/components/ui/select";
import { errorMessage } from "@/lib/api/errors";
import {
  STATUS_COPY,
  useCompare,
  useVersion,
  useVersions,
  type CompareOut,
} from "@/lib/dna";

const TRIGGER_LABELS: Record<string, string> = {
  initial: "First analysis",
  reanalysis: "Analysed again",
  manual: "Analysed again",
  learning: "Learned from your edits (approved)",
};

export default function DnaVersionsPage() {
  const versions = useVersions();
  const [viewing, setViewing] = useState<string | null>(null);
  const [a, setA] = useState<string>("");
  const [b, setB] = useState<string>("");

  if (versions.isPending)
    return <p className="text-sm text-muted-foreground">Loading…</p>;
  if (versions.isError)
    return <Alert tone="error">{errorMessage(versions.error)}</Alert>;
  const list = versions.data;
  if (!list.length) {
    return (
      <p className="text-sm text-muted-foreground">
        No versions yet. Each analysis creates a new, permanent version.
      </p>
    );
  }

  return (
    <div className="grid gap-6">
      <Card>
        <CardHeader>
          <CardTitle>Versions</CardTitle>
          <CardDescription>
            Every analysis is saved as a version that never changes. Your
            corrections live separately and apply to whichever version is
            current.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <ul className="divide-y divide-border">
            {list.map((v) => (
              <li
                key={v.id}
                className="flex flex-wrap items-center justify-between gap-2 py-2 text-sm"
              >
                <span>
                  <span className="font-medium">
                    Version {v.version_number}
                  </span>{" "}
                  <span className="text-muted-foreground">
                    · {new Date(v.created_at).toLocaleString()} ·{" "}
                    {TRIGGER_LABELS[v.trigger] ?? v.trigger} · {v.sample_count}{" "}
                    samples · {v.observation_count} observations
                    {v.llm === "not_configured"
                      ? " · measured only (AI not configured)"
                      : ""}
                  </span>
                </span>
                <span className="flex items-center gap-2">
                  <Badge tone={STATUS_COPY[v.status]?.tone ?? "neutral"}>
                    {STATUS_COPY[v.status]?.label ?? v.status}
                  </Badge>
                  <Button
                    size="sm"
                    variant="ghost"
                    aria-expanded={viewing === v.id}
                    onClick={() => setViewing(viewing === v.id ? null : v.id)}
                  >
                    {viewing === v.id ? "Hide" : "View"}
                  </Button>
                </span>
              </li>
            ))}
          </ul>
        </CardContent>
      </Card>

      {viewing ? <VersionView id={viewing} /> : null}

      {list.length > 1 ? (
        <Card>
          <CardHeader>
            <CardTitle>Compare versions</CardTitle>
            <CardDescription>
              See what changed between two analyses.
            </CardDescription>
          </CardHeader>
          <CardContent className="grid gap-3">
            <div className="grid gap-3 sm:grid-cols-2">
              {[
                { id: "compare-a", label: "From", value: a, set: setA },
                { id: "compare-b", label: "To", value: b, set: setB },
              ].map((f) => (
                <div key={f.id} className="grid gap-1">
                  <Label htmlFor={f.id}>{f.label}</Label>
                  <Select
                    id={f.id}
                    value={f.value}
                    onChange={(e) => f.set(e.target.value)}
                  >
                    <option value="">Choose a version</option>
                    {list.map((v) => (
                      <option key={v.id} value={v.id}>
                        Version {v.version_number}
                      </option>
                    ))}
                  </Select>
                </div>
              ))}
            </div>
            {a && b && a !== b ? <Comparison a={a} b={b} /> : null}
          </CardContent>
        </Card>
      ) : null}
    </div>
  );
}

function VersionView({ id }: { id: string }) {
  const version = useVersion(id);
  if (version.isPending)
    return <p className="text-sm text-muted-foreground">Loading version…</p>;
  if (version.isError)
    return <Alert tone="error">{errorMessage(version.error)}</Alert>;
  const v = version.data;
  return (
    <Card>
      <CardHeader>
        <CardTitle>Version {v.version_number}</CardTitle>
        <CardDescription>
          As analysed. Read-only: corrections are made on the Profile tab.
          {typeof v.model_info.synthesis_model === "string"
            ? ` Synthesis model: ${v.model_info.synthesis_model}.`
            : ""}
        </CardDescription>
      </CardHeader>
      <CardContent className="grid gap-3">
        {v.observations.map((o) => (
          <ObservationCard key={o.key} observation={o} editable={false} />
        ))}
      </CardContent>
    </Card>
  );
}

function describe(o: Record<string, unknown>): string {
  return String(o.statement ?? o.key ?? "");
}

function Comparison({ a, b }: { a: string; b: string }) {
  const compare = useCompare(a, b);
  if (compare.isPending)
    return <p className="text-sm text-muted-foreground">Comparing…</p>;
  if (compare.isError)
    return <Alert tone="error">{errorMessage(compare.error)}</Alert>;
  const c: CompareOut = compare.data;
  const nothing =
    !c.observations_added.length &&
    !c.observations_removed.length &&
    !c.observations_changed.length &&
    !c.stylometry_changed.length &&
    !c.samples_added.length &&
    !c.samples_removed.length;
  return (
    <div className="grid gap-3 text-sm">
      <p className="text-muted-foreground">
        Version {c.from_version} → {c.to_version}: status {c.status.from} →{" "}
        {c.status.to}; {c.samples_added.length} samples added,{" "}
        {c.samples_removed.length} removed.
      </p>
      {nothing ? <p>No differences.</p> : null}
      {c.observations_added.length ? (
        <section>
          <h3 className="font-medium">New observations</h3>
          <ul className="list-disc pl-5">
            {c.observations_added.map((o, i) => (
              <li key={i}>{describe(o)}</li>
            ))}
          </ul>
        </section>
      ) : null}
      {c.observations_removed.length ? (
        <section>
          <h3 className="font-medium">No longer observed</h3>
          <ul className="list-disc pl-5">
            {c.observations_removed.map((o, i) => (
              <li key={i}>{describe(o)}</li>
            ))}
          </ul>
        </section>
      ) : null}
      {c.observations_changed.length ? (
        <section>
          <h3 className="font-medium">Changed</h3>
          <ul className="grid gap-2">
            {c.observations_changed.map((o) => (
              <li key={o.key}>
                <span className="font-mono text-xs">{o.key}</span>
                <ul className="list-disc pl-5 text-muted-foreground">
                  {Object.entries(o.changes).map(([field, change]) => (
                    <li key={field}>
                      {field.replaceAll("_", " ")}: {String(change.from)} →{" "}
                      {String(change.to)}
                    </li>
                  ))}
                </ul>
              </li>
            ))}
          </ul>
        </section>
      ) : null}
      {c.stylometry_changed.length ? (
        <section>
          <h3 className="font-medium">Measurements that moved</h3>
          <ul className="list-disc pl-5">
            {c.stylometry_changed.map((m, i) => (
              <li key={i}>
                {String(m.feature ?? m.key).replaceAll("_", " ")}:{" "}
                {String(m.from)} → {String(m.to)}
              </li>
            ))}
          </ul>
        </section>
      ) : null}
    </div>
  );
}
