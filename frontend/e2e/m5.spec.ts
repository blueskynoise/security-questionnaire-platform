import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import { mkdirSync } from "node:fs";

// M5 journey with the deterministic test provider (no network, no cost): an administrator configures a
// provider, authorizes it and the data in the AI processing settings, drafts every unresolved question,
// reads why each one was drafted or left unresolved, and finds the drafts waiting for a person — never
// approved. axe runs in both themes on the new screens. All data is synthetic.
test.describe.configure({ mode: "serial" });
test.skip(process.env.SQP_E2E_ENVIRONMENT === "demo", "production journey; demo runs demo.spec.ts");
test.setTimeout(180_000);

const ADMIN = { name: "E2E Admin", email: "admin@e2e.test", password: "e2e owner passphrase 1" };
const SHOTS = process.env.SQP_SCREENSHOTS;
type AxePage = ConstructorParameters<typeof AxeBuilder>[0]["page"];
let page: Page;

async function axe(p: Page, label: string) {
  const results = await new AxeBuilder({ page: p as unknown as AxePage }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"]).analyze();
  const summary = results.violations.map((v) => `${v.id} (${v.impact}): ${v.nodes.map((n) => n.target.join(" ")).slice(0, 3).join(", ")}`);
  expect(summary, `axe violations on ${label}`).toEqual([]);
}

async function bothThemes(p: Page, label: string) {
  for (const theme of ["light", "dark"] as const) {
    await p.evaluate((t) => {
      document.documentElement.dataset.theme = t;
    }, theme);
    await p.waitForTimeout(250);
    await axe(p, `${label} (${theme})`);
    if (SHOTS) {
      mkdirSync(SHOTS, { recursive: true });
      await p.screenshot({ path: `${SHOTS}/m5-${label.replace(/\W+/g, "-")}-${theme}.png`, fullPage: true });
    }
  }
  await p.evaluate(() => {
    document.documentElement.dataset.theme = "light";
  });
}

async function call<T = Record<string, unknown>>(method: string, url: string, data?: unknown): Promise<T> {
  const cookies = await page.context().cookies();
  const token = cookies.find((c) => c.name === "sqp_csrf")?.value ?? "";
  const r = await page.request.fetch(url, { method, data, headers: { "X-SQP-Client": "web", "X-CSRF-Token": decodeURIComponent(token) } });
  expect(r.ok(), `${method} ${url}: ${await r.text()}`).toBeTruthy();
  return (await r.json().catch(() => ({}))) as T;
}

const STATEMENT = "Backups of the E2E synthetic service are encrypted with AES-256 and kept for 35 days.";
let qnId = "";

test.beforeAll(async ({ browser }) => {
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

test("seed approved knowledge and a live questionnaire (synthetic)", async () => {
  const me = await call<{ person: { id: string } }>("GET", "/api/auth/session");
  await call("PATCH", `/api/people/${me.person.id}`, { curation_access: true, restricted_access: false, processing_access: true });
  const item = await call<{ id: string }>("POST", "/api/knowledge", { statement: STATEMENT, applicability: "general", disclosure: "external" });
  for (const kind of ["accuracy", "disclosure"]) {
    const d = await call<{ latest_revision_id: string }>("GET", `/api/knowledge/${item.id}`);
    await call("POST", `/api/knowledge/${item.id}/decisions`, { revision_id: d.latest_revision_id, kind, decision: "approved" });
  }
  const qn = await call<{ id: string }>("POST", "/api/questionnaires", { title: "M5 drafting review (synthetic)", customer_name: "Fictional Lender" });
  qnId = qn.id;
  await call("POST", `/api/questionnaires/${qnId}/questions`, { text: "Are backups of the E2E synthetic service encrypted, and how long are they kept?" });
  await call("POST", `/api/questionnaires/${qnId}/questions`, { text: "What is the name of your cyber insurance carrier?" });
});

test("drafting is unavailable until an administrator configures and authorizes AI", async () => {
  await page.goto(`/questionnaires/${qnId}`);
  await page.getByRole("button", { name: "Draft with AI" }).click();
  const dialog = page.getByRole("dialog", { name: "Draft answers with AI" });
  await expect(dialog.getByText("AI drafting is not available")).toBeVisible();
  await expect(dialog.getByText("You can keep answering manually.", { exact: false })).toBeVisible();
  await page.keyboard.press("Escape");
});

test("configure a provider, authorize it and the data, set limits", async () => {
  await page.goto("/settings/ai");
  await expect(page.getByRole("heading", { name: "Processing policy" })).toBeVisible();
  await expect(page.getByText("No provider configured.", { exact: false })).toBeVisible();
  await page.getByRole("button", { name: "Add provider" }).click();
  const add = page.getByRole("dialog", { name: "Add provider" });
  await add.getByLabel("Name").fill("Test provider (no AI)");
  await add.getByLabel("Provider").selectOption("deterministic");
  await add.getByLabel("Model").selectOption("deterministic-v1");
  await add.getByRole("button", { name: "Save" }).click();
  await expect(add).toBeHidden();
  await expect(page.getByText("External AI processing is disabled by the processing policy.").first()).toBeVisible();

  await page.getByLabel("Mode", { exact: true }).selectOption("authorized_sources");
  await page.getByLabel(/Test provider \(no AI\) · deterministic-v1/).check();
  await page.getByRole("button", { name: "Save policy" }).click();
  const confirm = page.getByRole("dialog", { name: "Confirm: this expands external AI processing" });
  await confirm.getByRole("button", { name: "Confirm" }).click();
  await expect(page.getByText("Ready for answer drafting.")).toBeVisible();

  for (const card of ["Live questionnaires", "Approved knowledge"]) {
    await page.locator("div", { has: page.getByRole("heading", { name: card, exact: true }) }).last().getByRole("button", { name: "Authorize all for drafting" }).click();
    await page.getByRole("dialog", { name: "Confirm: this expands external AI processing" }).getByRole("button", { name: "Confirm" }).click();
    await expect(page.getByText(/Authorized \d+; \d+ already authorized\./).first()).toBeVisible();
  }
  // A credential is reported only as configured or not; no value is ever in the page.
  await expect(page.getByRole("heading", { name: "Spending and usage limits" })).toBeVisible();
  await bothThemes(page, "ai-processing");
});

test("draft every unresolved question; drafts wait for a person", async () => {
  await page.goto(`/questionnaires/${qnId}`);
  await page.getByRole("button", { name: "Draft with AI" }).click();
  const dialog = page.getByRole("dialog", { name: "Draft answers with AI" });
  await dialog.getByLabel(/All unresolved/).check();
  await expect(dialog.getByText("Drafts are never approved or exported automatically.")).toBeVisible();
  await axe(page, "draft-dialog");
  await dialog.getByRole("button", { name: "Start drafting" }).click();
  // The worker drafts in the background; the list refreshes as questions finish.
  const list = page.getByRole("listbox");
  await expect(list.getByText("AI draft", { exact: true })).toBeVisible({ timeout: 60_000 });
  await expect(list.getByText("No knowledge", { exact: true })).toBeVisible();

  await list.getByText("Are backups of the E2E synthetic service encrypted", { exact: false }).click();
  await page.getByRole("group", { name: "Panel" }).getByRole("button", { name: "AI", exact: true }).click();
  const panel = page.getByRole("region", { name: "AI drafting result" });
  await expect(panel.getByText("AI draft saved")).toBeVisible();
  await expect(panel.getByText(STATEMENT)).toBeVisible();
  await expect(page.getByRole("region", { name: "Answer" }).getByText("Drafted", { exact: true }).first()).toBeVisible();

  await list.getByText("cyber insurance carrier", { exact: false }).click();
  await expect(panel.getByText("Not enough knowledge")).toBeVisible();
  await bothThemes(page, "workspace-ai-result");

  const questions = await call<{ status: string }[]>("GET", `/api/questionnaires/${qnId}/questions`);
  expect(questions.filter((q) => q.status === "approved")).toHaveLength(0);
});
