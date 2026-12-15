// 只通过真实 Console 页面和 API 读取夹具 CLI 创建的运行。
const { chromium } = require("../../playwright-e2e/node_modules/@playwright/test");
const assert = require("node:assert/strict");
const path = require("node:path");
const [url, id, evidence] = process.argv.slice(2);
async function check() {
  const browser = await chromium.launch({ headless: true });
  const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
  page.setDefaultTimeout(12000);
  try {
    await page.goto(url + "/app/backlog/");
    await page.getByTestId("backlog-create-issue").click();
    const choice = page.getByRole("combobox", { name: "工作流", exact: true });
    await choice.waitFor();
    assert.equal(await choice.inputValue(), "");
    assert.match(await choice.locator("option:checked").innerText(), /内置交付/);
    await page.screenshot({ path: path.join(evidence, "rv-1-backlog.png") });
    const fresh = await browser.newPage({ viewport: {width:1440,height:1000} });
    await fresh.goto(url + "/app/repositories/lifecycle/");
    const panel = fresh.getByTestId("workflow-run-detail");
    await panel.getByRole("textbox",{name:"工作流运行 ID"}).fill(id, {timeout:15000});
    await panel.getByRole("button",{name:"读取运行"}).click();
    const result = panel.getByTestId("workflow-run-result");
    await result.getByText(/内置默认/).waitFor({timeout:12000});
    assert.match(await result.innerText(),/succeeded/);
    await result.getByTestId("workflow-node-execution-publish").waitFor();
    await result.scrollIntoViewIfNeeded();
    await fresh.screenshot({path: path.join(evidence, "rv-1-delivery.png")});
    console.log("Console default and persisted delivery verified");
  } catch (error) {
    for (const context of browser.contexts()) {
      for (const current of context.pages()) console.error(current.url(),(await current.locator("body").innerText()).slice(-400));
    }
    throw error;
  } finally { await browser.close(); }
}
check().catch(error => {console.error(error);process.exitCode = 1;});
