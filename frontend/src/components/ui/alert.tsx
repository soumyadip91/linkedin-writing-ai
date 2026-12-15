import type { HTMLAttributes } from "react";

import { cn } from "@/lib/utils";

type Tone = "info" | "error" | "success" | "warning";

const tones: Record<Tone, string> = {
  info: "border-border bg-muted text-foreground",
  error: "border-destructive/40 bg-destructive/10 text-destructive",
  success: "border-emerald-600/30 bg-emerald-50 text-emerald-900",
  warning: "border-amber-500/40 bg-amber-50 text-amber-900",
};

export function Alert({ tone = "info", className, ...props }: HTMLAttributes<HTMLDivElement> & { tone?: Tone }) {
  return (
    <div
      role={tone === "error" ? "alert" : "status"}
      className={cn("rounded-md border px-4 py-3 text-sm", tones[tone], className)}
      {...props}
    />
  );
}
