# 更换执行器、提交与人工接管

2027-01-03，基线 fedcb6f5，代码 63b5b4627f12a941a128ec20ececc657f1be3f37，树 2863ceb41d534153bc7e22ffcceebbeb050384cc。macOS 隔离 HOME，真实 Git、SQLite、kc 和验证子进程。仅托管网络与外部模型使用确定性替身。

旧实现将整份交接提示拼到后续返工请求，导致第二版同时含有两版标记。修复后以同样场景重新运行。授权候选为 codex、claude 两个隔离进程，完整调用中第 3、5 次是只读诊断。第 4 次收到第一版断言和检查入口参数的建议。其后实际提交第二版并重新检查，第 6 次只收到第二版断言。此时外部客户端添加 human/taken-over，日志为已由人工接管，退出 1，无后续执行或 PR。若沿用旧实现，最后一行执行器记录中的 first 会为 True，双标记断言会失败。

```text
fswitch3 calls 6 comments 2 token/sentinel False
heads ['dd746cb3d2ef8b8cbc8375866e583698a1ed0445', 'dd746cb3d2ef8b8cbc8375866e583698a1ed0445', 'ea1e6b1a10ea155ff3518cc691b76cec012f4f61']
2 codex first True second False guidance False
4 claude first True second False guidance True
6 claude first False second True guidance True
takeover: stopped, no PR
```

补验确认第一版 HEAD 的 entry.py 为 version = 1，第二版为 version = 2。第四次请求实收第一版完整 HEAD、待提交 README.md、同一命令连续失败 2 次、实际 null 的断言和输入不变时不要重复原尝试的说明。已证无效的方法是保留同一实现和修改、原样复跑命令。没有从操作轨迹猜测执行者意图。独立探针逐项删除上述六个事实中的一个，每次都拒绝。最后一次请求仅含第二版断言及对应新 HEAD。
