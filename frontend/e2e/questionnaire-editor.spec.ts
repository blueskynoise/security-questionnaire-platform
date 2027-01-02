import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import { mkdirSync } from "node:fs";

// The questionnaire editor as it is used for hours: a manual questionnaire pasted from a spreadsheet and
// worked through at laptop sizes. Each defect found in the interactive review has its check here.
// All data is synthetic.
test.describe.configure({ mode: "serial" });
test.skip(process.env.SQP_E2E_ENVIRONMENT === "demo", "production journey; demo runs demo.spec.ts");

const ADMIN = { name: "E2E Admin", email: "admin@e2e.test", password: "e2e owner passphrase 1" };
const SHOTS = process.env.SQP_SCREENSHOTS;
type AxePage = ConstructorParameters<typeof AxeBuilder>[0]["page"];
let page: Page;

const PASTE = [
  "ID\tSection\tQuestion",
  "AC-1\tAccess\tIs MFA enforced for administrators?",
  "AC-2\tAccess\tHow often is access reviewed?",
  "AC-3\tAccess\tAre shared accounts allowed?",
  "BK-1\tBackups\tHow long are backups kept?",
  "BK-2\tBackups\tAre backups encrypted?",
  "BK-3\tBackups\tWhen was a restore last tested?",
].join("\n");

const list = () => page.getByRole("listbox", { name: "Questions" });
const selected = () => list().getByRole("option", { selected: true });
const heading = () => page.getByRole("region", { name: "Answer" }).getByRole("heading", { level: 2 });
const answer = () => page.getByRole("textbox", { name: "Answer", exact: true });

