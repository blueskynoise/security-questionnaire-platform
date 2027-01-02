import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { mkdirSync } from "node:fs";

// M4 journey: the corpus starts empty; a realistic synthetic collection (approved, NDA, customer-
// specific, drafts, pending revisions, suspended, stale, flagged, contradicting, consolidated items) is
// seeded through the API; then an item is created, approved twice and revised from the keyboard, and a
// questionnaire answer is composed from eligible knowledge with a citation and kept for reuse.
// axe runs in both themes on every screen. All data is synthetic.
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

async function bothThemes(p: Page, label: string, fullPage = true) {
  for (const theme of ["light", "dark"] as const) {
    await p.evaluate((t) => {
      document.documentElement.dataset.theme = t;
    }, theme);
    await p.waitForTimeout(250);
    await axe(p, `${label} (${theme})`);
    if (SHOTS) {
      mkdirSync(SHOTS, { recursive: true });
      await p.screenshot({ path: `${SHOTS}/m4-${label.replace(/\W+/g, "-")}-${theme}.png`, fullPage });
    }
  }
  await p.evaluate(() => {
    document.documentElement.dataset.theme = "light";
  });
}

async function call<T = Record<string, unknown>>(method: string, url: string, data?: unknown): Promise<T> {
  const cookies = await page.context().cookies();
  const token = cookies.find((c) => c.name === "sqp_csrf")?.value ?? "";
  const r = await page.request.fetch(url, {
    method,
    data,
    headers: { "X-SQP-Client": "web", "X-CSRF-Token": decodeURIComponent(token) },
  });
  expect(r.ok(), `${method} ${url}: ${await r.text()}`).toBeTruthy();
  return (await r.json()) as T;
}

type Item = { id: string; display_id: string; latest_revision_id: string; approved_revision_id: string | null };

async function item(statement: string, body: Record<string, unknown> = {}): Promise<Item> {
  return call<Item>("POST", "/api/knowledge", { statement, ...body });
}
async function approveBoth(i: Item): Promise<Item> {
  for (const kind of ["accuracy", "disclosure"]) {
    const d = await call<Item>("GET", `/api/knowledge/${i.id}`);
    await call("POST", `/api/knowledge/${i.id}/decisions`, { revision_id: d.latest_revision_id, kind, decision: "approved" });
  }
  return call<Item>("GET", `/api/knowledge/${i.id}`);
}
const ext = { applicability: "general", disclosure: "external" };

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

test("the library starts empty and says how statements are added", async () => {
  await page.getByRole("navigation", { name: "Primary" }).getByRole("link", { name: "Answer library" }).click();
  await expect(page.getByRole("heading", { name: "Answer library" })).toBeVisible();
  const summary = await call<{ by_status: Record<string, number> }>("GET", "/api/knowledge/summary");
  if (Object.values(summary.by_status).reduce((a, b) => a + b, 0) === 0) {
    await expect(page.getByText("Your answer library is empty")).toBeVisible();
    await expect(page.getByText(/Nothing is added automatically\./)).toBeVisible();
    await bothThemes(page, "corpus-empty");
  }
});

