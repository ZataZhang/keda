import { expect, test } from "@playwright/test"

// 使用独立的 sample 仓库、删除来源后继续的人审运行，以及已登记的三条消融报告。
const url = process.env.KC_MEMORY_URL
const run = process.env.KC_MEMORY_RUN
test.skip(!url || !run, "需要已启动的隔离 Console 和受控运行")

test("从工作流定义、运行和评测查看只读记忆证据", async ({ page }) => {
  await page.goto(`${url}/app/workflows/?repo=sample&flow=sample`)
  await page.getByText("记忆来源", { exact: true }).click()
  await expect(page.getByText(/最近绑定版本/)).toContainText(run!.slice(0, 8))
  await page.goto(`${url}/app/workflows/?repo=sample&run=${run}`)
  await page.getByText("本次使用的记忆", { exact: true }).click()
  for (const status of ["已送达", "文件不可用", "超出预算"]) {
    await expect(page.locator("details").filter({hasText: "本次使用的记忆"})).toContainText(status)
  }
  await expect(page.locator("body")).not.toContainText("[goal-first]")
  await page.goto(`${url}/app/evaluations/?section=memory`)
  await expect(page.getByText(/受控样例 · 未验证真实收益/).first()).toBeVisible()
  await expect(page.getByRole("row").filter({hasText: "D − D3"}).first()).toContainText("未知")
})
