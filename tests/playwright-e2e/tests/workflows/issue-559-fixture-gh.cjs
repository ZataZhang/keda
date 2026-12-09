#!/usr/bin/env node
// 仅替换 GitHub CLI 的传输边界；任何未声明的访问都会记录并失败。
const fs = require('node:fs')
const path = require('node:path')

const fixtureDirectory = process.env.RV559_FIXTURE_DIRECTORY
const args = process.argv.slice(2)
fs.appendFileSync(path.join(fixtureDirectory, 'gh-calls.jsonl'), `${JSON.stringify(args)}\n`)
const endpoint = args.find((arg) => arg.startsWith('repos/'))
const mode = fs.readFileSync(path.join(fixtureDirectory, 'mode'), 'utf8').trim()

let response
if (args[0] === '--version') {
  process.stdout.write('gh version 2.52.0 (controlled fixture)\n')
  process.exit(0)
} else if (args.join(' ') === 'api rate_limit') {
  response = { resources: { core: { limit: 5000, remaining: 5000, reset: 4102444800 } } }
} else if (args.join(' ') === 'api user') {
  response = { login: 'fixture-user' }
} else if (endpoint === 'repos/fixture/keda/issues' && args.includes('--slurp')) {
  // 首屏统计独立读取 GitHub；刷新阶段也记录此调用并禁止混入单条同步。
  response = [[]]
} else if (endpoint === 'repos/fixture/keda/issues/559') {
  if (mode === 'failure-issue') {
    process.stderr.write('HTTP 404: controlled upstream failure\n')
    process.exit(1)
  }
  response = {
    number: 559,
    title: mode === 'failure-pr' ? 'Xray - incomplete sync' : 'Xray - after sync',
    html_url: 'https://github.com/fixture/keda/issues/559',
    state: 'open',
    body: '',
    user: { login: 'fixture-user' },
    labels: [{ name: 'agent/ready', color: '0052cc' }],
  }
} else if (endpoint === 'repos/fixture/keda/pulls/777') {
  if (mode === 'failure-pr') {
    process.stderr.write('HTTP 404: controlled PR failure\n')
    process.exit(1)
  }
  response = {
    number: 777,
    html_url: 'https://github.com/fixture/keda/pull/777',
    draft: false,
    state: 'open',
    merged: false,
    mergeable: true,
    head: { ref: 'fixture-branch', sha: 'head-sha' },
    base: { sha: 'base-sha' },
  }
} else {
  process.stderr.write(`Unexpected GitHub CLI call: ${JSON.stringify(args)}\n`)
  process.exit(1)
}
process.stdout.write(`${JSON.stringify(response)}\n`)