test("seed a realistic synthetic collection", async () => {
  const approved = [
    ["Customer data is encrypted at rest with AES-256.", "Encryption"],
    ["All traffic between clients and the service uses TLS 1.2 or higher.", "Encryption"],
    ["Multi-factor authentication is enforced for all employees.", "Access control"],
    ["Access to production is reviewed quarterly by system owners.", "Access control"],
    ["Backups are taken daily and retained for 35 days.", "Resilience"],
    ["Disaster recovery is tested at least once a year.", "Resilience"],
    ["Security awareness training is completed by staff at hire and annually.", "People"],
    ["Vulnerability scans run weekly against internet-facing systems.", "Vulnerability management"],
    ["Critical vulnerabilities are remediated within 14 days.", "Vulnerability management"],
    ["Customer data is deleted within 30 days of contract termination.", "Data lifecycle"],
  ];
  const items: Item[] = [];
  for (const [s, topic] of approved) items.push(await approveBoth(await item(s!, { ...ext, topic })));
  await approveBoth(
    await item("Our SOC 2 Type II report is available on request.", {
      applicability: "general",
      disclosure: "nda",
      nda_authorization: "any_customer_with_nda",
      topic: "Assurance",
    }),
  );
  await approveBoth(
    await item("The annual penetration test summary can be shared with named customers.", {
      applicability: "general",
      disclosure: "nda",
      nda_authorization: "listed_customers",
      nda_customer_refs: ["Fictional Bank"],
      topic: "Assurance",
    }),
  );
  await approveBoth(
    await item("Fictional Bank's data is hosted in a dedicated EU tenant.", {
      applicability: "customer_specific",
      customer_refs: ["Fictional Bank"],
      disclosure: "external",
      topic: "Hosting",
      maintenance: "maintained",
    }),
  );
  await approveBoth(await item("Incident response contacts are listed in the internal runbook.", { applicability: "general", disclosure: "internal" }));
  // Drafts awaiting decisions (one with accuracy already approved).
  await item("Logs are retained for one year.", { topic: "Logging" });
  const half = await item("Security events are monitored around the clock.", { ...ext, topic: "Logging" });
  await call("POST", `/api/knowledge/${half.id}/decisions`, { revision_id: half.latest_revision_id, kind: "accuracy", decision: "approved" });
  await item("Subprocessors are reviewed before onboarding.", { note: "From the vendor management procedure (synthetic)." });
  // A pending revision of an approved item.
  const backups = items[4]!;
  await call("POST", `/api/knowledge/${backups.id}/revisions`, {
    base_revision_id: backups.latest_revision_id,
    statement: "Backups are taken daily, encrypted, and retained for 35 days.",
    ...ext,
    change_reason: "Encryption of backups confirmed by IT.",
  });
  // Suspended, flagged, contradicting, archived and consolidated items.
  await call("POST", `/api/knowledge/${items[8]!.id}/suspend`, { reason: "Remediation target under review." });
  await call("POST", `/api/knowledge/${items[7]!.id}/flags`, { trigger: "owner_correction", note: "Scanner schedule may have changed." });
  const conflicting = await approveBoth(await item("Customer data is deleted within 90 days of contract termination.", { ...ext, topic: "Data lifecycle" }));
  await call("POST", "/api/knowledge/relations", { item_a_id: items[9]!.id, item_b_id: conflicting.id, kind: "contradiction", note: "Policy says 30 days." });
  const old = await approveBoth(await item("Passwords are rotated every 90 days.", ext));
  await call("POST", `/api/knowledge/${old.id}/archive`, { reason: "Replaced by MFA and breach checks." });
  const dup = await item("MFA is required for every staff member.");
  await call("POST", `/api/knowledge/${items[2]!.id}/consolidate`, { item_ids: [dup.id], reason: "Same claim." });
  // Three approved items whose last verification is old (fixture only: production has no such path).
  execFileSync("psql", [
    `${(process.env.SQP_TEST_ADMIN_DSN ?? "postgresql://postgres@localhost:5432/postgres").replace(/\/[^/]*$/, "")}/${process.env.SQP_E2E_DB ?? "sqp_e2e"}`,
    "-qc",
    `update knowledge_items set last_verified_at = now() - interval '400 days' where id in ('${items[5]!.id}', '${items[6]!.id}', '${items[3]!.id}')`,
  ]);
  const s = await call<{ by_status: Record<string, number>; approved_stale: number }>("GET", "/api/knowledge/summary");
  expect(s.approved_stale).toBe(3);
  expect(s.by_status.suspended).toBe(1);
});

