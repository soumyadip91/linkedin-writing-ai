"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import type { ReactNode } from "react";

import { Button } from "@/components/ui/button";
import { useLogout, type Me } from "@/lib/auth";
import { canManage } from "@/lib/mastery";
import { cn } from "@/lib/utils";

// Only sections that exist are listed.
const NAV = [
  { href: "/dashboard", label: "Dashboard" },
  { href: "/studio", label: "Studio" },
  { href: "/dna", label: "Writing DNA" },
  { href: "/resources", label: "Resources" },
  { href: "/research", label: "Research" },
  { href: "/settings", label: "Settings" },
];

export function AppShell({ me, children }: { me: Me; children: ReactNode }) {
  const pathname = usePathname();
  const logout = useLogout();
  return (
    <div className="min-h-screen">
      <header className="border-b border-border bg-background">
        <div className="mx-auto flex h-14 max-w-5xl items-center justify-between px-4">
          <div className="flex items-center gap-6">
            <span className="text-sm font-semibold tracking-wide text-primary">WRITING INTELLIGENCE</span>
            <nav aria-label="Main" className="flex gap-1">
              {[...NAV, ...(canManage(me) ? [{ href: "/skills", label: "Skill Manager" }] : [])].map((item) => (
                <Link
                  key={item.href}
                  href={item.href}
                  aria-current={isActive(pathname, item.href) ? "page" : undefined}
                  className={cn(
                    "rounded-md px-3 py-1.5 text-sm hover:bg-muted",
                    isActive(pathname, item.href) && "bg-muted font-medium",
                  )}
                >
                  {item.label}
                </Link>
              ))}
            </nav>
          </div>
          <div className="flex items-center gap-3">
            <span className="hidden text-sm text-muted-foreground sm:inline">{me.email}</span>
            <Button variant="outline" size="sm" onClick={() => logout.mutate()} disabled={logout.isPending}>
              Sign out
            </Button>
          </div>
        </div>
      </header>
      <main className="mx-auto max-w-5xl px-4 py-8">{children}</main>
    </div>
  );
}

function isActive(pathname: string, href: string): boolean {
  return pathname === href || pathname.startsWith(`${href}/`);
}
