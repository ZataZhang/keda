// 只服务仓库自带的静态样例，不接收外部 URL、用户数据或任意文件路径。
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { createHash, randomInt } from 'node:crypto'
import { copyFile, mkdir, mkdtemp, readFile, writeFile } from 'node:fs/promises'
import { createServer } from 'node:http'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { chromium } from '@playwright/test'

const design = await readFile(new URL('board.html', import.meta.url), 'utf8')
const misplaced = design.replace('1fr 16rem', '1fr')
assert.notEqual(misplaced, design)
const updated = design.replace('华东仓', '华东仓 · ' + '到货后请核对外箱及随货单据。'.repeat(7))
assert.notEqual(updated, design)
const routes = new Map([
  ['/design', design],
  ['/copy', updated],
  ['/broken', misplaced],
  ['/fixed', design.replace('1fr 16rem', 'minmax(0, 1fr) 16rem')],
])
const digest = png => createHash('sha256').update(png).digest('hex')
const server = createServer((request, response) => {
  const html = routes.get(request.url)
  response.writeHead(html ? 200 : 404, { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-store' })
  response.end(html)
})
await new Promise(resolve => server.listen(0, '127.0.0.1', resolve))
const origin = 'http://127.0.0.1:' + server.address().port
if (process.argv.includes('--preview')) {
  console.log(origin)
  setTimeout(() => server.close(), 120000)
} else {
  try {
    await capture()
  } finally {
    server.close()
  }
}

// 每次创建独立 Git 仓库，基线先提交，后两版只改应用，截图留在仓库外。
async function capture() {
  const browser = await chromium.launch()
  try {
    const root = await mkdtemp(join(tmpdir(), 'visual-fixture-'))
    const repo = join(root, 'repo')
    await mkdir(join(repo, 'frontend-public'), { recursive: true })
    const git = (...args) => execFileSync('git', ['-c', 'user.name=Fixture', '-c',
      'user.email=fixture@example.invalid', '-c', 'commit.gpgsign=false', ...args],
      { cwd: repo, encoding: 'utf8', env: { PATH: process.env.PATH, GIT_CONFIG_NOSYSTEM: '1', GIT_CONFIG_GLOBAL: process.platform === 'win32' ? 'NUL' : '/dev/null' } }).trim()
    git('init', '-b', 'main')
    const viewport = { width: 1280, height: 800 }
    const page = await browser.newPage({ viewport })
    const records = []
    for (const [route, html] of routes) {
      const label = route.slice(1)
      if (route === '/copy') git('switch', '-c', 'copy-control')
      if (route === '/broken') git('switch', '-c', 'candidate', 'main')
      await writeFile(join(repo, 'frontend-public/index.html'), html)
      const response = await page.goto(origin + route)
      assert.equal(await response.text(), html)
      await page.getByText('查看明细').click()
      const dialog = page.getByRole('dialog')
      await dialog.waitFor()
      assert.ok(await dialog.evaluate(element => element.matches(':modal')))
      const modal = await page.screenshot({ path: join(root, label + '-dialog.png') })
      await page.getByText('关闭').click()
      await page.getByRole('dialog').waitFor({ state: 'hidden' })
      const content = await page.locator('section').boundingBox()
      const actions = await page.locator('aside').boundingBox()
      assert.ok(route === '/broken' ? actions.y >= content.y + content.height
        : actions.x >= content.x + content.width && actions.y === content.y)
      if (route === '/copy') {
        assert.ok(content.height > records[0].content.height)
        assert.equal(actions.x, records[0].actions.x)
      }
      const png = await page.screenshot({ path: join(root, label + '.png') })
      if (route === '/design') {
        await mkdir(join(repo, 'design'))
        await writeFile(join(repo, 'design/board.png'), png)
        await writeFile(join(repo, 'design/dialog.png'), modal)
        await writeFile(join(repo, '.kedacode-visual-review.toml'),
          'schema_version=1\n[[states]]\npage_id="board"\nstate="loaded"\nreference="design/board.png"\n' +
          '[[states]]\npage_id="board"\nstate="dialog"\nreference="design/dialog.png"\n')
      }
      git('add', '.')
      git('commit', '-m', 'test(fixture): ' + label)
      records.push({ route, commit: git('rev-parse', 'HEAD'), tree: git('rev-parse', 'HEAD^{tree}'),
        sha256: digest(png), dialogSha256: digest(modal), content, actions })
    }
    // 盲测目录只保留匿名候选图及同状态参考图，答案留在目录外。
    const blind = join(root, 'blind')
    await mkdir(blind)
    const candidates = records.slice(1)
    for (let index = candidates.length - 1; index > 0; index--) {
      const other = randomInt(index + 1)
      ;[candidates[index], candidates[other]] = [candidates[other], candidates[index]]
    }
    for (const [index, record] of [records[0], ...candidates].entries()) {
      record.alias = index ? 'case-' + index : 'reference'
      for (const suffix of ['.png', '-dialog.png']) {
        await copyFile(join(root, record.route.slice(1) + suffix), join(blind, record.alias + suffix))
      }
    }
    await writeFile(join(root, 'captures.json'), JSON.stringify({ viewport, records }, null, 2))
    console.log(root)
  } finally {
    await browser.close()
  }
}