test("browse, search and filter the library from the keyboard", async () => {
  await page.goto("/library");
  await expect(page.getByRole("list", { name: "Statements" })).toBeVisible();
  const overdue = page.getByRole("button", { name: /^Review overdue/ });
  await expect(overdue).toContainText("3");
  await bothThemes(page, "corpus-list");
  await page.keyboard.press("/");
  await page.keyboard.type("encrypted");
  // Both that say "encrypted", and the one about TLS through its topic, Encryption.
  await expect(page.getByRole("list", { name: "Statements" }).getByRole("listitem")).toHaveCount(3);
  await page.getByLabel("Search the library").fill("");
  await expect(page).not.toHaveURL(/q=/);
  await overdue.click();
  await expect(page).toHaveURL(/show=overdue/);
  await expect(page.getByRole("list", { name: "Statements" }).getByText("Review overdue").first()).toBeVisible();
  await expect(page.getByRole("list", { name: "Statements" }).getByRole("listitem")).toHaveCount(3);
  await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
  await page.keyboard.press("x");
  await page.keyboard.press("j");
  await page.keyboard.press("x");
  await expect(page.getByRole("group", { name: "Selected statements" })).toContainText("2 selected");
  await page.getByRole("group", { name: "Selected statements" }).getByRole("button", { name: "Still true" }).click();
  const dialog = page.getByRole("dialog", { name: "Confirm that 2 statements are still true" });
  // Keys meant for the list don't change what the dialog is about.
  await dialog.getByRole("button", { name: "Still true" }).focus();
  await page.keyboard.press("x");
  await expect(dialog).toBeVisible();
  await dialog.getByRole("button", { name: "Still true" }).click();
  await expect(page.getByText("2 done")).toBeVisible();
  await expect(page.getByRole("list", { name: "Statements" }).getByRole("listitem")).toHaveCount(1);
  await page.getByRole("button", { name: /^All \d/ }).click();
});

test("a confirmed contradiction and a pending revision are explained", async () => {
  await page.getByLabel("Search the library").fill("deleted within");
  await page.getByRole("list", { name: "Statements" }).getByRole("button", { name: /30 days of contract/ }).click();
  await expect(page.getByText(/Not used in answers: .*Unresolved contradiction/)).toBeVisible();
  await page.getByRole("button", { name: "See what contradicts it" }).click();
  await expect(page.getByRole("link", { name: /90 days of contract/ })).toBeVisible();
  await expect(page.getByText("These contradict each other").first()).toBeVisible();
  await bothThemes(page, "corpus-contradiction");
  await page.getByLabel("Search the library").fill("Backups are taken");
  await page.getByRole("list", { name: "Statements" }).getByRole("button").first().click();
  await expect(page.getByText("A new version is waiting for approval")).toBeVisible();
  await bothThemes(page, "corpus-pending-revision");
  await page.getByLabel("Search the library").fill("");
});

test("create, approve both kinds and revise an item from the keyboard", async () => {
  await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
  await page.keyboard.press("n");
  const dialog = page.getByRole("dialog", { name: "New statement" });
  await expect(dialog).toBeVisible();
  await dialog.getByLabel("Statement").fill("Customer data is encrypted in transit and at rest.");
  await expect(dialog.getByText("Similar statements you already have")).toBeVisible();
  await dialog.getByLabel("Where does this apply?").selectOption("general");
  await dialog.getByLabel("Who may see it?").selectOption("external");
  await dialog.getByLabel("Topic (optional)").fill("Encryption");
  await bothThemes(page, "corpus-new-item", false);
  await dialog.getByRole("button", { name: "Create draft" }).click();
  await expect(dialog).toBeHidden();
  const article = page.getByRole("article", { name: /Statement KN-/ });
  await expect(article.getByText("Draft", { exact: true })).toBeVisible();
  await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
  await page.keyboard.press("a");
  await expect(article.getByText(/Confirmed by E2E Admin/)).toHaveCount(1);
  await page.keyboard.press("d");
  await expect(article.getByText("Used in answers")).toBeVisible();
  await bothThemes(page, "corpus-item-approved");
  await page.keyboard.press("e");
  const revise = page.getByRole("dialog", { name: "Change the statement" });
  await revise.getByLabel("Statement").fill("Customer data is encrypted in transit (TLS 1.2+) and at rest (AES-256).");
  await expect(revise.getByText("both approvals are needed again")).toBeVisible();
  await revise.getByRole("button", { name: "Save new version" }).click();
  await expect(article.getByText("A new version is waiting for approval")).toBeVisible();
  await article.getByRole("tab", { name: /Versions/ }).click();
  await expect(article.getByText("In use", { exact: true })).toBeVisible();
  await bothThemes(page, "corpus-item-revisions");
});

