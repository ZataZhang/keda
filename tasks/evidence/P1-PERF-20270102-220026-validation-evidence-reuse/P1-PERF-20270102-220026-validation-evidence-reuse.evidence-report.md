# 验证结果与限制

实现提交 `42298ab8971cc26eccd3e61f22059be1d4c4e99f`，树 `85beb092ad258dd9ce2b5e6516eb98fe390a7ea8`，开发基线 `fedcb6f5f0ef634025ef9d07b4bf89dbb323e69d`。macOS，Python 3.13，真实 kc、SQLite、Git、本地 wheel 和隔离安装。托管接口及外部模型使用本地替身，不能证明 GitHub 权限或替代独立验收。

待授权的真实托管仓库验证、独立 verifier、CI 最终结论和人审。未勾选验收项。

- FR-1 [追加记录和改变预期](rv-1.md)
- FR-2 [包内容与权限](rv-2.md)
- FR-3 [基线与原始证据](rv-3.md)

本地 just test 250 项通过，定向 pytest 202 项通过，范围重叠。原始记录按组保留在隔离目录，包括 rN.log、observations、forge-state.json、Git bare 和 console.db。脱敏摘要汇入本目录 demo-delivery.txt 与上述三份记录。
