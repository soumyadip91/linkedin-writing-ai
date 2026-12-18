import { formatBytes, meterPercent, meterTone, type Meter, type Usage } from "@/lib/account";
import { formatUsd } from "@/lib/content";
import { cn } from "@/lib/utils";

const BAR: Record<ReturnType<typeof meterTone>, string> = {
  ok: "bg-primary",
  warning: "bg-amber-600",
  full: "bg-destructive",
};

export function UsageMeter({
  label,
  meter,
  format = (n) => n.toLocaleString(),
}: {
  label: string;
  meter: Meter;
  format?: (n: number) => string;
}) {
  const pct = meterPercent(meter);
  const tone = meterTone(meter);
  return (
    <div className="grid gap-1.5">
      <div className="flex items-baseline justify-between gap-3 text-sm">
        <span>{label}</span>
        <span className="text-muted-foreground tabular-nums">
          {format(meter.used)} of {format(meter.limit)}
        </span>
      </div>
      <div
        role="progressbar"
        aria-label={label}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={pct}
        aria-valuetext={`${format(meter.used)} of ${format(meter.limit)} used`}
        className="h-2 overflow-hidden rounded-full bg-muted"
      >
        <div className={cn("h-full rounded-full", BAR[tone])} style={{ width: `${pct}%` }} />
      </div>
      {tone === "full" ? <p className="text-xs text-destructive">Limit reached.</p> : null}
    </div>
  );
}

export function UsageMeters({ usage, compact = false }: { usage: Usage; compact?: boolean }) {
  const resets = new Date(usage.period_end).toLocaleDateString(undefined, { day: "numeric", month: "long" });
  return (
    <div className="grid gap-4">
      <div className={cn("grid gap-4", !compact && "sm:grid-cols-2")}>
        <UsageMeter label="Drafts this month" meter={usage.generations} />
        <UsageMeter label="Research runs this month" meter={usage.research_runs} />
        {compact ? null : <UsageMeter label="Resources" meter={usage.resources} />}
        {compact ? null : <UsageMeter label="Storage" meter={usage.storage_bytes} format={formatBytes} />}
      </div>
      <p className="text-xs text-muted-foreground">
        Monthly limits reset on {resets}. AI cost this month: {formatUsd(usage.ai_cost_usd)} across{" "}
        {usage.ai_calls.toLocaleString()} model calls
        {usage.search_cost_usd > 0 ? `, plus ${formatUsd(usage.search_cost_usd)} in web searches` : ""}.
      </p>
    </div>
  );
}
