# 失败后重启和换版

2540ce05，tree caf4b30284543ce6a3718c8da4e74a9288fc5f5b。独立临时仓库和 HOME，真实交付失败后将本地清单设为无效 JSON 对象。安全模式运行 kc daemon --repo-id repo --interval 1，唯一一次校验失败。停止守护进程，git commit --allow-empty 将 c7b119b 推进到 28b2aff，重启同一仓库。日志出现 allowance_exhausted。两次独立数据库连接读数一致。

```text
42|daemon_evidence_allowance|confirmed|1
42|local_evidence_check|rejected|1
```

没有新增实现调用、签字或远端写入。额度绑定原交付，失败后更换 Git 提交不能重置。gh 和模型使用进程替身。
