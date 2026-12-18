"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

import { cn } from "@/lib/utils";

const TABS = [
  { href: "/dna", label: "Profile" },
  { href: "/dna/samples", label: "Samples" },
  { href: "/dna/versions", label: "Versions" },
  { href: "/dna/learning", label: "Learning" },
  { href: "/dna/settings", label: "Rules, test and data" },
];

export function DnaNav() {
  const pathname = usePathname();
  return (
    <nav
      aria-label="Writing DNA"
      className="flex flex-wrap gap-1 border-b border-border"
    >
      {TABS.map((tab) => {
        const active =
          tab.href === "/dna"
            ? pathname === "/dna"
            : pathname.startsWith(tab.href);
        return (
          <Link
            key={tab.href}
            href={tab.href}
            aria-current={active ? "page" : undefined}
            className={cn(
              "-mb-px border-b-2 px-3 py-2 text-sm",
              active
                ? "border-primary font-medium"
                : "border-transparent text-muted-foreground hover:text-foreground",
            )}
          >
            {tab.label}
          </Link>
        );
      })}
    </nav>
  );
}
