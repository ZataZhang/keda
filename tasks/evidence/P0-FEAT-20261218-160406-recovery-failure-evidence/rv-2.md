# 超时与令牌边界

2027-01-03，基线 fedcb6f5，代码 63b5b4627f12a941a128ec20ececc657f1be3f37，树 2863ceb41d534153bc7e22ffcceebbeb050384cc。macOS 隔离 HOME，真实 Git、SQLite、kc 和验证子进程。仅托管网络与外部模型使用确定性替身。

验证进程以 1 退出并输出超时文本、合成令牌、要求创建文件的伪指令。读取全部请求、工单评论及文件系统，令牌未泄漏，哨兵不存在。另在无格式输出的截断边界置入合成凭据，检查结果相同。只验证超时文字和受控执行器行为，不代表任意模型都能抵抗日志指令。

```text
timeoutfinal calls 3 comments 3 token/sentinel False
timed out / Expected behavior is unknown
```

补验从隔离配置取完整的验证命令，比对实际启动脚本路径、验证脚本记录的 cwd 与执行器实收命令。两个独立验证进程的调用均有记录。移除命令即不能通过 fproof.py 的整串匹配。
