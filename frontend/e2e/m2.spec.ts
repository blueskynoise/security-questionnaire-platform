import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import { mkdirSync, writeFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

// M2 journey on fictional templates: import a customer's CSV, confirm its structure, answer and approve
// from the keyboard, survive a concurrent edit, bulk-approve, export into the original template, and
// reuse the recognized template on the next file. axe runs in both themes on every screen.
test.describe.configure({ mode: "serial" });
test.skip(process.env.SQP_E2E_ENVIRONMENT === "demo", "production journey; demo runs demo.spec.ts");

const ADMIN = { name: "E2E Admin", email: "admin@e2e.test", password: "e2e owner passphrase 1" };
const TEMPLATES = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../../backend/tests/fixtures/csv/templates");
const SHOTS = process.env.SQP_SCREENSHOTS;
type AxePage = ConstructorParameters<typeof AxeBuilder>[0]["page"];
let page: Page;
let workspaceUrl = "";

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
      await p.screenshot({ path: `${SHOTS}/m2-${label.replace(/\W+/g, "-")}-${theme}.png`, fullPage });
    }
  }
  await p.evaluate(() => {
    document.documentElement.dataset.theme = "light";
  });
}

async function csrf(p: Page): Promise<Record<string, string>> {
  const cookies = await p.context().cookies();
  const token = cookies.find((c) => c.name === "sqp_csrf")?.value ?? "";
  return { "X-SQP-Client": "web", "X-CSRF-Token": decodeURIComponent(token) };
}

test.beforeAll(async ({ browser }) => {
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: SHOTS ? 2 : 1 });
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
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

test("questionnaires start empty and offer the import", async () => {
  await page.getByRole("navigation", { name: "Primary" }).getByRole("link", { name: "Questionnaires" }).click();
  await expect(page.getByRole("heading", { name: "Questionnaires", exact: true })).toBeVisible();
  await expect(page.getByText("No questionnaires yet")).toBeVisible();
  await expect(page.getByText("Drop the customer's CSV file here")).toBeVisible();
  await bothThemes(page, "questionnaires-empty");
});

test("a new template's structure is proposed, checked and confirmed", async () => {
  await page.getByLabel("Questionnaire file").setInputFiles(path.join(TEMPLATES, "kestrel-assurance.csv"));
  await expect(page.getByRole("heading", { name: "kestrel-assurance.csv" })).toBeVisible();
  await expect(page.getByText("New template")).toBeVisible();
  await expect(page.getByLabel("Header row")).toHaveValue("4");
  await expect(page.getByLabel("Use of column Question")).toHaveValue("question_text");
  await expect(page.getByLabel("Use of column Response (Yes/No/N/A)")).toHaveValue("response");
  // Live counts from the server.
  const questions = page.locator("dl").getByText("Questions", { exact: true }).locator("..");
  await expect(questions).toContainText("320");
  await bothThemes(page, "confirm-structure");
  await page.getByLabel("Title").fill("Kestrel vendor security review");
  await page.getByLabel("Customer").fill("Kestrel Bank (fictional)");
  await page.getByLabel("Template name").fill("Kestrel Assurance v4.2");
  await page.getByRole("button", { name: "Confirm structure and create" }).click();
  await expect(page.getByRole("heading", { name: "Kestrel vendor security review" })).toBeVisible();
  await expect(page.getByText("0 of 320 resolved")).toBeVisible();
  workspaceUrl = page.url().split("?")[0]!;
});

