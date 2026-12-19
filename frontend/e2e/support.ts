import AxeBuilder from "@axe-core/playwright";
import { expect, type Page } from "@playwright/test";

export const API = "http://127.0.0.1:8100";
export const PASSWORD = "correct-horse-battery-staple-42";

let counter = 0;

/** A fresh, unique address for every account, so tests never share state. */
export function uniqueEmail(label: string): string {
  counter += 1;
  return `e2e-${label}-${Date.now().toString(36)}-${counter}@example.com`;
}

/** Register through the UI, open the verification link from the test mailer, and sign in. */
export async function signUp(page: Page, label: string): Promise<string> {
  const email = uniqueEmail(label);
  await page.goto("/register");
  await page.getByLabel("Name").fill(`E2E ${label}`);
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password", { exact: true }).fill(PASSWORD);
  await page.getByLabel("Confirm password").fill(PASSWORD);
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page.getByText("Check your email")).toBeVisible();

  const res = await page.request.get(`${API}/__e2e__/email-link`, { params: { to: email } });
  expect(res.ok()).toBeTruthy();
  const { url } = (await res.json()) as { url: string };
  await page.goto(new URL(url).pathname + new URL(url).search);
  await expect(page.getByText(/confirmed|verified/i)).toBeVisible();

  await signIn(page, email);
  return email;
}

export async function signIn(page: Page, email: string): Promise<void> {
  await page.goto("/login");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.waitForURL(/\/dashboard/);
}

/** Fail on any WCAG 2.0/2.1/2.2 A or AA violation axe can detect on the current page. */
export async function expectAccessible(page: Page, context: string): Promise<void> {
  const results = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
    .analyze();
  const summary = results.violations.map(
    (v) => `${v.id} (${v.impact}): ${v.help}\n  ${v.nodes.map((n) => n.target.join(" ")).slice(0, 5).join("\n  ")}`,
  );
  expect(summary, `Accessibility violations on ${context}`).toEqual([]);
}

/** Paste writing samples on the Writing DNA samples page. */
export async function addSamples(page: Page, bodies: string[]): Promise<void> {
  await page.goto("/dna/samples");
  for (const [index, body] of bodies.entries()) {
    const textArea = page.getByLabel("Text", { exact: true });
    if (!(await textArea.isVisible())) {
      await page.getByRole("button", { name: /paste/i }).first().click();
    }
    await textArea.fill(body);
    await page.getByRole("button", { name: "Add sample" }).click();
    const added = index + 1;
    await expect(page.getByText(`Added ${added} ${added === 1 ? "sample" : "samples"}.`)).toBeVisible();
    await expect(textArea).toHaveValue("");
  }
}

export const SAMPLES = [
  "Most advice about hiring is wrong.\n\nI learned this after making 30 bad hires in two years. Speed matters more than polish, and references matter more than interviews.\n\nHere is what I do now: one short work sample, two reference calls, a decision within a week.\n\nWhat would you add?",
  "Nobody tells you that pricing is a product decision.\n\nWe raised prices twice last year and churn went down. Customers pay for outcomes, not features, and the price tells them which outcome to expect.\n\nIf you are scared to raise prices, ask your best customers what the product saved them.\n\nWhat do you think?",
  "I stopped posting from our company page.\n\nPeople trust people. Our founder account gets ten times the replies of the brand page, from the same ideas, written the same way.\n\nThe lesson: put a face on every idea you want buyers to remember.\n\nWho do you follow because of a person, not a logo?",
];

/** Collects Content-Security-Policy violations the browser reports on this page (expected: none). */
export function trackCspViolations(page: Page): string[] {
  const violations: string[] = [];
  page.on("console", (message) => {
    if (/Content Security Policy|Content-Security-Policy/i.test(message.text())) violations.push(message.text());
  });
  return violations;
}
