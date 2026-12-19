import { expect, test } from "@playwright/test";

import { expectAccessible, signUp, trackCspViolations } from "./support";

/** Every main page at a 360 px phone width and a desktop width: no WCAG A/AA violations, no sideways scrolling,
 * and the navigation reachable (a menu button on small screens). */
const PAGES = [
  "/dashboard",
  "/studio",
  "/library",
  "/dna",
  "/dna/samples",
  "/dna/settings",
  "/dna/versions",
  "/dna/learning",
  "/resources",
  "/resources/search",
  "/research",
  "/settings",
];

test.describe.configure({ mode: "serial" });

test("public pages are accessible on a phone", async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 740 });
  for (const path of ["/login", "/register", "/forgot-password"]) {
    await page.goto(path);
    await expect(page.getByRole("heading", { level: 2 }).first()).toBeVisible();
    await expectNoSidewaysScroll(page, path);
    await expectAccessible(page, `${path} at 360px`);
  }
});

test("app pages are accessible and fit at 360px and 1280px", async ({ page }) => {
  const cspViolations = trackCspViolations(page);
  await signUp(page, "responsive");
  const first = await page.goto("/dashboard");
  const csp = first?.headers()["content-security-policy"] ?? "";
  expect(csp).toMatch(/script-src 'self' 'nonce-[^']+' 'strict-dynamic'/);
  expect(csp).toContain("frame-ancestors 'none'");
  for (const width of [360, 1280]) {
    await page.setViewportSize({ width, height: width === 360 ? 740 : 900 });
    for (const path of PAGES) {
      await page.goto(path);
      await expect(page.getByRole("heading", { level: 1 }).first()).toBeVisible();
      await page.waitForLoadState("networkidle");
      await expectNoSidewaysScroll(page, `${path} at ${width}px`);
      await expectAccessible(page, `${path} at ${width}px`);
    }
  }
  expect(cspViolations, "Content-Security-Policy violations").toEqual([]);
});

test("the mobile menu opens, navigates, and closes with Escape", async ({ page }) => {
  await signUp(page, "menu");
  await page.setViewportSize({ width: 360, height: 740 });
  await page.goto("/dashboard");
  const toggle = page.getByRole("button", { name: "Menu" });
  await expect(toggle).toHaveAttribute("aria-expanded", "false");
  await toggle.click();
  await expect(toggle).toHaveAttribute("aria-expanded", "true");
  await page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Library" }).click();
  await page.waitForURL(/\/library/);
  await expect(toggle).toHaveAttribute("aria-expanded", "false");
  await toggle.click();
  await page.keyboard.press("Escape");
  await expect(toggle).toHaveAttribute("aria-expanded", "false");
  await expect(toggle).toBeFocused();
});

test("keyboard users can skip to the content", async ({ page }) => {
  await signUp(page, "skip");
  await page.goto("/dashboard");
  await expect(page.getByRole("heading", { level: 1 }).first()).toBeVisible();
  // Start from the top of the document, as a keyboard user arriving on the page would.
  await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
  await page.keyboard.press("Tab");
  const skip = page.getByRole("link", { name: "Skip to content" });
  await expect(skip).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(page.locator("#main")).toBeFocused();
});

async function expectNoSidewaysScroll(page: import("@playwright/test").Page, context: string) {
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  expect(overflow, `${context} scrolls sideways by ${overflow}px`).toBeLessThanOrEqual(0);
}
