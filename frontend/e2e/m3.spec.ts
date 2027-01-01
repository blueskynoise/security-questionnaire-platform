import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { mkdirSync, mkdtempSync, readdirSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

// M3 journey at realistic volume: a generated synthetic corpus of 50 past questionnaires (about 4,700
// answers, seven template layouts, copies, revisions, a duplicate file, a ZIP and unsupported, malformed
// and hostile files) uploaded through the browser, recognizable layouts imported without confirmation, a normalization run, and
// candidate review from the keyboard. axe runs in both themes on every screen.
test.describe.configure({ mode: "serial" });
test.skip(process.env.SQP_E2E_ENVIRONMENT === "demo", "production journey; demo runs demo.spec.ts");
test.setTimeout(240_000);

const ADMIN = { name: "E2E Admin", email: "admin@e2e.test", password: "e2e owner passphrase 1" };
const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../..");
const SHOTS = process.env.SQP_SCREENSHOTS;
type AxePage = ConstructorParameters<typeof AxeBuilder>[0]["page"];
let page: Page;
let corpus = "";

async function axe(p: Page, label: string) {
  const results = await new AxeBuilder({ page: p as unknown as AxePage }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"]).analyze();
  const summary = results.violations.map((v) => `${v.id} (${v.impact}): ${v.nodes.map((n) => n.target.join(" ")).slice(0, 3).join(", ")}`);
  expect(summary, `axe violations on ${label}`).toEqual([]);
}

async function bothThemes(p: Page, label: string, fullPage = true) {
  for (const theme of ["light", "dark"] as const) {
    await p.evaluate((t) => {
      document.documentElement.dataset.theme = t;
    }, theme);
    await p.waitForTimeout(250);
    await axe(p, `${label} (${theme})`);
    if (SHOTS) {
      mkdirSync(SHOTS, { recursive: true });
      await p.screenshot({ path: `${SHOTS}/m3-${label.replace(/\W+/g, "-")}-${theme}.png`, fullPage });
    }
  }
  await p.evaluate(() => {
    document.documentElement.dataset.theme = "light";
  });
}

async function settled(p: Page) {
  await expect(p.getByText(/^Processing \d+ files?…$/)).toHaveCount(0, { timeout: 180_000 });
}

test.beforeAll(async ({ browser }) => {
  corpus = mkdtempSync(path.join(tmpdir(), "synthco-q50-"));
  execFileSync("python3", [path.join(ROOT, "eval/synthco/generator.py"), "--profile", "q50", "--seed", "1", "--out", corpus]);
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: SHOTS ? 2 : 1 });
  page = await context.newPage();
});
test.afterAll(async () => {
  await page.context().close();
});

test("sign in (or set up a fresh workspace)", async () => {
  await page.goto("/");
  const setup = page.getByRole("heading", { name: "Set up your workspace" });
  const login = page.getByRole("button", { name: "Sign in" });
  await expect(setup.or(login)).toBeVisible();
  if (await setup.isVisible()) {
    await page.getByLabel("Workspace name").fill("E2E Workspace");
    await page.getByLabel("Your name").fill(ADMIN.name);
    await page.getByLabel("Your email").fill(ADMIN.email);
    await page.getByLabel("Password", { exact: true }).fill(ADMIN.password);
    await page.getByLabel("Confirm password").fill(ADMIN.password);
    await page.getByLabel("Setup token").fill("e2e-setup-token-not-a-secret-0123");
    await page.getByRole("button", { name: "Create workspace" }).click();
  } else {
    await page.getByLabel("Email").fill(ADMIN.email);
    await page.getByLabel("Password").fill(ADMIN.password);
    await login.click();
  }
  await expect(page.getByRole("heading", { name: "Overview" })).toBeVisible();
});

