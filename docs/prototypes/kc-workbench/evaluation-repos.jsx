import React from "react";
import { GitBranch, FolderOpen } from "lucide-react";
import { Grid } from "./shared";

// 仅用于原型浏览的能力标签，不改变题库分组和判分规则。
const topics = {
  监控与同步: [
    "monitor-partial-read",
    "monitor-distinct-history",
    "monitor-closed-dropped",
    "presence-response-loss",
    "supervisor-check-decisions",
  ],
  执行与恢复: [
    "protocol-cancellation",
    "retry-executor-choice",
    "remote-failure-reason",
    "deliberation-failure-isolation",
    "captured-process-final-output",
    "failure-handoff-across-claims",
    "content-timeouts",
  ],
  环境与配置: [
    "init-lock-ignore",
    "console-port-reuse",
    "skill-sync-opt-in",
    "repository-init-cli-gate",
    "standalone-operator-skill-refresh",
  ],
  日志与记忆: [
    "issue-log-resume-and-isolation",
    "daemon-safe-logging",
    "short-term-memory-records",
    "idea-local-wall-clock",
  ],
  交付与证据: [
    "structured-evidence-opt-in",
    "validate-prd-issue-anchor",
    "evidence-check-cli",
    "generated-pr-content-contract",
    "issue-create-ready-default",
  ],
  命令行: ["tty-repl-entry"],
  基础编程: ["fizzbuzz", "sort-edge-cases"],
};
const tags = new Map(Object.entries(topics).flatMap(([label, ids]) => ids.map((id) => [id, label])));
export const capability = (q) => tags.get(q.id) ?? "未分类";
export const repoName = (repo) => repo || "未绑定样例";
export const scopeKey = (repo) => repo ?? "__sample__";

export function RepoScope({ suites, scope, change }) {
  const repositories = [...new Set(suites.map((s) => s.repo))];
  return (
    <select aria-label="评测仓库" value={scope} onChange={(e) => change(e.target.value)}>
      <option value="">全部仓库</option>
      {repositories.map((repo) => (
        <option key={scopeKey(repo)} value={scopeKey(repo)}>
          {repoName(repo)}
        </option>
      ))}
    </select>
  );
}

export function RepositoryGroups({ catalog, open, covered, openHistory, filtering }) {
  const repos = [...new Set(catalog.map((s) => s.repo))];
  return (
    <div className="repository-groups">
      {repos.map((repo) => {
        const members = catalog.filter((s) => s.repo === repo);
        const questions = members.flatMap((s) => s.visible);
        const hidden = members.reduce((count, s) => count + s.hidden, 0);
        const Icon = repo ? GitBranch : FolderOpen;
        return (
          <section key={scopeKey(repo)}>
            <div className="bar">
              <Icon />
              <strong>{repoName(repo)}</strong>
              <span>
                {members.length} 个数据集 · {questions.length} 道{filtering ? "匹配题" : "开发题"}
                {!filtering && hidden > 0 ? " · " + hidden + " 道留出题" : ""}
              </span>
            </div>
            <Grid
              heads={["数据集", "版本", filtering ? "匹配题" : "开发题", "能力标签", "实测记录"]}
              rows={members.map((s) => {
                const labels = [...new Set(s.visible.map(capability))];
                const measured = covered(s);
                return [
                  <button className="link" onClick={() => open(s.id)}>
                    {s.id}
                  </button>,
                  <code>v{s.version}</code>,
                  s.visible.length,
                  <div className="capabilities">
                    {labels.length
                      ? labels.map((label) => (
                          <button key={label} onClick={() => open(s.id, label)}>
                            {label}
                          </button>
                        ))
                      : "仅含留出题"}
                  </div>,
                  measured ? (
                    <button className="link" onClick={() => openHistory(s)}>
                      {measured} 条 ↗
                    </button>
                  ) : (
                    "—"
                  ),
                ];
              })}
            />
          </section>
        );
      })}
    </div>
  );
}
