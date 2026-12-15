import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { AddResource } from "./add-resource";

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
}

const OPTIONS = {
  usage_classifications: [],
  intelligence_systems: [],
  default_systems: {},
  semantic_search_available: false,
  upload_max_bytes: 1024,
  accepted_extensions: [".docx", ".md", ".pdf", ".txt"],
};

function wrapper({ children }: { children: ReactNode }) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

function mockApi(handler: (req: Request) => Response | Promise<Response>) {
  const calls: Request[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (req: Request) => {
      calls.push(req.clone());
      const path = new URL(req.url).pathname;
      if (path.endsWith("/auth/csrf")) return json(200, { csrf_token: "csrf-1" });
      if (path.endsWith("/resources/options")) return json(200, OPTIONS);
      return handler(req);
    }),
  );
  return calls;
}

afterEach(() => vi.unstubAllGlobals());

describe("AddResource", () => {
  it("rejects unsupported and oversized files before uploading", async () => {
    const calls = mockApi(() => json(500, {}));
    render(<AddResource onCreated={vi.fn()} />, { wrapper });
    const input = screen.getByLabelText("File");
    await userEvent.upload(input, new File(["MZ"], "tool.exe"), { applyAccept: false });
    await userEvent.click(screen.getByRole("button", { name: "Add to library" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Supported formats");

    await userEvent.upload(input, new File(["x".repeat(4096)], "big.pdf"));
    await userEvent.click(screen.getByRole("button", { name: "Add to library" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Files can be at most 1.0 KB.");
    expect(calls.some((r) => new URL(r.url).pathname.endsWith("/upload"))).toBe(false);
  });

  it("creates a note with tags and usage, sending the CSRF header", async () => {
    const calls = mockApi(() => json(201, { resource: { id: "r-1" }, job_id: "j-1" }));
    const onCreated = vi.fn();
    render(<AddResource onCreated={onCreated} />, { wrapper });
    await userEvent.click(screen.getByRole("tab", { name: "Write a note" }));
    await userEvent.type(screen.getByLabelText("Title"), "Positioning notes");
    await userEvent.type(screen.getByLabelText("Note"), "Our buyers are revenue leaders at mid-size SaaS firms.");
    await userEvent.type(screen.getByLabelText("Tags (optional)"), "positioning, ICP");
    await userEvent.click(screen.getByText("Usage (optional)"));
    await userEvent.click(screen.getByLabelText(/Audience knowledge/));
    await userEvent.click(screen.getByRole("button", { name: "Add to library" }));

    await vi.waitFor(() => expect(onCreated).toHaveBeenCalledWith("r-1"));
    const post = calls.find((r) => new URL(r.url).pathname.endsWith("/resources/notes"));
    expect(post?.headers.get("X-CSRF-Token")).toBe("csrf-1");
    expect(await post?.json()).toEqual({
      title: "Positioning notes",
      body: "Our buyers are revenue leaders at mid-size SaaS firms.",
      tags: ["positioning", "ICP"],
      usage_classifications: ["audience_knowledge"],
    });
  });

  it("shows the server's message for duplicates and blocked addresses", async () => {
    mockApi(() =>
      json(422, { code: "ssrf_blocked", detail: "This address points to a private or reserved network." }),
    );
    render(<AddResource onCreated={vi.fn()} />, { wrapper });
    await userEvent.click(screen.getByRole("tab", { name: "Import a web page" }));
    await userEvent.type(screen.getByLabelText("Web address"), "http://169.254.169.254/latest");
    await userEvent.click(screen.getByRole("button", { name: "Add to library" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("private or reserved network");
  });
});
