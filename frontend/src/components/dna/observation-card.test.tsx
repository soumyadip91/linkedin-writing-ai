import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { DnaObservation } from "@/lib/dna";

import { ObservationCard } from "./observation-card";

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

function wrapper({ children }: { children: ReactNode }) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

const OBSERVATION: DnaObservation = {
  id: "o1",
  layer: "stylistic",
  key: "stylistic.tone",
  statement: "Direct and warm, with dry humour.",
  observed_statement: "Direct and warm, with dry humour.",
  classification: "consistent",
  confidence: "high",
  support_count: 5,
  sample_count: 6,
  source: "llm",
  evidence: [
    {
      example_id: "e1",
      kind: "quote",
      quote: "Nobody reads the onboarding doc.",
      sample_title: "Onboarding",
      sample_available: true,
    },
  ],
  metrics: null,
  applies_to: [],
  override: null,
  override_reason: null,
  applied: true,
  not_applied_reason: null,
};

afterEach(() => vi.unstubAllGlobals());

describe("ObservationCard", () => {
  it("shows evidence on demand and sends a rejection", async () => {
    const calls: Request[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (req: Request) => {
        calls.push(req.clone());
        if (new URL(req.url).pathname.endsWith("/auth/csrf"))
          return json(200, { csrf_token: "csrf-1" });
        return json(200, { ...OBSERVATION, override: "reject" });
      }),
    );
    const user = userEvent.setup();
    render(<ObservationCard observation={OBSERVATION} />, { wrapper });

    expect(
      screen.getByText("Seen in 5 of 6 samples · read by AI, quotes verified"),
    ).toBeInTheDocument();
    expect(
      screen.queryByText("Nobody reads the onboarding doc."),
    ).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Show evidence (1)" }));
    expect(
      screen.getByText("Nobody reads the onboarding doc."),
    ).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Not me" }));
    const put = calls.find((r) => r.method === "PUT");
    expect(put?.url).toContain("/api/v1/dna/observations/stylistic.tone");
    expect(await put?.json()).toEqual({
      action: "reject",
      edited_statement: null,
      reason: null,
    });
  });

  it("hides correction controls when read-only", () => {
    render(<ObservationCard observation={OBSERVATION} editable={false} />, {
      wrapper,
    });
    expect(
      screen.queryByRole("button", { name: "Not me" }),
    ).not.toBeInTheDocument();
  });
});
