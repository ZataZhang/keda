# 长输出和无法解析的输出

2027-01-03，基线 fedcb6f5，代码 63b5b4627f12a941a128ec20ececc657f1be3f37，树 2863ceb41d534153bc7e22ffcceebbeb050384cc。macOS 隔离 HOME，真实 Git、SQLite、kc 和验证子进程。仅托管网络与外部模型使用确定性替身。

两端各 16,000 字符，中间写入两次输入、规则出处和断言。验证脚本和 kc 均退出 1。独立读回第二个进程的标准输入，保留三个空格、原始断言、命令和来源。只取最后 12,000 字符会丢失断言。托管替身的三条工单评论均不含中段模型名。另一组改用无格式输出，首尾事件都能在返工请求中读到。覆盖摘要另由 test_verification_recovery_process_receives_current_excerpt 通过真实子进程检查，没有在 CLI 注入内部摘要。

```text
exfinal calls 3 comments 3 token/sentinel False
rv_verify.py
input 1: grok-4.7
input 2: '   '
README.md section 2
AssertionError: expected grok-4.7, actual null
public contains middle False
fopaque calls 3 comments 3 token/sentinel False
opaque event Z9 / last event 123
```

## 补验默认摘要和覆盖摘要

在相同实现的干净工作树重新执行两次 kc run。第一组增加 entry.py，走暂存前验证。第二组只改文档，走暂存后验证。外部 Python 调用观察器只在 build_recovery_prompt 入口读取调用方的实际 retry_outputs、has_current_evidence 和传入的 summary，不写回变量。两组原始 SQLite 默认摘要长度均为 4000，均缺少 actual null。实际交给进程的是 invoke_commit_recovery 的本轮覆盖摘要，两组均保留实际值、两次输入、需求出处和真实命令。仅使用默认摘要会失败。另一个名为 failure_summary_override 的参数只在发布后重验分支以空 verification_results 调用，未把该函数的专项测试算作 CLI 路径。