test("historical material is closed until an administrator grants curation explicitly", async () => {
  const nav = page.getByRole("navigation", { name: "Primary" });
  if (await nav.getByRole("link", { name: "Imports" }).count()) return; // re-run against a granted workspace
  await page.goto("/imports");
  await expect(page.getByText("You don't have access")).toBeVisible();
  await page.goto("/settings/people");
  await page.getByRole("table").getByRole("button", { name: ADMIN.name }).click();
  await page.getByLabel(/^Historical curation/).check();
  await page.getByLabel(/^Restricted content/).check();
  await page.getByRole("button", { name: "Save changes" }).click();
  await expect(page.getByText(`${ADMIN.name} updated.`)).toBeVisible();
  await page.goto("/");
  await expect(nav.getByRole("link", { name: "Imports" })).toBeVisible();
});

test("historical imports start empty", async () => {
  await page.getByRole("navigation", { name: "Primary" }).getByRole("link", { name: "Imports" }).click();
  await expect(page.getByRole("heading", { name: "Historical imports", exact: true })).toBeVisible();
  await expect(page.getByText("No historical imports yet")).toBeVisible();
  await bothThemes(page, "imports-empty");
});

test("upload 50 questionnaires and every other file kind; each file is accounted for", async () => {
  await page.getByLabel("Name of this import").fill("2024–2026 questionnaires (synthetic)");
  await page.getByRole("button", { name: "Start an import" }).click();
  await expect(page).toHaveURL(/\/imports\/[0-9a-f-]+$/);
  const files = readdirSync(path.join(corpus, "files")).map((f) => path.join(corpus, "files", f));
  await page.getByLabel("Choose files to import").setInputFiles(files);
  await expect(page.getByText(`Uploaded ${files.length} of ${files.length}`)).toBeVisible({ timeout: 120_000 });
  // The files the worker hasn't started yet show up on the next refresh, so wait for the result, not just a quiet page.
  await expect(page.getByRole("link", { name: "Confirm structure" }).first()).toBeVisible({ timeout: 120_000 });
  await settled(page);
  await bothThemes(page, "batch-waiting-for-structure");
});

test("recognizable layouts import without a confirmation; only the pricing sheet waits", async () => {
  const batchUrl = page.url();
  // Every questionnaire layout is recognized with confidence: the only file asking for a structure is the
  // pricing sheet, which has no question column.
  const waiting = page.locator("tbody tr", { has: page.getByRole("link", { name: "Confirm structure" }) });
  await expect(waiting).toHaveCount(1);
  await expect(waiting).toContainText("pricing_sheet.csv");
  await expect(page.getByText("Columns recognized automatically").first()).toBeVisible();
  await waiting.getByRole("link", { name: "Confirm structure" }).click();
  await expect(page.getByRole("heading", { name: /^Confirm the structure of/ })).toBeVisible();
  await bothThemes(page, "history-confirm-structure");
  await page.goto(batchUrl);
  await settled(page);
  // The pricing sheet has no questions: it stays unresolved and the batch says so.
  const note = page.getByRole("note").filter({ hasText: "Ingestion is not complete yet" });
  await expect(note).toContainText("1 file is still queued, processing or waiting for a structure confirmation");
  await expect(page.locator("tbody tr", { hasText: "pricing_sheet.csv" })).toContainText("Needs structure");
  await expect(page.locator("tbody tr", { hasText: "copy_of_" })).toContainText("Duplicate file");
  await expect(page.locator("tbody tr", { hasText: "legacy_questionnaire.pdf" })).toContainText("Unsupported");
  await bothThemes(page, "batch-reconciled");
});

test("history never appears in live work", async () => {
  const r = await page.request.get("/api/questionnaires");
  expect(r.ok()).toBeTruthy();
  const body = await r.json();
  const items: { origin: string }[] = Array.isArray(body) ? body : body.items;
  // Other specs may have created live questionnaires on the same server; none of these is historical.
  expect(items.filter((q) => q.origin !== "live")).toEqual([]);
  expect(items.length).toBeLessThan(50);
});

test("a normalization run proposes candidates and accounts for every statement", async () => {
  await page.getByRole("navigation", { name: "Primary" }).getByRole("link", { name: "Review queue" }).click();
  await expect(page.getByRole("heading", { name: "Review queue" })).toBeVisible();
  await expect(page.getByText(/does not verify the statement/)).toBeVisible();
  await page.getByRole("tab", { name: "Runs and coverage" }).click();
  await page.getByRole("button", { name: "Run normalization" }).click();
  await expect(page.getByText("Reconciles: every answer and every statement is counted exactly once.")).toBeVisible({ timeout: 180_000 });
  await expect(page.getByRole("tab", { name: /^Candidates \([1-9]\d*\)/ })).toBeVisible();
  await bothThemes(page, "review-runs-and-coverage");
});

