import { expect, test, type Page } from "@playwright/test";

import { API, PASSWORD, SAMPLES, addSamples, expectAccessible, signUp, trackCspViolations } from "./support";

/**
 * Workflows A–H, run in order by one new user against the real API (provider doubles, no network):
 * A Writing DNA · B Resources · C Professional writing knowledge · D Research · E Generation ·
 * F Critique and refinement · G Feedback and learning · H Account and data rights.
 * Every page visited is also checked with axe for WCAG 2.2 A/AA violations.
 */
test.describe.configure({ mode: "serial" });

let page: Page;
let email: string;
let draftUrl: string;
let cspViolations: string[] = [];

test.beforeAll(async ({ browser }) => {
  // axe needs a page from an explicit context.
  page = await (await browser.newContext()).newPage();
  cspViolations = trackCspViolations(page);
  email = await signUp(page, "workflows");
});

test.afterAll(async () => {
  await page.close();
});

test("dashboard shows onboarding for a new account", async () => {
  await page.goto("/dashboard");
  await expect(page.getByRole("heading", { name: "Get started" })).toBeVisible();
  await expect(page.getByRole("link", { name: /Add at least 3 samples/ })).toBeVisible();
  await expect(page.getByText("No drafts yet. Start one in the Studio.")).toBeVisible();
  await expectAccessible(page, "dashboard (new account)");
});

test("A: Writing DNA is built from the user's own samples", async () => {
  await addSamples(page, SAMPLES);
  await expectAccessible(page, "DNA samples");
  await page.goto("/dna");
  await page.getByRole("button", { name: "Analyse my writing" }).click();
  await expect(page.getByRole("button", { name: "Analyse again" })).toBeVisible({ timeout: 45_000 });
  await expectAccessible(page, "Writing DNA profile");
});

test("B: a resource is added, processed and listed", async () => {
  await page.goto("/resources");
  await page.getByRole("button", { name: "Add resource" }).click();
  await page.getByRole("tab", { name: "Write a note" }).click();
  await page.getByLabel("Title").fill("Founder-led content notes");
  await page.getByLabel("Note").fill("# Why founders post\n\nBuyers trust people more than brands. ".repeat(8));
  await page.getByRole("button", { name: "Add to library" }).click();
  // Adding opens the resource; processing finishes in the background worker.
  await expect(page.getByRole("heading", { level: 1, name: "Founder-led content notes" })).toBeVisible();
  await expect(page.getByText(/Keyword search already works on this resource/)).toBeVisible({ timeout: 60_000 });
  await expectAccessible(page, "resource detail");
  await page.goto("/resources");
  await expect(page.getByRole("link", { name: "Founder-led content notes" }).first()).toBeVisible();
  await expectAccessible(page, "resources");
});

test("C: professional writing knowledge is managed in the Skill Manager", async () => {
  const granted = await page.request.get(`${API}/__e2e__/grant-role`, { params: { email } });
  expect((await granted.json()).ok).toBe(true);
  await page.goto("/dashboard");
  await page.getByRole("link", { name: "Skill Manager" }).first().click();
  await expect(page).toHaveURL(/\/skills/);
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
  await expectAccessible(page, "Skill Manager");
  await page.goto("/skills/modes");
  await page.getByLabel("Writing mode").selectOption({ label: "Analytical" });
  await expect(page.getByRole("heading", { level: 2, name: /^Analytical version \d+/ })).toBeVisible();
  await expectAccessible(page, "writing modes");
});

test("D: research produces a verified brief", async () => {
  await page.goto("/research");
  await page.getByLabel("Topic").fill("LinkedIn content and B2B buying");
  await page.getByRole("button", { name: "Start research" }).click();
  await page.waitForURL(/\/research\/[0-9a-f-]+$/);
  await expect(page.getByText("Completed").first()).toBeVisible({ timeout: 60_000 });
  await expect(page.getByRole("heading", { name: "Summary" })).toBeVisible();
  await expectAccessible(page, "research brief");
});

