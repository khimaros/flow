#!/usr/bin/env node
// capture a deterministic 1280x800 dark-mode hero screenshot of the flow DAG UI.
import { createRequire } from "node:module";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const require = createRequire(path.join(here, "..", "ui", "package.json"));
const { chromium } = require("playwright");

const [baseUrl, outPng] = process.argv.slice(2);
if (!baseUrl || !outPng) {
  console.error("usage: capture-media.mjs <base-url> <out-png>");
  process.exit(2);
}

const browser = await chromium.launch({ headless: true });
try {
  const context = await browser.newContext({
    viewport: { width: 1280, height: 800 },
    colorScheme: "dark",
    deviceScaleFactor: 1,
  });
  const page = await context.newPage();

  // keep dark theme explicit and sidebar collapsed for a clean hero canvas
  await page.addInitScript(() => {
    window.localStorage.setItem("flow-theme", "dark");
    window.localStorage.setItem("theme", "dark");
  });

  await page.goto(baseUrl, { waitUntil: "networkidle" });
  await page.evaluate(() => {
    document.documentElement.setAttribute("data-theme", "dark");
  });

  // open sidebar if collapsed, load fixture workflow, then collapse sidebar
  const showSidebar = page.getByRole("button", { name: "Show Sidebar" });
  if (await showSidebar.isVisible().catch(() => false)) {
    await showSidebar.click();
  }
  const workflowsTab = page.getByRole("button", { name: "Workflows" });
  if (await workflowsTab.isVisible().catch(() => false)) {
    await workflowsTab.click();
  }
  await page.getByText("pipeline-demo", { exact: true }).first().click();

  // wait for all 5 fixture nodes to render
  await page.locator(".react-flow__node").nth(4).waitFor({ state: "visible", timeout: 15000 });

  // collapse sidebar for full-bleed canvas framing
  const hideSidebar = page.getByRole("button", { name: "Hide Sidebar" });
  if (await hideSidebar.isVisible().catch(() => false)) {
    await hideSidebar.click();
  }

  // execute the fixture workflow so both DisplayJson and DisplayMarkdown populate
  await page.getByRole("button", { name: "Run Workflow" }).click();
  await page.getByText("12 ms").first().waitFor({ state: "visible", timeout: 15000 });
  await page.getByText("ingest").first().waitFor({ state: "visible", timeout: 15000 });

  // fit the full branching DAG cleanly into the 1280x800 viewport
  const fitBtn = page.locator(".react-flow__controls-fitview");
  await fitBtn.click();

  // let fit-view transition and node-finished glow settle so capture is crisp
  await page.waitForTimeout(1800);

  // dismiss any toast notifications so the top-right DisplayJson node is unobstructed
  for (let i = 0; i < 6; i++) {
    const closeBtns = page.locator(".toast button, [role='alert'] button, button[aria-label='Close']");
    const count = await closeBtns.count();
    if (count === 0) break;
    await closeBtns.first().click({ force: true }).catch(() => {});
    await page.waitForTimeout(150);
  }
  // also wait briefly if toasts use another container class and auto-dismiss
  await page.evaluate(() => {
    for (const el of document.querySelectorAll("div")) {
      const style = window.getComputedStyle(el);
      if (
        style.position === "fixed" &&
        (el.textContent?.includes("Job Queued") || el.textContent?.includes("Job Completed"))
      ) {
        const btn = el.querySelector("button");
        if (btn) btn.click();
      }
    }
  });
  await page.waitForTimeout(300);

  // clear any residual selection so no stray focus ring appears
  await page.locator(".react-flow__pane").click({ position: { x: 12, y: 12 } });
  await page.waitForTimeout(200);

  await page.screenshot({ path: outPng, type: "png" });
} finally {
  await browser.close();
}
