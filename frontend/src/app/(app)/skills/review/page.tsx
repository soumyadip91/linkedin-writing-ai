"use client";

import { useState } from "react";

import { KnowledgeTable } from "@/components/skills/knowledge-table";
import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { errorMessage } from "@/lib/api/errors";
import { useBulkApprove, useKnowledge, useOverview } from "@/lib/mastery";

export default function ReviewPage() {
  const queue = useKnowledge({ review: true, page: 1, page_size: 200 });
  const overview = useOverview();
  const bulk = useBulkApprove();
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const items = queue.data?.items ?? [];
  const canApprove = overview.data?.can_approve ?? false;

  const toggle = (id: string) =>
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  return (
    <div className="grid gap-4">
      <p className="text-sm text-muted-foreground">
        Versions waiting for review. Open an item to read it in full, edit, approve or reject it with a note. Select
        items you have read to approve them together. Approved knowledge goes live only when you publish.
      </p>
      {queue.isError ? <Alert tone="error">{errorMessage(queue.error)}</Alert> : null}
      {bulk.isError ? <Alert tone="error">{errorMessage(bulk.error)}</Alert> : null}
      {bulk.data ? (
        <Alert tone={bulk.data.failed.length ? "warning" : "success"}>
          Approved {bulk.data.approved.length}.{" "}
          {bulk.data.failed.length
            ? `${bulk.data.failed.length} could not be approved: ${bulk.data.failed.map((f) => f.message).join(" ")}`
            : null}
        </Alert>
      ) : null}
      {items.length ? (
        <div className="flex flex-wrap items-center gap-2">
          <Button
            variant="outline"
            size="sm"
            onClick={() => setSelected(selected.size === items.length ? new Set() : new Set(items.map((i) => i.id)))}
          >
            {selected.size === items.length ? "Clear selection" : `Select all ${items.length}`}
          </Button>
          <Button
            size="sm"
            disabled={!canApprove || !selected.size || bulk.isPending}
            onClick={() => bulk.mutate([...selected], { onSuccess: () => setSelected(new Set()) })}
          >
            {bulk.isPending ? "Approving…" : `Approve ${selected.size} selected`}
          </Button>
          {!canApprove ? <span className="text-xs text-muted-foreground">You can edit but not approve.</span> : null}
        </div>
      ) : null}
      {queue.isPending ? <p className="text-sm text-muted-foreground">Loading…</p> : null}
      {queue.data && !items.length ? <Alert tone="success">Nothing is waiting for review.</Alert> : null}
      {items.length ? <KnowledgeTable items={items} selected={selected} onToggle={toggle} /> : null}
    </div>
  );
}