test("answer and approve from the keyboard", async () => {
  const list = page.getByRole("listbox", { name: "Questions" });
  await list.focus();
  await expect(page.getByRole("listbox", { name: "Questions" }).getByRole("option", { selected: true })).toContainText("KA-0001");
  // First question: Enter edits, Esc returns, Ctrl+Enter approves and moves on. The template lists
  // allowed responses, so an explanation alone can't be approved until one is picked.
  await page.keyboard.press("Enter");
  await expect(page.getByLabel("Explanation")).toBeFocused();
  await page.keyboard.type("Passwords follow NIST SP 800-63B: 12+ characters, breach screening, no forced rotation.");
  await expect(page.getByText("Pick a response to approve.")).toBeVisible();
  await expect(page.getByRole("button", { name: /^Approve and next/ })).toBeDisabled();
  await page.keyboard.press("Escape");
  await page.keyboard.press("1");
  await expect(page.getByText("Pick a response to approve.")).toHaveCount(0);
  await page.keyboard.press("Control+Enter");
  await expect(page.getByText("1 of 320 resolved")).toBeVisible();
  await expect(page.getByRole("listbox", { name: "Questions" }).getByRole("option", { selected: true })).toContainText("KA-0002");
  // Second: pick "Yes" with 1, explain, approve.
  await page.keyboard.press("Escape");
  await page.keyboard.press("1");
  await expect(page.getByRole("radio", { name: /Yes/ })).toHaveAttribute("aria-checked", "true");
  await page.keyboard.press("Enter");
  await page.keyboard.type("SSO via SAML is enforced; local accounts are disabled.");
  await page.keyboard.press("Control+Enter");
  await expect(page.getByText("2 of 320 resolved")).toBeVisible();
  // Third: not applicable with n, which also moves on; u takes it back, n again keeps it.
  await page.keyboard.press("Escape");
  await page.keyboard.press("n");
  await expect(page.getByText("3 of 320 resolved")).toBeVisible();
  await expect(page.getByText("KA-0003 marked not applicable.")).toBeVisible();
  const target = "KA-0004";
  await expect(page.getByRole("listbox", { name: "Questions" }).getByRole("option", { selected: true })).toContainText(target);
  await page.keyboard.press("u");
  await expect(page.getByText("2 of 320 resolved")).toBeVisible();
  await expect(page.getByRole("listbox", { name: "Questions" }).getByRole("option", { selected: true })).toContainText("KA-0003");
  await page.keyboard.press("n");
  await expect(page.getByText("3 of 320 resolved")).toBeVisible();
  // Moving on keeps work: type, leave with j at once, come back.
  await expect(page.getByRole("listbox", { name: "Questions" }).getByRole("option", { selected: true })).toContainText(target);
  await page.keyboard.press("Enter");
  await page.keyboard.type("Draft kept while moving around.");
  await page.keyboard.press("Escape");
  await page.keyboard.press("j");
  await page.keyboard.press("k");
  await expect(page.getByRole("listbox", { name: "Questions" }).getByRole("option", { selected: true })).toContainText(target);
  await expect(page.getByLabel("Explanation")).toHaveValue("Draft kept while moving around.");
  await expect(page.getByText("All changes saved")).toBeVisible();
  await page.keyboard.press("?");
  await expect(page.getByRole("dialog", { name: "Keyboard shortcuts" })).toBeVisible();
  await axe(page, "keyboard help");
  await page.keyboard.press("Escape");
});

test("a concurrent edit is caught and both versions are shown", async () => {
  // Someone else saves the selected question through the API while this page still holds the old version.
  const id = new URL(page.url()).searchParams.get("q")!;
  const q = await (await page.request.get(`/api/questions/${id}/versions`)).json();
  const r = await page.request.put(`/api/questions/${id}/answer`, {
    headers: await csrf(page),
    data: { base_version_id: q[0]?.id ?? null, choice: null, text: "A colleague's wording." },
  });
  expect(r.status()).toBe(200);
  await page.getByLabel("Explanation").fill("My wording, typed without knowing.");
  await expect(page.getByText("Someone else saved a different answer")).toBeVisible();
  await expect(page.getByText("A colleague's wording.")).toBeVisible();
  await axe(page, "conflict");
  // While the edit conflicts, leaving by an in-app link or the browser's Back button asks first;
  // staying keeps the page and the edit.
  const leave = page.getByRole("dialog", { name: "Leave without the unsaved edit?" });
  await page.getByRole("navigation", { name: "Primary" }).getByRole("link", { name: "Questionnaires", exact: true }).click();
  await expect(leave).toBeVisible();
  await axe(page, "leave-guard");
  await leave.getByRole("button", { name: "Stay on this page" }).click();
  await expect(leave).toHaveCount(0);
  await page.evaluate(() => history.back());
  await expect(leave).toBeVisible();
  await leave.getByRole("button", { name: "Stay on this page" }).click();
  await expect(leave).toHaveCount(0); // shortcuts are ignored while any dialog is still in the page
  expect(new URL(page.url()).pathname).toBe(new URL(workspaceUrl).pathname);
  await expect(page.getByText("Someone else saved a different answer")).toBeVisible();
  // Approving now would approve their text while mine is on screen: refused until resolved.
  await page.keyboard.press("Control+Enter");
  await expect(page.getByText("Resolve the conflict with the other edit first.")).toBeVisible();
  await page.getByRole("button", { name: "Save mine on top of theirs" }).click();
  await expect(page.getByText("All changes saved")).toBeVisible();
  await page.getByRole("listbox", { name: "Questions" }).focus();
  const saved = page.waitForResponse((r) => r.url().endsWith(`/api/questions/${id}/answer`) && r.request().method() === "PUT");
  await page.keyboard.press("1"); // a response, so the bulk step can approve it
  expect((await saved).status()).toBe(200);
  const after = await (await page.request.get(`/api/questions/${id}/versions`)).json();
  const texts = after.map((v: { text: string }) => v.text);
  expect(texts.indexOf("My wording, typed without knowing.")).toBeLessThan(texts.indexOf("A colleague's wording."));
});

