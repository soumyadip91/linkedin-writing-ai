import { Badge } from "@/components/ui/badge";
import { isKeywordOnly, isProcessing, STATUS_LABELS, type ResourceSummary } from "@/lib/resources";

export function StatusBadge({ resource }: { resource: Pick<ResourceSummary, "processing_status" | "error_code"> }) {
  const status = resource.processing_status;
  if (isKeywordOnly(resource)) return <Badge tone="warning">Keyword search only</Badge>;
  if (status === "ready") return <Badge tone="success">Ready</Badge>;
  if (status === "failed") return <Badge tone="error">{STATUS_LABELS.failed}</Badge>;
  if (isProcessing(status)) {
    return (
      <Badge tone="info" aria-live="polite">
        {STATUS_LABELS[status] ?? status}…
      </Badge>
    );
  }
  return <Badge>{status}</Badge>;
}

export function TypeBadge({ type }: { type: string }) {
  const label = type === "website" ? "Web page" : type === "note" ? "Note" : "Document";
  return <Badge>{label}</Badge>;
}
