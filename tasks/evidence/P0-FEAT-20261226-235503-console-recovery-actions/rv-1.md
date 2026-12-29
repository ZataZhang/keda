# 同仓逐项确认

使用 65af0cc5 的服务端与 Chromium 正式看板 /app/dashboard，production composition。隔离的 Git、SQLite、FastAPI 和 Next 代理，仅 gh 与执行器使用替身。第二个客户端在预览后将 #43 改为 human/taken-over。三项中仅两项进入确认，#42 已受理，#43 未受理且提示已接管，#44 缺少工作流记录被跳过。刷新后 #42 仍显示失败，账本只有一次本地复查。录屏、窄屏截图与 trace 仅本地保留。

#44 没有复现未知写入，另以 tests/test_recovery_selection.py 覆盖评论响应丢失、跨进程去重、过期和原草稿保留。tests/test_console_recovery_preview.py 覆盖单项及批量结果未知。尚未在同一浏览器场景验证异仓同号和新会话回读。
