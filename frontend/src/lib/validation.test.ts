import { describe, expect, it } from "vitest";

import { changePasswordSchema, registerSchema, safeNextPath } from "./validation";

describe("registerSchema", () => {
  const valid = { display_name: "Ada", email: "ada@example.com", password: "a-long-passphrase", confirm: "a-long-passphrase" };

  it("accepts a valid registration", () => {
    expect(registerSchema.safeParse(valid).success).toBe(true);
  });

  it("rejects short passwords and mismatched confirmation", () => {
    expect(registerSchema.safeParse({ ...valid, password: "short", confirm: "short" }).success).toBe(false);
    const mismatch = registerSchema.safeParse({ ...valid, confirm: "something-else" });
    expect(mismatch.success).toBe(false);
    expect(mismatch.error?.issues[0]?.path).toEqual(["confirm"]);
  });

  it("rejects invalid email addresses", () => {
    expect(registerSchema.safeParse({ ...valid, email: "not-an-email" }).success).toBe(false);
  });
});

describe("changePasswordSchema", () => {
  it("requires the current password", () => {
    expect(
      changePasswordSchema.safeParse({ current_password: "", new_password: "a-long-passphrase", confirm: "a-long-passphrase" })
        .success,
    ).toBe(false);
  });
});

describe("safeNextPath", () => {
  it.each([
    [null, "/dashboard"],
    ["/settings", "/settings"],
    ["https://evil.example", "/dashboard"],
    ["//evil.example", "/dashboard"],
    ["/\\evil.example", "/dashboard"],
    ["javascript:alert(1)", "/dashboard"],
  ])("%s -> %s", (input, expected) => {
    expect(safeNextPath(input)).toBe(expected);
  });
});
