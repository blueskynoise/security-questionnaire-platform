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

test("past answers are closed until an administrator opens them explicitly", async () => {
  const nav = page.getByRole("navigation", { name: "Primary" });
  await nav.getByRole("link", { name: "Imports" }).click();
  const gate = page.getByRole("heading", { name: "You don't have access to past answers yet" });
  await expect(gate.or(page.getByText("Drop past questionnaires anywhere"))).toBeVisible();
  if (!(await gate.isVisible())) return; // re-run against a granted workspace
  await bothThemes(page, "imports-closed");
  await page.getByRole("button", { name: "Give me access" }).click();
  await expect(page.getByText("Drop past questionnaires anywhere")).toBeVisible();
  // Restricted wording stays closed: it is a second, separate permission.
  await page.goto("/settings/people");
  await page.getByRole("table").getByRole("button", { name: ADMIN.name }).click();
  await expect(page.getByLabel(/^Historical curation/)).toBeChecked();
  await expect(page.getByLabel(/^Restricted content/)).not.toBeChecked();
  await page.getByLabel(/^Restricted content/).check();
  await page.getByRole("button", { name: "Save changes" }).click();
  await expect(page.getByText(`${ADMIN.name} updated.`)).toBeVisible();
});

test("files are described before anything is stored", async () => {
  await page.goto("/imports");
  await bothThemes(page, "imports-empty");
  const files = readdirSync(path.join(corpus, "files")).map((f) => path.join(corpus, "files", f));
  await page.getByLabel("Files to import").setInputFiles(files);
  await expect(page.getByRole("heading", { name: /^\d+ files ready to import$/ })).toBeVisible();
  await expect(page.getByText(/can't be read yet \(.*PDF.*\)/)).toBeVisible();
  await page.getByText(/^\d+ files? inside/).first().click(); // what a ZIP holds, read here in the browser
  await bothThemes(page, "imports-chosen");
  const before = await (await page.request.get("/api/history/batches")).json();
  expect(before).toEqual([]);
  // The suggested name can be kept; here it is changed.
  await expect(page.getByLabel("Name", { exact: true })).toHaveValue(/^Past questionnaires, /);
  await page.getByLabel("Name", { exact: true }).fill("2024–2026 questionnaires (synthetic)");
  await page.getByRole("button", { name: /^Import \d+ files$/ }).click();
  await expect(page).toHaveURL(/\/imports\/[0-9a-f-]+$/);
});

test("recognizable layouts import without help; only the pricing sheet needs a person", async () => {
  await expect(page.getByText(/^[\d,]+ past answers from \d+ questionnaires$/)).toBeVisible({ timeout: 120_000 });
  const needs = page.getByRole("region", { name: "1 file needs you" });
  await expect(needs).toContainText("pricing_sheet.csv");
  await expect(needs).toContainText("No column looks like questions");
  await page.getByText(/^\d+ files without answers$/).click();
  const without = page.locator("details", { hasText: "files without answers" });
  await expect(without.locator("li", { hasText: "copy_of_" })).toContainText("The same file as");
  await expect(without.locator("li", { hasText: "legacy_questionnaire.pdf" })).toContainText("Can't be read");
  await page.getByText("Import details", { exact: true }).click();
  await expect(page.getByText("Every file and every row is in exactly one place, and the totals agree.")).toBeVisible();
  await bothThemes(page, "import-done");
});

test("customers are taken from the file names only when a person agrees", async () => {
  const first = page.getByLabel(/^Customer of /).first();
  await expect(first).toHaveValue("");
  await page.getByRole("button", { name: "Use these names" }).click();
  await expect(page.getByText(/^Customers set for \d+ questionnaires\.$/)).toBeVisible();
  await expect(first).not.toHaveValue("");
});

test("a file that isn't a questionnaire is left out with a reason, and can come back", async () => {
  await page.getByRole("link", { name: "Choose columns" }).click();
  await expect(page.getByRole("heading", { name: "Choose columns for pricing_sheet.csv" })).toBeVisible();
  await bothThemes(page, "import-choose-columns");
  await page.getByRole("button", { name: "Back to the import" }).click();
  const leave = async () => {
    await page.getByRole("region", { name: "1 file needs you" }).getByRole("button", { name: "Leave out" }).click();
    await page.getByRole("dialog").getByLabel("Note (optional)").fill("Prices, not questions");
    await page.getByRole("dialog").getByRole("button", { name: "Leave out" }).click();
    await expect(page.getByRole("region", { name: "1 file needs you" })).toHaveCount(0);
  };
  await leave();
  const row = page.locator("details", { hasText: "files without answers" }).locator("li", { hasText: "pricing_sheet.csv" });
  if (!(await row.isVisible())) await page.getByText(/^\d+ files without answers$/).click();
  await expect(row).toContainText("It isn't a questionnaire: Prices, not questions");
  await row.getByRole("button", { name: "Bring back" }).click();
  await expect(page.getByRole("region", { name: "1 file needs you" })).toBeVisible({ timeout: 30_000 });
  await leave();
  await page.getByRole("link", { name: "Imports", exact: true }).first().click();
  const listed = page.getByRole("link", { name: /2024–2026 questionnaires/ });
  await expect(listed).toContainText(/answers from \d+ questionnaires/);
  await expect(listed).not.toContainText(/needs? you/);
  await bothThemes(page, "imports-list");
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
  await page.getByRole("button", { name: "Build answer library" }).click();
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