test("review candidates from the keyboard; bulk cannot accept", async () => {
  await page.getByRole("tab", { name: /^Candidates/ }).click();
  const list = page.getByRole("list", { name: "Candidates" });
  await expect(list.locator("li").first()).toBeVisible();
  await bothThemes(page, "review-candidates", false);

  // Keep the first as history, accept the next, correct the third.
  const first = await page.locator("article").getAttribute("aria-label");
  await page.keyboard.press("h");
  await expect(page.getByText(/: Kept as history$/)).toBeVisible();
  await expect(page.locator("article")).not.toHaveAttribute("aria-label", first ?? "");
  const second = await page.locator("article").getAttribute("aria-label");
  await page.keyboard.press("a");
  await expect(page.getByText(/: Accepted as candidate$/)).toBeVisible();
  await expect(page.locator("article")).not.toHaveAttribute("aria-label", second ?? "");
  await page.waitForLoadState("networkidle");
  await page.keyboard.press("e");
  const box = page.getByLabel("Corrected statement");
  await box.fill(`${await box.inputValue()} (confirm scope before reuse)`);
  await page.getByRole("button", { name: "Accept corrected statement" }).click();
  const corrected = (await page.getByText(/: Accepted after correction$/).textContent())!.split(":")[0]!;
  // The queue refreshes without the decided candidate before anything else is selected.
  await expect(list.locator("li", { hasText: corrected })).toHaveCount(0);
  await page.waitForLoadState("networkidle");

  // Bulk: only history / defer / reject are offered.
  const group = page.getByRole("group", { name: "Selected candidates" });
  await page.keyboard.press("x");
  await expect(group).toContainText("1 selected");
  const third = await page.locator("article").getAttribute("aria-label");
  await page.keyboard.press("j");
  await expect(page.locator("article")).not.toHaveAttribute("aria-label", third ?? "");
  await page.keyboard.press("x");
  await expect(group).toContainText("2 selected");
  await expect(group.getByRole("button", { name: /accept/i })).toHaveCount(0);
  await group.getByRole("button", { name: "Merge…" }).click();
  await expect(page.getByRole("dialog", { name: /Merge 2 candidates/ })).toBeVisible();
  await bothThemes(page, "review-merge-dialog", false);
  await page.getByRole("button", { name: "Cancel" }).click();
  await group.getByRole("button", { name: "Defer" }).click();
  await expect(page.getByText(/^2 decided/)).toBeVisible();
});

test("attention items need a reason to accept", async () => {
  await page.getByRole("tab", { name: /^Needs attention/ }).click();
  await expect(page.getByRole("list", { name: "Items needing attention" }).locator("li").first()).toBeVisible();
  await expect(page.getByRole("button", { name: /^Accept as candidate/ })).toBeDisabled();
  await bothThemes(page, "review-attention", false);
});

test("history search finds the long tail and can promote a rare item", async () => {
  await page.getByRole("tab", { name: "History search" }).click();
  await page.getByLabel("Search past questions and answers").fill("badge");
  await page.getByRole("button", { name: "Search", exact: true }).click();
  await expect(page.getByText(/^\d+ results? · \d+ ms$/)).toBeVisible();
  await bothThemes(page, "review-history-search", false);
  await page.getByLabel("Show").selectOption("history_only");
  await page.getByLabel("Search past questions and answers").fill("");
  await page.getByRole("button", { name: "Search", exact: true }).click();
  const promote = page.getByRole("button", { name: "Make this a candidate…" }).first();
  await expect(promote).toBeVisible();
  await promote.click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Why").selectOption("high_risk");
  await dialog.getByLabel("Reason").fill("Asked rarely, but a wrong answer here is costly.");
  await dialog.getByRole("button", { name: "Create candidate" }).click();
  await expect(page.getByText(/^C-\d+ created from HIST-\d+$/)).toBeVisible();
});