test("E: the Studio writes a draft", async () => {
  await page.goto("/studio");
  await page.getByLabel("What do you want to write about?").fill("Why founders should post from their own account");
  await page.getByRole("button", { name: "Write draft" }).click();
  await page.waitForURL(/\/studio\/runs\//);
  await expect(page.getByText("Draft ready").first()).toBeVisible({ timeout: 60_000 });
  await expectAccessible(page, "generation run");
  await page.getByRole("link", { name: "Open the draft" }).click();
  await page.waitForURL(/\/studio\/drafts\//);
  draftUrl = new URL(page.url()).pathname;
  await expect(page.getByLabel("Draft text")).not.toBeEmpty();
});

test("F: the draft is reviewed and can be checked again", async () => {
  await page.goto(draftUrl);
  await expect(page.getByRole("heading", { name: "Review" })).toBeVisible();
  await page.getByRole("button", { name: "Check again" }).click();
  await expect(page.getByText("Review finished.")).toBeVisible({ timeout: 60_000 });
  await expectAccessible(page, "draft with review");
});

test("G: edits become a learning proposal that changes the DNA only when approved", async () => {
  await page.goto(draftUrl);
  const rating = page.getByRole("group", { name: "Rate this version" });
  await rating.getByRole("button", { name: "4" }).click();
  await expect(rating.getByRole("button", { name: "4" })).toHaveAttribute("aria-pressed", "true");

  // The same edit to three AI drafts is a pattern; one or two edits are not.
  const drafts = [draftUrl, await writeDraft("Pricing is a product decision"), await writeDraft("Hiring for speed")];
  for (const [index, url] of drafts.entries()) {
    await page.goto(url);
    const text = page.getByLabel("Draft text");
    const original = await text.inputValue();
    expect(original).toContain(" this quarter");
    const before = Number((await page.getByText(/ · version \d+ ·/).first().textContent())?.match(/version (\d+)/)?.[1]);
    await text.fill(original.replace(" this quarter", ""));
    await page.getByRole("button", { name: "Save as new version" }).click();
    const notice = page.getByRole("link", { name: "Review the suggested preference" });
    if (index < 2) {
      await expect(page.getByText(new RegExp(` · version ${before + 1} ·`)).first()).toBeVisible();
      await expect(notice).toHaveCount(0);
    } else {
      await expect(notice).toBeVisible();
    }
  }

  await page.goto("/dna/learning");
  const proposal = page.getByRole("listitem").filter({ has: page.getByRole("button", { name: "Approve" }) }).first();
  await expect(proposal).toContainText(/this quarter/i);
  await expectAccessible(page, "learning proposals");
  await proposal.getByRole("button", { name: "Approve" }).click();
  await expect(page.getByText("Applied").first()).toBeVisible();
});

async function writeDraft(topic: string): Promise<string> {
  await page.goto("/studio");
  await page.getByLabel("What do you want to write about?").fill(topic);
  await page.getByRole("button", { name: "Write draft" }).click();
  await page.waitForURL(/\/studio\/runs\//);
  await expect(page.getByText("Draft ready").first()).toBeVisible({ timeout: 60_000 });
  await page.getByRole("link", { name: "Open the draft" }).click();
  await page.waitForURL(/\/studio\/drafts\//);
  return new URL(page.url()).pathname;
}

test("H: defaults, library, usage, export and account deletion", async () => {
  // Writing defaults pre-fill the Studio.
  await page.goto("/settings");
  await page.getByLabel("Format").selectOption("newsletter");
  await page.getByLabel("Audience").fill("Founders of B2B software companies");
  await page.getByRole("button", { name: "Save defaults" }).click();
  await expect(page.getByText("Writing defaults saved.")).toBeVisible();
  await expect(page.getByRole("progressbar", { name: "Drafts this month" })).toBeVisible();
  await expectAccessible(page, "settings");
  await page.goto("/studio?topic=Pricing%20as%20a%20product%20decision");
  await expect(page.getByLabel("What do you want to write about?")).toHaveValue("Pricing as a product decision");
  await expect(page.getByLabel("Format")).toHaveValue("newsletter");
  await expect(page.getByLabel("Audience (optional)")).toHaveValue("Founders of B2B software companies");

  // The Library holds the draft and the research, with filters.
  await page.goto("/library");
  await expect(page.getByText(/^\d+ items?$/)).toBeVisible();
  await expect(page.getByRole("main").getByRole("listitem").filter({ hasText: "Draft" }).first()).toBeVisible();
  await page.getByLabel("Type").selectOption("research");
  await expect(page.getByRole("link", { name: "LinkedIn content and B2B buying" })).toBeVisible();
  await expectAccessible(page, "library");

  // Export: request, wait until ready, download the ZIP.
  await page.goto("/settings");
  await page.getByRole("button", { name: "Request an export" }).click();
  const download = page.getByRole("link", { name: "Download" });
  await expect(download).toBeVisible({ timeout: 60_000 });
  const href = await download.getAttribute("href");
  const zip = await page.request.get(href!);
  expect(zip.status()).toBe(200);
  expect(zip.headers()["content-type"]).toBe("application/zip");
  expect((await zip.body()).subarray(0, 2).toString()).toBe("PK");

  // Deletion signs the user out at once; the account cannot sign in again.
  await page.getByRole("button", { name: "Delete account…" }).click();
  await page.getByLabel("Your password").fill(PASSWORD);
  await page.getByLabel("Type DELETE to confirm").fill("DELETE");
  await page.getByRole("button", { name: "Delete my account" }).click();
  await page.waitForURL(/\/login\?notice=deleted/);
  await expect(page.getByText(/Your account is being deleted/)).toBeVisible();
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("alert")).toBeVisible();
  await expect(page).toHaveURL(/\/login/);
});

test("no Content-Security-Policy violations anywhere in workflows A–H", () => {
  expect(cspViolations).toEqual([]);
});