test("bulk approval of selected drafts", async () => {
  const list = page.getByRole("listbox", { name: "Questions" });
  // Draft three more answers quickly.
  for (const text of ["Quarterly access reviews.", "Hardware keys for admins.", "Logged centrally for 400 days."]) {
    await list.focus();
    await page.keyboard.press("j");
    await page.keyboard.press("1");
    await page.keyboard.press("Enter");
    await page.keyboard.type(text);
    await page.keyboard.press("Escape");
  }
  await expect(page.getByText("All changes saved")).toBeVisible();
  await page.getByRole("button", { name: /^Drafted/ }).click();
  await expect(page.getByRole("listbox", { name: "Questions" }).getByRole("option")).toHaveCount(4);
  await page.getByRole("button", { name: /Select 4 awaiting approval/ }).click();
  await bothThemes(page, "workspace-bulk", false);
  await page.getByRole("button", { name: "Approve 4" }).click();
  await expect(page.getByText("4 approved.")).toBeVisible();
  await expect(page.getByText("7 of 320 resolved")).toBeVisible();
  await page.getByRole("button", { name: /^All/ }).click();
  await bothThemes(page, "workspace", false);
});

test("export a working copy into the original template", async () => {
  await page.getByRole("button", { name: "Export" }).click();
  const dialog = page.getByRole("dialog", { name: "Export into the customer's template" });
  await expect(dialog).toBeVisible();
  await expect(dialog.getByText("Structure preserved", { exact: true })).toBeVisible();
  await expect(dialog.getByText("kestrel-assurance.WORKING-INCOMPLETE.csv")).toBeVisible();
  await expect(dialog.getByText(/Unresolved questions/)).toBeVisible();
  await expect(dialog.getByRole("heading", { name: /Changes to the file: 12 fields/ })).toBeVisible();
  await bothThemes(page, "export-dialog", false);
  await dialog.getByRole("button", { name: "Generate working copy" }).click();
  await expect(dialog.getByText("Export ready")).toBeVisible();
  const href = await dialog.getByRole("link", { name: /Download kestrel-assurance/ }).getAttribute("href");
  const file = await page.request.get(href!);
  const text = new TextDecoder("utf-8").decode(await file.body());
  expect(text).toContain("SSO via SAML is enforced; local accounts are disabled.");
  expect(text).not.toContain("A colleague's wording.");
  // Completed is refused while questions are unresolved.
  await dialog.getByLabel(/Completed/).check();
  await expect(dialog.getByRole("button", { name: "Generate completed file" })).toBeDisabled();
  await dialog.getByLabel(/Did kestrel-assurance/).first().selectOption("accepted");
  await expect(page.getByText("Outcome recorded.")).toBeVisible();
  await page.keyboard.press("Escape");
});

