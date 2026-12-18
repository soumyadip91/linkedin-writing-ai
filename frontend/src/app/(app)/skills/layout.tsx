"use client";

import type { ReactNode } from "react";

import { SkillsNav } from "@/components/skills/skills-nav";
import { Alert } from "@/components/ui/alert";
import { useMe } from "@/lib/auth";
import { canManage, useOverview } from "@/lib/mastery";

export default function SkillsLayout({ children }: { children: ReactNode }) {
  const me = useMe();
  const allowed = canManage(me.data);
  const overview = useOverview();
  return (
    <div className="grid gap-6">
      <div>
        <h1 className="text-2xl font-semibold">Skill Manager</h1>
        <p className="text-sm text-muted-foreground">
          The professional writing knowledge every draft draws on. Changes are reviewed, approved and published
          behind a retrieval regression test; nothing a user does changes it.
        </p>
      </div>
      {allowed ? (
        <>
          <SkillsNav reviewCount={overview.data?.review_queue} />
          {children}
        </>
      ) : (
        <Alert tone="warning">
          The Skill Manager is for administrators. Ask the workspace owner to grant you the admin role.
        </Alert>
      )}
    </div>
  );
}
