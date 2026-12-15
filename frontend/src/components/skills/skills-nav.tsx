"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

import { cn } from "@/lib/utils";

const TABS = [
  { href: "/skills", label: "Knowledge" },
  { href: "/skills/review", label: "Review queue" },
  { href: "/skills/taxonomy", label: "Domains and skills" },
  { href: "/skills/modes", label: "Modes and rubrics" },
  { href: "/skills/sources", label: "Sources" },
  { href: "/skills/publish", label: "Publish" },
  { href: "/skills/test", label: "Retrieval test" },
];

export function SkillsNav({ reviewCount }: { reviewCount?: number }) {
  const pathname = usePathname();
  return (
    <nav aria-label="Skill Manager" className="flex flex-wrap gap-1 border-b border-border">
      {TABS.map((tab) => {
        const active =
          tab.href === "/skills"
            ? pathname === "/skills" || pathname.startsWith("/skills/items")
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
            {tab.href === "/skills/review" && reviewCount ? (
              <span className="ml-1.5 rounded-full bg-sky-50 px-1.5 text-xs text-sky-800">{reviewCount}</span>
            ) : null}
          </Link>
        );
      })}
    </nav>
  );
}
