import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { mkdirSync, mkdtempSync, readdirSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { hold } from "./hold";

// M3 journey at realistic volume: a generated synthetic corpus of 50 past questionnaires (about 4,700
// answers, seven template layouts, copies, revisions, a duplicate file, a ZIP and unsupported, malformed
// and hostile files) uploaded through the browser, recognizable layouts imported without confirmation, the
// answer library built from it, and its decisions made from the keyboard. axe runs in both themes on every screen.
test.describe.configure({ mode: "serial" });
test.skip(process.env.SQP_E2E_ENVIRONMENT === "demo", "production journey; demo runs demo.spec.ts");
test.setTimeout(240_000);
test.use({ actionTimeout: 15_000 });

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
  const gate = page.getByRole("heading", { name: "You don't have access to past answers yet" });
  const search = page.getByLabel("Search past questions and answers");
  await nav.getByRole("link", { name: "Past answers" }).click();
  await expect(gate.or(search)).toBeVisible();
  if (!(await gate.isVisible())) return; // re-run against a granted workspace
  await bothThemes(page, "imports-closed");
  await page.getByRole("button", { name: "Give me access" }).click();
  await expect(search).toBeVisible();
  await page.getByRole("link", { name: "Import past answers" }).click();
  await expect(page.getByText("Drop past questionnaires anywhere")).toBeVisible();
  // Restricted wording stays closed: it is a second, separate permission.
  await page.goto("/settings/people");
  await page.getByRole("table").getByRole("button", { name: ADMIN.name }).click();
  await expect(page.getByLabel(/^Past answers and the decisions/)).toBeChecked();
  await expect(page.getByLabel(/^Restricted content/)).not.toBeChecked();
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

test("one action turns past answers into decisions and accounts for every sentence", async () => {
  await page.getByRole("navigation", { name: "Primary" }).getByRole("link", { name: "Past answers" }).click();
  await page.getByRole("link", { name: "Analysis history" }).click();
  await page.getByRole("button", { name: "Build answer library" }).click();
  await expect(page.getByRole("link", { name: /^Review \d+ decisions$/ })).toBeVisible({ timeout: 180_000 });
  await expect(page.getByRole("heading", { name: "Where every sentence went" })).toBeVisible();
  await expect(page.getByText("The numbers don't add up")).toHaveCount(0);
  await bothThemes(page, "past-answers-analysis");
});

const question = () => page.locator("article h2");
const decisions = () => page.getByRole("listbox");
/** The page has moved on to another decision, and it has loaded. */
const movedFrom = async (before: string) => {
  await expect(question()).not.toHaveText(before);
  await page.waitForLoadState("networkidle");
};

test("decisions resting on restricted answers are set apart, with the way to open them", async () => {
  await page.getByRole("link", { name: /^Review \d+ decisions$/ }).click();
  await expect(page.getByRole("heading", { name: "Review", exact: true })).toBeVisible();
  const count = async (name: RegExp) => Number(((await page.getByRole("button", { name }).textContent()) ?? "").replace(/\D/g, ""));
  const before = { open: await count(/^To decide/), restricted: await count(/^Restricted/) };
  await page.getByRole("button", { name: /^Restricted/ }).click();
  const notice = page.getByRole("note").filter({ hasText: "This takes access to restricted content" });
  await expect(notice).toBeVisible();
  await expect(page.getByRole("button", { name: /^(Save|Add to library)$/ })).toHaveCount(0);
  await bothThemes(page, "review-restricted", false);
  await notice.getByRole("button", { name: "Give me access" }).click();
  await expect(page.getByText("This takes access to restricted content")).toHaveCount(0);
  await expect(async () => {
    const now = { open: await count(/^To decide/), restricted: await count(/^Restricted/) };
    expect(now.open).toBeGreaterThan(before.open);
    expect(now.open + now.restricted).toBe(before.open + before.restricted);
  }).toPass();
  await page.getByRole("button", { name: /^To decide/ }).click();
});

test("a decision shows its evidence first, and is made, undone and made again from the keyboard", async () => {
  await page.getByLabel("Kind of decision").selectOption("ready");
  await expect(decisions().getByRole("option").first()).toContainText("Ready to confirm");
  await expect(question()).toBeVisible();
  await bothThemes(page, "review-ready", false);

  // The past answers come before the confirmations, and neither confirmation is made for the person.
  const quote = await page.locator("article li button[aria-expanded]").first().boundingBox();
  const accurate = page.getByLabel("Accurate today");
  expect(quote!.y).toBeLessThan((await accurate.boundingBox())!.y);
  await expect(accurate).not.toBeChecked();
  await expect(page.getByLabel(/^OK to share/)).not.toBeChecked();
  await expect(page.getByRole("button", { name: "Save", exact: true })).toBeVisible();

  const first = (await question().textContent())!;
  await page.keyboard.press("a");
  await page.keyboard.press("s");
  // Nobody has said who may see it, and the product doesn't assume it.
  await expect(page.getByText("Say who may see it.")).toBeVisible();
  await expect(page.getByRole("button", { name: "Add to library" })).toBeDisabled();
  await page.getByText("Anyone", { exact: true }).click();
  await page.keyboard.press("s");
  await expect(page.getByRole("button", { name: "Add to library" })).toBeEnabled();
  await page.keyboard.press("Control+Enter");
  await expect(page.getByText(/^KN-\d+ added, ready for answers\.$/)).toBeVisible();
  await movedFrom(first);

  await page.keyboard.press("u");
  await expect(page.getByText("Undone. It is open again.")).toBeVisible();
  await expect(question()).toHaveText(first);
  await page.waitForLoadState("networkidle");
  await page.getByText("Anyone", { exact: true }).click();
  await page.keyboard.press("a");
  await page.keyboard.press("s");
  await page.keyboard.press("Control+Enter");
  await movedFrom(first);
  await expect(page.getByRole("button", { name: /^Decided 1$/ })).toBeVisible();
});

test("statements that disagree can't both be added for the same thing", async () => {
  await page.getByLabel("Kind of decision").selectOption("conflict");
  await expect(decisions().getByRole("option").first()).toContainText("Conflicting answers");
  await expect(page.locator("article").getByText("Conflicting answers")).toBeVisible();
  await page.waitForLoadState("networkidle");
  const before = (await question().textContent())!;
  // Nothing is picked in advance, and the keyboard can't confirm an empty choice.
  await expect(page.getByText("Pick what is true today.", { exact: false }).first()).toBeVisible();
  await page.keyboard.press("Control+Enter");
  await expect(question()).toHaveText(before);
  await page.keyboard.press("1");
  await page.keyboard.press("2");
  await expect(page.getByText(/would both apply to the same thing/)).toBeVisible();
  await expect(page.getByRole("button", { name: "Save", exact: true })).toBeDisabled();
  await bothThemes(page, "review-conflict", false);
  await page.keyboard.press("2");
  await page.keyboard.press("e");
  const wording = page.getByLabel("Wording in the library").first();
  await expect(wording).toBeFocused();
  await wording.fill(`${await wording.inputValue()} Confirmed in the browser test.`);
  await page.keyboard.press("Control+Enter");
  await expect(page.getByText(/^KN-\d+ saved as a draft\.$/)).toBeVisible();
  await movedFrom(before);
});

test("a statement marked as restricted leaves its decision, and comes back beside what it disagrees with", async () => {
  await page.getByLabel("Kind of decision").selectOption("conflict");
  await expect(page.locator("article").getByText("Conflicting answers")).toBeVisible();
  await page.waitForLoadState("networkidle");
  const statements = page.getByRole("button", { name: /^More for statement \d+$/ });
  const all = await statements.count();
  expect(all).toBeGreaterThan(1);
  await statements.first().click();
  await page.getByRole("menuitem", { name: "Mark as restricted…" }).click();
  const marked = page.waitForResponse((r) => r.url().endsWith("/restriction"));
  await page.getByRole("dialog").getByRole("button", { name: "Mark as restricted" }).click();
  const apart = ((await (await marked).json()) as { decision: { id: string } }).decision.id;
  await expect(page.getByRole("dialog")).toHaveCount(0);
  // With it goes whatever else rests on the same past answer, and comes back with it below.
  await expect.poll(() => statements.count()).toBeLessThan(all);
  expect(await statements.count()).toBeGreaterThan(0);
  const decision = new URL(page.url()).searchParams.get("topic"); // still the same one, wherever it ranks now

  await page.goto(`/review?view=kept_out&topic=${apart}`);
  await statements.first().click();
  await page.getByRole("menuitem", { name: "Not restricted after all…" }).click();
  await page.getByRole("dialog").getByLabel("Why is it safe?").fill("It is on the public web site.");
  await page.getByRole("dialog").getByRole("button", { name: "Lift the restriction" }).click();
  await expect(statements).toHaveCount(all);
  await expect(page.locator("article").getByText("Conflicting answers")).toBeVisible();
  expect(new URL(page.url()).searchParams.get("topic")).toBe(decision);

  // The decision it had meanwhile is gone, and an old link to it says so.
  await page.goto(`/review?topic=${apart}`);
  await expect(page.getByRole("heading", { name: "This decision was replaced" })).toBeVisible();
  await page.getByRole("button", { name: "Go to the next one" }).click();
  await expect(question()).toBeVisible();
});

test("several answers to one question are one decision, and none of them is picked for the person", async () => {
  await page.getByLabel("Kind of decision").selectOption("choice");
  await expect(decisions().getByRole("option").first()).toContainText("Several answers");
  await expect(page.locator("article").getByText(/they may not all be true\. Pick the ones that are\./)).toBeVisible();
  await page.waitForLoadState("networkidle");
  const before = (await question().textContent())!;
  await page.keyboard.press("Control+Enter");
  await expect(question()).toHaveText(before);
  await bothThemes(page, "review-choice", false);
  // More than one of them can be true, so picking two is fine.
  await page.keyboard.press("1");
  await page.keyboard.press("2");
  await expect(page.getByText(/would both apply to the same thing/)).toHaveCount(0);
  await expect(page.getByLabel(/^Accurate today/)).toHaveCount(2);
  await page.getByLabel("Kind of decision").selectOption({ index: 0 });
});

test("when past answers are not in the library yet, Review says so and leads to the update", async () => {
  const library = /\/api\/history\/library$/;
  await page.route(library, async (route) => {
    const response = await route.fetch();
    await route.fulfill({ response, json: { ...((await response.json()) as object), behind: true } });
  });
  await page.goto("/review");
  const note = page.getByRole("note").filter({ hasText: "New past answers are not in here yet." });
  await note.getByRole("link", { name: "Update answer library" }).click();
  await expect(page.getByRole("button", { name: "Update answer library" })).toBeVisible();
  await page.unrouteAll({ behavior: "ignoreErrors" }); // one may be on its way
  await page.goto("/review");
  await expect(question()).toBeVisible();
  await expect(note).toHaveCount(0);
});

test("an undo that is confirmed late leaves people where they went, and can show what it opened", async () => {
  const before = (await question().textContent())!;
  await page.keyboard.press("l");
  await expect(page.getByText("Moved to Later.")).toBeVisible();
  await movedFrom(before);
  const arrives = await hold(page, /\/reopen$/);
  await page.keyboard.press("u");
  await page.getByRole("navigation", { name: "Primary" }).getByRole("link", { name: "Past answers" }).click();
  await expect(page.getByRole("heading", { name: "Past answers", level: 1 })).toBeVisible();
  await arrives();
  const said = page.getByRole("status").filter({ hasText: "Undone. It is open again." });
  await expect(said).toBeVisible();
  await expect(page).toHaveURL(/\/past-answers/);
  await said.getByRole("button", { name: "Show" }).click();
  await expect(question()).toHaveText(before);
  await page.waitForLoadState("networkidle");
});

test("a decision can wait, for later or for someone", async () => {
  let before = (await question().textContent())!;
  await page.keyboard.press("l");
  await expect(page.getByText("Moved to Later.")).toBeVisible();
  await movedFrom(before);
  before = (await question().textContent())!;
  await page.keyboard.press("q");
  const dialog = page.getByRole("dialog", { name: "Ask someone who knows" });
  await expect(dialog.getByLabel("Question")).toHaveValue(/What is true today/);
  // A list of people with an account, when there are any, and a name for everyone else.
  await dialog.getByRole("textbox", { name: /^(Whom are you asking\?|Their name)$/ }).fill("the infrastructure lead");
  await axe(page, "ask dialog");
  await dialog.getByRole("button", { name: "Wait for the answer" }).click();
  await movedFrom(before);
  await page.getByRole("button", { name: "Waiting 1" }).click();
  await expect(question()).toHaveText(before);
  await expect(page.getByText("Asked the infrastructure lead.").first()).toBeVisible();
  await page.getByRole("button", { name: /^To decide/ }).click();
  await expect(question()).not.toHaveText(before);
});

test("several decisions are set aside at once, never approved at once; every one is reachable", async () => {
  await page.waitForLoadState("networkidle");
  await decisions().focus();
  await page.keyboard.press("x");
  await page.keyboard.press("j");
  await page.keyboard.press("x");
  await expect(page.getByRole("button", { name: "Clear selection (2)" })).toBeVisible();
  const bar = page.getByRole("region", { name: "Decisions" });
  await expect(bar.getByRole("button", { name: /approve|add to library|accurate/i })).toHaveCount(0);
  await bar.getByRole("button", { name: "Decide later" }).click();
  await expect(page.getByText("2 decisions moved to Later.")).toBeVisible();
  await expect(page.getByRole("button", { name: "Later 3" })).toBeVisible();
  // `u` takes back the group, not a decision made before it.
  await decisions().focus();
  await page.keyboard.press("u");
  await expect(page.getByRole("button", { name: "Later 1" })).toBeVisible();
  await expect(page.getByRole("button", { name: /^Waiting 1$/ })).toBeVisible();

  const total = Number(((await page.getByRole("button", { name: /^To decide/ }).textContent()) ?? "").replace(/\D/g, ""));
  expect(total).toBeGreaterThan(200);
  await expect(async () => {
    await decisions().evaluate((el) => el.scrollTo(0, el.scrollHeight));
    await expect(decisions().getByRole("option")).toHaveCount(total, { timeout: 500 });
  }).toPass();
  await decisions().getByRole("option").last().click();
  await expect(page.getByText(`${total} of ${total}`)).toBeVisible();
});

test("search finds past answers once per wording, and keeps its words when coming back", async () => {
  await page.getByRole("navigation", { name: "Primary" }).getByRole("link", { name: "Past answers" }).click();
  await page.getByLabel("Search past questions and answers").fill("backup retention");
  await expect(page.getByText(/^\d+ past answers? in \d+ wordings?$/)).toBeVisible();
  await expect(page).toHaveURL(/q=backup(\+|%20)retention/);
  // Who was told this, and when.
  await page.getByRole("button", { name: /questionnaires, / }).first().click();
  await expect(page).toHaveURL(/said=/);
  await bothThemes(page, "past-answers-search", false);
  await page.getByRole("navigation", { name: "Primary" }).getByRole("link", { name: "Answer library" }).click();
  await page.goBack();
  await expect(page.getByLabel("Search past questions and answers")).toHaveValue("backup retention");
});

test("a rare past answer can be suggested for review", async () => {
  await page.getByLabel("Search past questions and answers").fill("");
  await expect(page).not.toHaveURL(/q=/);
  const rare = page.waitForResponse((r) => r.url().includes("coverage=history_only"));
  await page.getByLabel("Which answers").selectOption("rare");
  await rare;
  await expect(page).toHaveURL(/show=rare$/);
  const suggest = page.getByRole("menuitem", { name: "Suggest for review…" });
  const menus = page.getByRole("button", { name: /^Actions for HIST-/ });
  await expect(menus.first()).toBeVisible();
  // Restricted answers can't be suggested, so take the first one that can.
  for (let i = 0; i < (await menus.count()); i++) {
    await menus.nth(i).click();
    await expect(page.getByRole("menu")).toBeVisible();
    if (await suggest.count()) break;
    await page.keyboard.press("Escape");
    await expect(page.getByRole("menu")).toHaveCount(0);
  }
  await suggest.click();
  const dialog = page.getByRole("dialog", { name: "Suggest for review" });
  await dialog.getByLabel("Why it matters").selectOption("high_risk");
  await dialog.getByLabel("Note for the reviewer").fill("Asked rarely, but a wrong answer here is costly.");
  await dialog.getByRole("button", { name: "Add to Review" }).click();
  await expect(page.getByText("Added to Review.")).toBeVisible();
});

test("one search reaches past answers, decisions and questionnaires from anywhere", async () => {
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Overview" })).toBeVisible();
  await page.keyboard.press("Control+k");
  const palette = page.getByRole("dialog", { name: "Search" });
  await page.keyboard.type("backup retention");
  await expect(palette.getByText("Past answers", { exact: true })).toBeVisible();
  await expect(palette.getByRole("option").first()).toBeVisible();
  await bothThemes(page, "search-everything", false);
  await palette.getByRole("option", { name: /^All \d+ past answers$/ }).click();
  await expect(page).toHaveURL(/\/past-answers\?q=backup/);
  await expect(page.getByText(/^\d+ past answers? in \d+ wordings?$/)).toBeVisible();
  // Words nobody used say so instead of showing an empty box.
  await page.keyboard.press("Control+k");
  await page.keyboard.type("zzqx");
  await expect(palette.getByRole("status")).toContainText("Nothing mentions");
  await page.keyboard.press("Escape");
});

test("while answering, what was said before is one tab away and becomes a draft, never an approved answer", async () => {
  const token = decodeURIComponent((await page.context().cookies()).find((c) => c.name === "sqp_csrf")!.value);
  const headers = { "X-SQP-Client": "web", "X-CSRF-Token": token };
  const qn = (await (await page.request.post("/api/questionnaires", { headers, data: { title: "New review (synthetic)", customer_name: "Fictional Insurer" } })).json()) as { id: string };
  const made = await page.request.post(`/api/questionnaires/${qn.id}/questions/bulk`, { headers, data: { questions: [{ text: "How long do you keep backups?" }] } });
  expect(made.ok()).toBe(true);
  await page.goto(`/questionnaires/${qn.id}`);
  await page.getByRole("main").getByRole("button", { name: "Past answers", exact: true }).click();
  const panel = page.getByRole("region", { name: "Past answers to this question" });
  await expect(panel.getByText("What was said before. Check that it is still true.")).toBeVisible();
  await bothThemes(page, "editor-past-answers", false);
  await panel.getByRole("button", { name: "Start from this" }).first().click();
  const box = page.getByRole("textbox", { name: "Answer" });
  await expect(box).toHaveValue(/backup/i);
  await expect(page.getByText("All changes saved")).toBeVisible();
  // Undo takes it out again although it has been saved meanwhile, but never what was written since.
  await page.getByRole("button", { name: "Undo", exact: true }).click();
  await expect(box).toHaveValue("");
  await expect(page.getByText("All changes saved")).toBeVisible();
  await panel.getByRole("button", { name: "Start from this" }).first().click();
  await expect(box).toHaveValue(/backup/i);
  await box.press("End");
  await box.pressSequentially(" Checked today.");
  await page.getByRole("button", { name: "Undo", exact: true }).click();
  await expect(page.getByText("You have changed the answer since, so nothing was taken out.")).toBeVisible();
  await expect(box).toHaveValue(/backup.* Checked today\.$/is);
  await expect(page.getByText("All changes saved")).toBeVisible();
  // Nor does it reach into an approved answer.
  await box.fill("");
  await expect(page.getByText("All changes saved")).toBeVisible();
  await panel.getByRole("button", { name: "Start from this" }).first().click();
  const undo = page.getByRole("status").filter({ hasText: "Added to your draft" }).last().getByRole("button", { name: "Undo" });
  await page.keyboard.press("Control+Enter");
  await expect(page.getByText(/approved\. Every question is resolved\./)).toBeVisible();
  await undo.click();
  await expect(page.getByText("This question has been decided since, so nothing was taken out.")).toBeVisible();
  await page.getByRole("button", { name: "Reopen", exact: true }).click();
  await expect(page.getByRole("button", { name: "Reopen", exact: true })).toHaveCount(0);
  const q = ((await (await page.request.get(`/api/questionnaires/${qn.id}/questions`)).json()) as { status: string; current: { text: string; citations?: unknown[] } }[])[0]!;
  expect(q.status).toBe("drafted");
  // Back in the palette, this is where to continue.
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Overview" })).toBeVisible();
  await page.keyboard.press("Control+k");
  await expect(page.getByRole("option", { name: /New review \(synthetic\)/ })).toBeVisible();
  await page.keyboard.press("Escape");
});

test("the Overview says what needs a person, where to go on and what comes up", async () => {
  await page.goto("/");
  const needs = page.getByRole("region", { name: "Needs you" });
  await expect(needs.getByRole("link").first()).toBeVisible();
  // The review opened in the previous test, at the question it was left at.
  const resume = page.getByRole("region", { name: "Continue where you left off" });
  await expect(resume).toContainText("New review (synthetic)");
  await bothThemes(page, "overview-mature");
  await needs.getByRole("link", { name: /drafted answer/ }).click();
  await expect(page).toHaveURL(/\/questionnaires\/.*filter=drafted/);
  await page.goto("/");
  await resume.getByRole("link").first().click();
  await expect(page).toHaveURL(/\/questionnaires\/.*q=/);
});
