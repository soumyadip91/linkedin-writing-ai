import type { ReactNode } from "react";

import { DnaNav } from "@/components/dna/dna-nav";

export default function DnaLayout({ children }: { children: ReactNode }) {
  return (
    <div className="grid gap-6">
      <div>
        <h1 className="text-2xl font-semibold">Writing DNA</h1>
        <p className="text-sm text-muted-foreground">
          How you write, learned only from samples you wrote. Every observation
          cites your own words, and you have the last word on each one.
        </p>
      </div>
      <DnaNav />
      {children}
    </div>
  );
}