test("compose an answer from eligible knowledge with a citation and keep it for reuse", async () => {
  const qn = await call<{ id: string }>("POST", "/api/questionnaires", { title: "Fictional Bank vendor assessment (synthetic)", customer_name: "Fictional Bank" });
  await call("PATCH", `/api/questionnaires/${qn.id}`, { nda_in_place: "yes" });
  await call("POST", `/api/questionnaires/${qn.id}/questions`, { text: "Is customer data encrypted at rest?" });
  await call("POST", `/api/questionnaires/${qn.id}/questions`, { text: "Where is our data hosted?" });
  await page.goto(`/questionnaires/${qn.id}`);
  await page.getByRole("group", { name: "Panel" }).getByRole("button", { name: "Library" }).click();
  const panel = page.getByRole("region", { name: "Statements for this question" });
  await expect(panel.getByText("Customer data is encrypted at rest with AES-256.")).toBeVisible();
  await panel.getByRole("button", { name: /can't be used here/ }).click();
  await expect(panel.getByText(/Unresolved contradiction|Internal only|Review overdue/).first()).toBeVisible();
  await panel.locator("li", { hasText: "Customer data is encrypted at rest with AES-256." }).getByRole("button", { name: "Insert" }).click();
  await expect(page.getByText("Inserted with a citation")).toBeVisible();
  await expect(page.getByText(/Cites/)).toBeVisible();
  await bothThemes(page, "workspace-knowledge-insert");
  await page.getByLabel("On approval").selectOption("reuse_on_demand");
  await page.getByRole("button", { name: /^Approve and next/ }).click();
  await expect(page.getByText(/A draft statement was created/)).toBeVisible();
  // The customer-specific item is eligible for this customer only.
  await page.getByRole("listbox", { name: "Questions" }).getByRole("option", { name: /Where is our data hosted/ }).click();
  await expect(panel.getByText("Fictional Bank's data is hosted in a dedicated EU tenant.")).toBeVisible();
  // The kept answer is a draft in the library, not an approved statement.
  await page.goto("/library");
  await page.getByRole("button", { name: /^Waiting for approval/ }).click();
  await expect(page.getByRole("list", { name: "Statements" })).toContainText("Customer data is encrypted at rest with AES-256.");
});

test("a statement shared case by case is allowed for one questionnaire, and only there", async () => {
  const item = await call<{ id: string; revisions: { id: string }[] }>("POST", "/api/knowledge", {
    statement: "The full penetration test report can be provided.", applicability: "general", disclosure: "nda", nda_authorization: "case_by_case",
    disclosure_restrictions: "Legal has seen the signed NDA.",
  });
  for (const kind of ["accuracy", "disclosure"]) await call("POST", `/api/knowledge/${item.id}/decisions`, { revision_id: item.revisions[0]!.id, kind, decision: "approved" });
  const open = async (title: string) => {
    const qn = await call<{ id: string }>("POST", "/api/questionnaires", { title, customer_name: "Fictional Insurer" });
    await call("PATCH", `/api/questionnaires/${qn.id}`, { nda_in_place: "yes" });
    await call("POST", `/api/questionnaires/${qn.id}/questions`, { text: "Can you provide the full penetration test report?" });
    await page.goto(`/questionnaires/${qn.id}`);
    return page.getByRole("region", { name: "Statements for this question" });
  };
  let panel = await open("Insurer review (synthetic)");
  await panel.getByRole("button", { name: /can't be used here/ }).click();
  await panel.locator("li", { hasText: "full penetration test report" }).getByRole("button", { name: "Allow here…" }).click();
  const dialog = page.getByRole("dialog", { name: "Share this with Fictional Insurer?" });
  await expect(dialog).toContainText("Legal has seen the signed NDA.");
  await bothThemes(page, "workspace-allow-statement", false);
  await dialog.getByRole("button", { name: "Allow for this questionnaire" }).click();
  await panel.locator("li", { hasText: "full penetration test report" }).getByRole("button", { name: "Insert" }).click();
  await expect(page.getByText("Inserted with a citation")).toBeVisible();
  panel = await open("Insurer follow-up (synthetic)");
  await panel.getByRole("button", { name: /can't be used here/ }).click();
  await expect(panel.locator("li", { hasText: "full penetration test report" })).toContainText("Needs permission for this questionnaire");
});
