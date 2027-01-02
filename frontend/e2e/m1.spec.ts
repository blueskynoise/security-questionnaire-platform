import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import { mkdirSync } from "node:fs";

// Serial journey over one fresh workspace: setup → shell → settings → sign-out/in, with axe in both themes.
test.describe.configure({ mode: "serial" });
test.skip(process.env.SQP_E2E_ENVIRONMENT === "demo", "production journey; demo runs demo.spec.ts");

const ADMIN = { name: "E2E Admin", email: "admin@e2e.test", password: "e2e owner passphrase 1" };
const SHOTS = process.env.SQP_SCREENSHOTS; // directory for evidence screenshots, optional
let page: Page;
// @axe-core/playwright is typed against a newer Playwright Page; the runtime API it uses is the same.
type AxePage = ConstructorParameters<typeof AxeBuilder>[0]["page"];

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
    await p.waitForTimeout(200);
    await axe(p, `${label} (${theme})`);
    if (SHOTS) {
      mkdirSync(SHOTS, { recursive: true });
      await p.screenshot({ path: `${SHOTS}/${label.replace(/\W+/g, "-")}-${theme}.png`, fullPage: true });
    }
  }
  await p.evaluate(() => {
    document.documentElement.dataset.theme = "light";
  });
}

test.beforeAll(async ({ browser }) => {
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: SHOTS ? 2 : 1 });
  page = await context.newPage();
});
test.afterAll(async () => {
  await page.context().close();
});

test("setup wizard collects only workspace name and administrator", async () => {
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Set up your workspace" })).toBeVisible();
  await expect(page.getByText("Not yet approved for real data")).toBeVisible();
  await bothThemes(page, "setup");
  const inputs = page.locator("form input");
  await expect(inputs).toHaveCount(6); // name, your name, email, password, confirm, setup token
  await page.getByLabel("Workspace name").fill("E2E Workspace");
  await page.getByLabel("Your name").fill(ADMIN.name);
  await page.getByLabel("Your email").fill(ADMIN.email);
  await page.getByLabel("Password", { exact: true }).fill(ADMIN.password);
  await page.getByLabel("Confirm password").fill(ADMIN.password);
  await page.getByLabel("Setup token").fill("e2e-setup-token-not-a-secret-0123");
  await page.getByRole("button", { name: "Create workspace" }).click();
  await expect(page.getByRole("heading", { name: "Overview" })).toBeVisible();
  // A new workspace says how to start instead of showing empty lists.
  const start = page.getByRole("region", { name: "Ways to start" });
  await expect(start.getByRole("link", { name: /New questionnaire/ })).toBeVisible();
  // Reading past answers takes a permission nobody has on the first day. The way in is shown all the same.
  await expect(start.getByRole("link", { name: /Import past answers/ })).toBeVisible();
});

test("fresh workspace overview is empty, with the readiness notice", async () => {
  await expect(page.getByText("Nothing needs you yet")).toBeVisible();
  await expect(page.getByRole("note", { name: "Production readiness" })).toContainText("Not approved for real organizational data");
  await expect(page.getByRole("note", { name: "Synthetic demonstration" })).toHaveCount(0);
  await bothThemes(page, "overview");
});

test("planned areas say so honestly", async () => {
  // Not in the sidebar or in search, so nobody runs into it; an old link still explains itself.
  await expect(page.getByRole("navigation", { name: "Primary" }).getByRole("link", { name: /Insights/ })).toHaveCount(0);
  await page.goto("/insights");
  await expect(page.getByText("Not built yet")).toBeVisible();
  await expect(page.getByText(/is designed and on the roadmap/)).toBeVisible();
});

test("command palette opens with Ctrl+K and navigates", async () => {
  await page.keyboard.press("Control+k");
  await expect(page.getByRole("dialog")).toBeVisible();
  await axe(page, "command palette");
  await page.keyboard.type("people");
  await page.keyboard.press("Escape");
  await page.keyboard.press("Control+k");
  await page.keyboard.type("Settings");
  await page.keyboard.press("Enter");
  await expect(page.getByRole("heading", { name: "Settings" })).toBeVisible();
});

test("workspace settings show defaults and save", async () => {
  await page.goto("/settings/workspace");
  await expect(page.getByLabel("Recurrence: minimum occurrences")).toHaveValue("3");
  await bothThemes(page, "settings-workspace");
  await page.getByLabel("Historical files retention (months)").fill("12");
  await page.getByRole("button", { name: "Save settings" }).click();
  await expect(page.getByText("Settings saved.")).toBeVisible();
});