async function axe(label: string) {
  const r = await new AxeBuilder({ page: page as unknown as AxePage }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"]).analyze();
  expect(r.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).slice(0, 3).join(", ")}`), `axe violations on ${label}`).toEqual([]);
}

test.beforeAll(async ({ browser }) => {
  const context = await browser.newContext({ viewport: { width: 1100, height: 760 }, deviceScaleFactor: SHOTS ? 2 : 1 });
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

test("questions are pasted in one go, and none is called a follow-up or warned about a file", async () => {
  const cookies = await page.context().cookies();
  const token = decodeURIComponent(cookies.find((c) => c.name === "sqp_csrf")?.value ?? "");
  const r = await page.request.post("/api/questionnaires", { headers: { "X-SQP-Client": "web", "X-CSRF-Token": token }, data: { title: "Pasted review (synthetic)", customer_name: "Fictional Insurer" } });
  await page.goto(`/questionnaires/${((await r.json()) as { id: string }).id}`);
  await page.getByRole("region", { name: "Answer" }).getByRole("button", { name: "Add questions" }).click();
  const dialog = page.getByRole("dialog", { name: "Add questions" });
  await dialog.getByLabel("Questions", { exact: true }).fill(PASTE);
  await expect(dialog.getByText("6 questions in 2 sections")).toBeVisible();
  await expect(dialog.getByLabel(/follow-up/i)).toHaveCount(0);
  await axe("paste dialog");
  await dialog.getByRole("button", { name: "Add 6 questions" }).click();
  await expect(list().getByRole("option")).toHaveCount(6);
  await expect(heading()).toHaveText("Is MFA enforced for administrators?");
  for (const q of ["AC-1", "AC-2"]) {
    await expect(selected()).toContainText(q);
    await expect(page.getByText("Follow-up", { exact: true })).toHaveCount(0);
    await expect(page.getByText(/column/i)).toHaveCount(0);
    await list().focus();
    await page.keyboard.press("j");
  }
});

test("Enter puts the cursor in the answer wherever the focus was", async () => {
  await list().getByRole("option").filter({ hasText: "AC-1" }).click();
  await page.keyboard.press("Enter");
  await expect(answer()).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(list()).toBeFocused();
  await heading().click(); // focus on the page itself
  await page.keyboard.press("Enter");
  await expect(answer()).toBeFocused();
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: /^Unanswered/ }).click(); // a filter picked with the mouse
  await page.keyboard.press("Enter");
  await expect(answer()).toBeFocused();
  await page.keyboard.type("Enforced for every administrator.");
  await page.keyboard.press("Escape");
  await expect(page.getByText("All changes saved")).toBeVisible();
});

test("filters, the list, the editor and the selection always agree", async () => {
  await page.getByRole("button", { name: /^All/ }).click();
  await list().getByRole("option").filter({ hasText: "BK-2" }).click();
  // An unanswered question is open; Drafted must move to the draft.
  await page.getByRole("button", { name: /^Drafted/ }).click();
  await expect(list().getByRole("option")).toHaveCount(1);
  await expect(heading()).toHaveText("Is MFA enforced for administrators?");
  await expect(answer()).toHaveValue("Enforced for every administrator.");
  await page.getByRole("button", { name: /Select 1 awaiting approval/ }).click();
  // A draft is open; Unanswered must move to a question without an answer, and drop the hidden tick.
  await page.getByRole("button", { name: /^Unanswered/ }).click();
  await expect(list().getByRole("option")).toHaveCount(5);
  await expect(heading()).toHaveText("How often is access reviewed?");
  await expect(answer()).toHaveValue("");
  await expect(page.getByRole("button", { name: /^Approve \d/ })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Clear selection" })).toHaveCount(0);
  // Keys act on what the editor shows.
  await list().focus();
  await page.keyboard.press("j");
  await expect(heading()).toHaveText("Are shared accounts allowed?");
  await page.getByLabel("Section").selectOption("Backups");
  await expect(heading()).toHaveText("How long are backups kept?");
  await expect(list().getByRole("option")).toHaveCount(3);
  await page.getByLabel("Search questions").fill("nothing like this");
  await expect(page.getByRole("region", { name: "Answer" }).getByText("Nothing to show here")).toBeVisible();
  await page.getByRole("button", { name: "Show all 6" }).click();
  await expect(list().getByRole("option")).toHaveCount(6);
});

test("approving moves on, wraps to what is left, and can be undone", async () => {
  await list().getByRole("option").filter({ hasText: "BK-3" }).click();
  await page.keyboard.press("Enter");
  await page.keyboard.type("In the second quarter, successfully.");
  await page.getByRole("button", { name: /^Approve and next/ }).click();
  await expect(page.getByText("BK-3 approved.")).toBeVisible();
  await expect(selected()).toContainText("AC-1"); // the list ended: back to the first one left
  await page.getByRole("button", { name: "Undo" }).click();
  await expect(selected()).toContainText("BK-3");
  await expect(answer()).toHaveValue("In the second quarter, successfully.");
  await page.keyboard.press("Control+Enter");
  await expect(page.getByText("1 of 6 resolved")).toBeVisible();
});

test("several questions are marked at once, after confirming", async () => {
  await list().focus();
  await page.keyboard.press("x");
  await list().getByRole("option").filter({ hasText: "AC-3" }).click({ modifiers: ["Shift"] });
  await page.getByRole("button", { name: "More for the 3 selected" }).click();
  await page.getByRole("menuitem", { name: "Mark not applicable" }).click();
  const dialog = page.getByRole("dialog", { name: "Mark 3 questions not applicable?" });
  await axe("bulk mark dialog");
  await dialog.getByRole("button", { name: "Mark not applicable" }).click();
  await expect(page.getByText("3 marked not applicable.")).toBeVisible();
  await expect(page.getByText("4 of 6 resolved")).toBeVisible();
  await expect(selected()).toContainText("BK-1");
});

for (const [width, height] of [
  [1100, 760],
  [1280, 800],
  [1440, 900],
] as const) {
  test(`at ${width} px the decision, the evidence and the list are all in view`, async () => {
    await page.setViewportSize({ width, height });
    const bar = page.getByRole("button", { name: /^(Not applicable|N\/A)$/ });
    const approve = page.getByRole("button", { name: /^Approve/ }).last();
    await expect(approve).toBeInViewport({ ratio: 1 });
    await expect(bar).toBeInViewport({ ratio: 1 });
    await expect(page.getByRole("button", { name: "Next question (j)" })).toBeInViewport({ ratio: 1 });
    await expect(page.getByRole("region", { name: "Statements for this question" })).toBeInViewport();
    await expect(list()).toBeInViewport();
    // One row: nothing wrapped onto a second line.
    const [a, b, c] = await Promise.all([approve, bar, page.getByRole("button", { name: "Restricted", exact: true }).last()].map((x) => x.boundingBox()));
    for (const x of [b, c]) expect(Math.abs(a!.y + a!.height / 2 - (x!.y + x!.height / 2))).toBeLessThan(4);
    // No control of the answer slides under the panel beside it.
    const outside = await page.getByRole("region", { name: "Answer" }).evaluate((el) => {
      const r = el.getBoundingClientRect();
      const box = [...el.querySelectorAll("button")].map((b) => ({ name: b.ariaLabel || b.textContent, ...b.getBoundingClientRect().toJSON() }));
      return box.filter((b) => b.width && (b.right > r.right + 1 || b.left < r.left - 1)).map((b) => b.name);
    });
    expect(outside).toEqual([]);
    const scrolls = await page.evaluate(() => document.querySelector("main")!.scrollHeight - document.querySelector("main")!.clientHeight);
    expect(scrolls, "the page itself does not scroll").toBeLessThanOrEqual(1);
    // The sidebar gives way on a laptop-sized window only.
    await expect(page.getByRole("button", { name: width < 1280 ? "Expand sidebar" : "Collapse sidebar" })).toBeVisible();
    for (const theme of ["light", "dark"]) {
      await page.evaluate((t) => (document.documentElement.dataset.theme = t), theme);
      await page.waitForTimeout(200);
      await axe(`editor at ${width} (${theme})`);
      if (SHOTS) {
        mkdirSync(SHOTS, { recursive: true });
        await page.screenshot({ path: `${SHOTS}/editor-${width}-${theme}.png` });
      }
    }
  });
}

test("the layout is remembered", async () => {
  await list().focus();
  await page.keyboard.press("]");
  await expect(page.getByRole("group", { name: "Panel" })).toHaveCount(0);
  await page.reload();
  await expect(list()).toBeVisible();
  await expect(page.getByRole("group", { name: "Panel" })).toHaveCount(0);
  await list().focus();
  await page.keyboard.press("]");
  await expect(page.getByRole("group", { name: "Panel" })).toBeVisible();
});

// --- Answers that arrive late ------------------------------------------------------------------------

/** Holds the server's reply to one kind of request back until it is let go. */
async function hold(url: RegExp) {
  let release = () => {};
  const gate = new Promise<void>((r) => (release = r));
  let done = () => {};
  const finished = new Promise<void>((r) => (done = r));
  await page.route(
    url,
    async (route) => {
      const response = await route.fetch();
      await gate;
      await route.fulfill({ response });
      done();
    },
    { times: 1 },
  );
  return async () => {
    release();
    await finished;
    await page.waitForLoadState("networkidle");
  };
}

test("an approval that is confirmed late doesn't move someone who has gone on, nor take their typing", async () => {
  const headers = { "X-SQP-Client": "web", "X-CSRF-Token": decodeURIComponent((await page.context().cookies()).find((c) => c.name === "sqp_csrf")?.value ?? "") };
  const made = (await (await page.request.post("/api/questionnaires", { headers, data: { title: "Slow review (synthetic)", customer_name: "Fictional Insurer" } })).json()) as { id: string };
  await page.request.post(`/api/questionnaires/${made.id}/questions/bulk`, { headers, data: { questions: ["First?", "Second?", "Third?", "Fourth?"].map((text) => ({ text })) } });
  await page.goto(`/questionnaires/${made.id}`);
  await expect(heading()).toHaveText("First?");
  await page.keyboard.press("Enter");
  await page.keyboard.type("Yes.");
  await expect(page.getByText("All changes saved")).toBeVisible();
  const arrives = await hold(/\/approve$/);
  await page.keyboard.press("Control+Enter");
  await list().getByRole("option").filter({ hasText: "Third?" }).click();
  await page.keyboard.press("Enter");
  await page.keyboard.type("It is no");
  await arrives();
  // Each of these letters is also a shortcut: on another question they would have marked it.
  await page.keyboard.type("t shared.");
  await expect(heading()).toHaveText("Third?");
  await expect(answer()).toHaveValue("It is not shared.");
  await expect(page.getByText("All changes saved")).toBeVisible();
  const all = (await (await page.request.get(`/api/questionnaires/${made.id}/questions`)).json()) as { text: string; status: string }[];
  expect(all.map((q) => q.status)).toEqual(["approved", "open", "drafted", "open"]);
});

test("an approval that is confirmed after leaving doesn't pull anyone back", async () => {
  await page.keyboard.press("Escape");
  const arrives = await hold(/\/approve$/);
  await page.keyboard.press("Control+Enter");
  await page.getByRole("navigation", { name: "Primary" }).getByRole("link", { name: "Answer library" }).click();
  await expect(page).toHaveURL(/\/library/);
  await arrives();
  await expect(page).toHaveURL(/\/library/);
  await expect(page.getByRole("heading", { level: 1, name: "Answer library" })).toBeVisible();
});