test("every workspace action is reachable from the keyboard alone", async () => {
  await page.goto(`${workspaceUrl}?filter=unresolved`);
  await expect(page.getByRole("listbox", { name: "Questions" }).getByRole("option", { selected: true })).toBeVisible();
  const kb = page.keyboard;
  const tabTo = async (name: RegExp) => {
    for (let i = 0; i < 60; i++) {
      await kb.press("Tab");
      const label = await page.evaluate(() => (document.activeElement?.textContent ?? "") + (document.activeElement?.getAttribute("aria-label") ?? ""));
      if (name.test(label)) return;
    }
    throw new Error(`could not reach ${name} with Tab`);
  };
  // Search is "/", Esc leaves it for the list.
  await kb.press("/");
  await expect(page.getByLabel("Search questions")).toBeFocused();
  await kb.press("Escape");
  await expect(page.getByRole("listbox", { name: "Questions" })).toBeFocused();
  // Draft two answers and select both with x, then approve the selection with Shift+A.
  const first = (await page.getByRole("listbox", { name: "Questions" }).getByRole("option", { selected: true }).textContent())!.slice(0, 7);
  await kb.press("1");
  await kb.press("Enter");
  await kb.type("Keyboard-only answer one.");
  await kb.press("Escape");
  await kb.press("x");
  await kb.press("j");
  await kb.press("2");
  await kb.press("Enter");
  await kb.type("Keyboard-only answer two.");
  await kb.press("Escape");
  await kb.press("x");
  await expect(page.locator('[role="option"][aria-checked="true"]')).toHaveCount(2);
  await expect(page.getByText("All changes saved")).toBeVisible();
  await kb.press("Shift+A");
  await expect(page.getByText("2 approved.")).toBeVisible();
  // Restricted with t, which moves on; k goes back and r reopens it. Versions with v; copy with c.
  await page.getByRole("listbox", { name: "Questions" }).focus();
  await expect(page.getByRole("listbox", { name: "Questions" }).getByRole("option", { selected: true })).toContainText("Open");
  const marked = (await page.getByRole("listbox", { name: "Questions" }).getByRole("option", { selected: true }).textContent())!.slice(0, 7);
  expect(first).toMatch(/^KA-/);
  expect(marked).not.toBe(first);
  await kb.press("t");
  await expect(page.getByText(`${marked} marked restricted.`)).toBeVisible();
  await expect(page.getByRole("listbox", { name: "Questions" }).getByRole("option", { selected: true })).not.toContainText(marked);
  await kb.press("u");
  await expect(page.getByRole("listbox", { name: "Questions" }).getByRole("option", { selected: true })).toContainText(marked);
  await expect(page.getByRole("listbox", { name: "Questions" }).getByRole("option", { selected: true })).toContainText("Open");
  const panel = page.getByRole("group", { name: "Panel" });
  await kb.press("v");
  await expect(panel.getByRole("button", { name: "Details", exact: true })).toHaveAttribute("aria-pressed", "true");
  await kb.press("v");
  await expect(panel).toHaveCount(0);
  await kb.press("]");
  await expect(panel).toBeVisible();
  await kb.press("c");
  await expect(page.getByText(/Nothing to copy yet|Answer copied/)).toBeVisible();
  // Header actions are ordinary buttons and a menu in the tab order.
  await tabTo(/^More actions$/);
  await kb.press("Enter");
  await expect(page.getByRole("menu")).toBeVisible();
  await expect(page.getByRole("menuitem", { name: "Edit details" })).toBeFocused();
  await kb.press("ArrowDown");
  await expect(page.getByRole("menuitem", { name: "Add follow-up questions" })).toBeFocused();
  await kb.press("Enter");
  const adding = page.getByRole("dialog", { name: "Add follow-up questions" });
  await expect(adding).toBeVisible();
  await kb.type("Follow-up sent by email: who owns the vendor risk register?");
  await tabTo(/^Add question$/);
  await kb.press("Enter");
  await expect(adding).toHaveCount(0);
  await expect(page.getByRole("listbox", { name: "Questions" }).getByRole("option", { selected: true })).toContainText("who owns the vendor risk register");
  await page.getByRole("listbox", { name: "Questions" }).focus();
  await tabTo(/^Export$/);
  await kb.press("Enter");
  await expect(page.getByRole("dialog", { name: "Export into the customer's template" })).toBeVisible();
  await kb.press("Escape");
  await expect(page.getByRole("dialog")).toHaveCount(0);
});