test("people: add a sign-in-less SME and a viewer", async () => {
  await page.goto("/settings/people");
  await expect(page.getByRole("table", { name: "People" })).toBeVisible();
  await bothThemes(page, "settings-people");
  await page.getByRole("button", { name: "Add person" }).click();
  await axe(page, "add person dialog");
  await page.getByLabel("Name").fill("Engineer Without Login");
  await page.getByLabel("Subject-matter expert").check();
  await page.getByRole("dialog").getByRole("button", { name: "Add person" }).click();
  await expect(page.getByRole("cell", { name: "Engineer Without Login" })).toBeVisible();

  await page.getByRole("button", { name: "Add person" }).click();
  await page.getByLabel("Name").fill("Read Only");
  await page.getByLabel("Email").fill("viewer@e2e.test");
  await page.getByLabel("Viewer").check();
  await page.getByLabel("Can sign in").check();
  await page.getByLabel("Temporary password").fill("temporary e2e secret 9");
  await page.getByRole("dialog").getByRole("button", { name: "Add person" }).click();
  await expect(page.getByRole("cell", { name: "Read Only" })).toBeVisible();
});

test("scopes: add with inline parent creation, then archive in bulk", async () => {
  await page.goto("/settings/scopes");
  await expect(page.getByText("No scopes yet")).toBeVisible();
  await bothThemes(page, "settings-scopes-empty");
  await page.getByRole("button", { name: "Add scope" }).click();
  await page.getByLabel("Name").fill("Atlas");
  await page.getByRole("combobox", { name: "Parent (optional)" }).fill("Platform BU");
  await page.getByRole("option", { name: /Create “Platform BU”/ }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Add scope" }).click();
  await expect(page.getByRole("cell", { name: "Atlas" })).toBeVisible();
  await expect(page.getByRole("cell", { name: "Platform BU" }).first()).toBeVisible();
  await page.getByRole("checkbox", { name: /Select row/ }).first().check();
  await page.getByRole("region", { name: "Bulk actions" }).getByRole("button", { name: "Archive" }).click();
  await expect(page.getByText("1 scope archived.")).toBeVisible();
});

test("audit log records the setup and changes", async () => {
  await page.goto("/settings/audit");
  await expect(page.getByRole("cell", { name: "workspace.created" })).toBeVisible();
  await expect(page.getByRole("cell", { name: "settings.changed" })).toBeVisible();
  await bothThemes(page, "settings-audit");
});

test("component gallery passes axe in both themes", async () => {
  await page.goto("/settings/components");
  await expect(page.getByRole("heading", { name: "Data table" })).toBeVisible();
  await bothThemes(page, "component-gallery");
  await page.getByRole("button", { name: "Open dialog" }).click();
  await axe(page, "gallery dialog");
  await page.keyboard.press("Escape");
});

test("sign out, then viewer must replace temporary password and sees no admin areas", async () => {
  await page.getByRole("button", { name: /Account menu/ }).click();
  await page.getByRole("menuitem", { name: "Sign out" }).click();
  await expect(page.getByRole("heading", { name: "Sign in" })).toBeVisible();
  await bothThemes(page, "login");
  await page.getByLabel("Email").fill("viewer@e2e.test");
  await page.getByLabel("Password").fill("wrong password value");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByText(/email or password is incorrect/)).toBeVisible();
  await page.getByLabel("Password").fill("temporary e2e secret 9");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("heading", { name: "Choose a new password" })).toBeVisible();
  await axe(page, "forced password change");
  await page.getByLabel("Current password").fill("temporary e2e secret 9");
  await page.getByLabel("New password", { exact: true }).fill("reader chosen passphrase");
  await page.getByLabel("Confirm new password").fill("reader chosen passphrase");
  await page.getByRole("button", { name: "Change password" }).click();
  await expect(page.getByRole("heading", { name: "Overview" })).toBeVisible();
  await expect(page.getByRole("note", { name: "Production readiness" })).toHaveCount(0); // admins only
  await expect(page.getByRole("link", { name: "Integrations" })).toHaveCount(0);
  await page.goto("/settings/audit");
  await expect(page.getByText("You don't have access")).toBeVisible();
});

test("a session that ends mid-use returns to sign-in on the next request (review F11)", async () => {
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Overview" })).toBeVisible();
  // Simulate expiry or revocation elsewhere: the server no longer recognises this browser's session.
  const cookies = await page.context().cookies();
  await page.context().clearCookies();
  await page.context().addCookies(cookies.filter((c) => c.name !== "sqp_session"));
  // Client-side navigation (no reload) to a page that fetches data.
  await page.evaluate(() => {
    history.pushState({}, "", "/settings/scopes");
    dispatchEvent(new PopStateEvent("popstate"));
  });
  await expect(page.getByRole("heading", { name: "Sign in" })).toBeVisible();
});
