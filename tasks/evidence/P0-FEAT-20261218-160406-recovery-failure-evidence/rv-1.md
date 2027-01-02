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
