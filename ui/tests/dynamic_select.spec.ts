import { test, expect } from "@playwright/test";
import { FlowPage } from "./pages/FlowPage";

// the "tools" input of OpenAI Text Generation is a dynamic_multiselect whose
// options carry a label (the node title) distinct from the value (node name).
const TOOLS_TRIGGER =
  'div[title="node types to expose to the model as callable tools"] + div button.nodrag:not(.toolbar-btn)';
const SEARCH = "search...";
// the popup is portaled to document.body
const POPUP = "body > div.nodrag.nowheel";

test.describe("Dynamic options popup", () => {
  let flowPage: FlowPage;

  test.beforeEach(async ({ page }) => {
    flowPage = new FlowPage(page, { debug: true });
    await flowPage.goto();
    await flowPage.createNewWorkflow({ ignoreUnsaved: true });
    await flowPage.addNode("OpenAI Text Generation");
    await page.locator(TOOLS_TRIGGER).first().click();
    await expect(page.getByPlaceholder(SEARCH)).toBeVisible();
    await expect(page.locator(`${POPUP} label`).first()).toBeVisible({
      timeout: 15000,
    });
  });

  test("rows show the label alongside the value", async ({ page }) => {
    const row = page
      .locator(`${POPUP} label`)
      .filter({ hasText: "OpenAI_TTS" })
      .first();
    await expect(row).toContainText("OpenAI_TTS");
    await expect(row).toContainText("OpenAI Text to Speech");
  });

  test("rows with no distinct label show the value only once", async ({
    page,
  }) => {
    // Echo's title matches its name, so no secondary text is rendered
    const row = page
      .locator(`${POPUP} label`)
      .filter({ hasText: "Echo" })
      .first();
    await expect(row).toHaveText("Echo");
  });

  test("search matches the label as well as the value", async ({ page }) => {
    await page.getByPlaceholder(SEARCH).fill("Text to Speech");
    const rows = page.locator(`${POPUP} label`);
    await expect(rows).toHaveCount(1);
    await expect(rows.first()).toContainText("OpenAI_TTS");
  });
});
