REJECT

## BLOCKER

- [rv-1 / FR-1] 补验的 `fearly` 和 `flater` 均由 `invoke_commit_recovery` 进入，且 `override=True`。两次运行区分了暂存前后，未证明默认摘要与覆盖摘要两条路径分别通过真实入口。`observe.py` 读取的是 `has_current_evidence`，无法证明 `failure_summary_override` 实际生效。需提供两条摘要路径各自的真实调用记录及接手进程实收内容，证明长输出中段的关键断言均未丢失。第二轮仍存在阻塞项，转人工裁决。