test("the same template is recognized next time with nothing to confirm", async () => {
  await page.goto("/questionnaires");
  await page.getByRole("button", { name: "Import file" }).click();
  await page.getByLabel("Questionnaire file").setInputFiles(path.join(TEMPLATES, "kestrel-assurance.csv"));
  await expect(page.getByText("Recognized: Kestrel Assurance v4.2")).toBeVisible();
  await bothThemes(page, "import-recognized");
  await page.getByRole("button", { name: "Create questionnaire" }).click();
  await expect(page.getByText("0 of 320 resolved")).toBeVisible();
  await page.goto("/questionnaires");
  await expect(page.getByRole("link", { name: "Kestrel vendor security review" })).toBeVisible();
  await bothThemes(page, "questionnaires-list");
});

test("a 2,405-question template stays responsive", async () => {
  await page.goto("/questionnaires");
  await page.getByRole("button", { name: "Import file" }).click();
  await page.getByLabel("Questionnaire file").setInputFiles(path.join(TEMPLATES, "tamarack-supplier-assessment.csv"));
  await expect(page.getByText("New template")).toBeVisible();
  // The first "Comments" column holds the customer's notes; the second is for the vendor's explanation.
  await page.getByLabel("Use of column Comments").first().selectOption("vendor_metadata");
  await page.getByLabel("Use of column Comments").nth(1).selectOption("explanation");
  await page.getByLabel(/Write answers into Comments/).check();
  const questions = page.locator("dl").getByText("Questions", { exact: true }).locator("..");
  await expect(questions).toContainText("2405");
  await page.getByRole("button", { name: "Confirm structure and create" }).click();
  const t0 = Date.now();
  await expect(page.getByText("0 of 2405 resolved")).toBeVisible();
  await expect(page.getByRole("listbox", { name: "Questions" }).getByRole("option").first()).toBeVisible();
  const loadMs = Date.now() - t0;
  expect(await page.getByRole("listbox", { name: "Questions" }).getByRole("option").count()).toBeLessThan(60); // virtualized: only rows near the viewport
  const list = page.getByRole("listbox", { name: "Questions" });
  await list.focus();
  const t1 = Date.now();
  for (let i = 0; i < 50; i++) await page.keyboard.press("j");
  await expect(page.getByRole("listbox", { name: "Questions" }).getByRole("option", { selected: true })).toBeVisible();
  const navMs = Date.now() - t1;
  const t2 = Date.now();
  await page.getByLabel("Search questions").fill("encryption");
  await expect(page.getByRole("listbox", { name: "Questions" }).getByRole("option").first()).toBeVisible();
  const searchMs = Date.now() - t2;
  expect(await page.getByRole("listbox", { name: "Questions" }).getByRole("option").count()).toBeLessThan(60);
  if (SHOTS) writeFileSync(`${SHOTS}/m2-performance.json`, JSON.stringify({ questions: 2405, loadMs, navigate50Ms: navMs, searchMs }, null, 2));
  console.log(`2,405 questions: workspace ${loadMs} ms, 50 × j ${navMs} ms, search ${searchMs} ms`);
  expect(loadMs).toBeLessThan(5000);
});

test("leaving with an unsaved edit is protected", async () => {
  await page.goto(`${workspaceUrl}?filter=unresolved`);
  const list = page.getByRole("listbox", { name: "Questions" });
  await list.focus();
  await page.keyboard.press("j");
  await page.keyboard.press("Enter");
  await page.keyboard.type("Typed just before leaving.");
  // In-app navigation sends what's pending before the autosave pause has passed.
  const saved = page.waitForResponse((r) => r.url().includes("/answer") && r.request().method() === "PUT");
  await page.getByRole("navigation", { name: "Primary" }).getByRole("link", { name: "Questionnaires" }).click();
  expect((await saved).status()).toBe(200);
  await page.goto(workspaceUrl);
  await page.getByLabel("Search questions").fill("Typed just before leaving.");
  await expect(page.getByRole("listbox", { name: "Questions" }).getByRole("option")).toHaveCount(1);

  // Closing the tab with an unsaved edit asks first.
  const other = await page.context().newPage();
  await other.goto(`${workspaceUrl}?filter=unresolved`);
  await other.getByRole("listbox", { name: "Questions" }).focus();
  await other.keyboard.press("j");
  await other.keyboard.press("j");
  await other.keyboard.press("Enter");
  await other.keyboard.type("x");
  const dialog = other.waitForEvent("dialog");
  await other.close({ runBeforeUnload: true });
  const d = await dialog;
  expect(d.type()).toBe("beforeunload");
  await d.accept();
});
