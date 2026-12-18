import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { LoginForm } from "./login-form";

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
}

afterEach(() => vi.unstubAllGlobals());

describe("LoginForm", () => {
  it("validates input before calling the API", async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    render(<LoginForm onSuccess={vi.fn()} />);
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByText("Enter your email address.")).toBeInTheDocument();
    expect(screen.getByText("Enter your password.")).toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("shows the server's generic error on bad credentials", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (req: Request) =>
        new URL(req.url).pathname.endsWith("/csrf")
          ? json(200, { csrf_token: "t" })
          : json(401, { code: "invalid_credentials", detail: "Invalid email or password." }),
      ),
    );
    const onSuccess = vi.fn();
    render(<LoginForm onSuccess={onSuccess} />);
    await userEvent.type(screen.getByLabelText("Email"), "ada@example.com");
    await userEvent.type(screen.getByLabelText("Password"), "wrong-password");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Invalid email or password.");
    expect(onSuccess).not.toHaveBeenCalled();
  });

  it("calls onSuccess after signing in", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (req: Request) =>
        new URL(req.url).pathname.endsWith("/csrf")
          ? json(200, { csrf_token: "t" })
          : json(200, { expires_at: "2027-01-01T00:00:00Z", access_expires_at: "2027-01-01T00:00:00Z" }),
      ),
    );
    const onSuccess = vi.fn();
    render(<LoginForm onSuccess={onSuccess} />);
    await userEvent.type(screen.getByLabelText("Email"), "ada@example.com");
    await userEvent.type(screen.getByLabelText("Password"), "a-long-passphrase");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    await vi.waitFor(() => expect(onSuccess).toHaveBeenCalledOnce());
  });
});
