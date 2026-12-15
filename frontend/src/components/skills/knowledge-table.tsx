"use client";

import Link from "next/link";

import { Badge } from "@/components/ui/badge";
import { KIND_LABELS, STATUS_LABELS, statusTone, type ItemSummary } from "@/lib/mastery";

export function KnowledgeTable({
  items,
  selected,
  onToggle,
}: {
  items: ItemSummary[];
  selected?: Set<string>;
  onToggle?: (id: string) => void;
}) {
  if (!items.length) return <p className="text-sm text-muted-foreground">No knowledge matches.</p>;
  return (
    <ul className="divide-y divide-border rounded-md border border-border">
      {items.map((item) => (
        <li key={item.id} className="flex gap-3 p-3">
          {onToggle ? (
            <input
              type="checkbox"
              aria-label={`Select ${item.title}`}
              className="mt-1"
              checked={selected?.has(item.id) ?? false}
              onChange={() => onToggle(item.id)}
            />
          ) : null}
          <div className="grid min-w-0 flex-1 gap-1">
            <div className="flex flex-wrap items-center gap-2">
              <Link href={`/skills/items/${item.id}`} className="font-medium hover:underline">
                {item.title}
              </Link>
              <Badge tone={statusTone(item.status)}>{STATUS_LABELS[item.status] ?? item.status}</Badge>
              {item.pending_review && item.status !== "in_review" ? <Badge tone="info">Change in review</Badge> : null}
              <Badge>{KIND_LABELS[item.kind as keyof typeof KIND_LABELS] ?? item.kind}</Badge>
            </div>
            <p className="text-sm text-muted-foreground">{item.principle}</p>
            <p className="text-xs text-muted-foreground">
              {item.domain_name} › {item.skill_name} · priority {item.priority} · v{item.version} · {item.slug}
            </p>
          </div>
        </li>
      ))}
    </ul>
  );
}
