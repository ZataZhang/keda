# 同版本包和授权变动

完整组的第六轮安装不同字节的 1.0 包，访客实际变成允许。另起授权组只改源码授权逻辑，保留旧包，安装后读取的模块摘要与新源码不符。两组均触发复跑并退出 1，未写入新通过标签。

实现提交 `42298ab8971cc26eccd3e61f22059be1d4c4e99f`，树 `85beb092ad258dd9ce2b5e6516eb98fe390a7ea8`，开发基线 `fedcb6f5f0ef634025ef9d07b4bf89dbb323e69d`。macOS，Python 3.13，真实 kc、SQLite、Git、本地 wheel 和隔离安装。托管接口及外部模型使用本地替身，不能证明 GitHub 权限或替代独立验收。

以下为独立进程读取的 Git 对象、SQLite 工作流汇总、命令计数和证据评论。每行数值按轮次、kc 退出码、安装后检查累计次数、证据评论数排列。最后两行分别取首次和末次检查。时间为原始 UTC。

```text
full base f74b40a63ac5d8d88e2a839f4ce72955da24f8ea head a4ddb0dc2ef8e74b1eb46afb5f637224e08e1365 tree 5ea36fc72e13c55b2df528c60d84588960c7b232
workflow_runs [('failed', 2), ('succeeded', 11)] comment evidence version=2 head=a4ddb0dc2ef8e74b1eb46afb5f637224e08e1365 base=f74b40a63ac5d8d88e2a839f4ce72955da24f8ea patch=3a8949df93d7d52d5e7240f902fc7d857c581b9a branch=kc-evidence/issue-1 count=3
cycle exit calls comments
1 0 3 1
2 0 5 1
3 0 6 1
4 0 8 1
5 0 10 1
6 1 11 1
场景 1 仅更新记录，原验证 `f241c2a52a212c0bc3813f960910386d394e3f48`（2027-01-02T16:59:21.258738+00:00），当前 `b533a773c57980ab9b555a42fb3eceaf8ea74694`。
installed/demoauth.py module wheel guest maintainer 1dc8fdd5dd98beb28138796486d14ace0b94a845cfa0b0c2dcc8a2fc0976a55a 5001f27718d3ca8bca258a1678c8ed2a2aab4c053c008b4776f8c9f75628b611 False True
installed/demoauth.py module wheel guest maintainer ca1c495969ce7fd945512a83fe1e3b56f0e04f1ce75d57e11b6c02730427caba df2b6b17fb7d3e21ec515b0bab11e8302dbd0e7516e28547f62752ec29964733 True True
auth base f74b40a63ac5d8d88e2a839f4ce72955da24f8ea head 3d46824e8603c8453b413a65193dca648bbfa953 tree ee0bc3b7c2c9245b273e1e6c077c59560cef2a7d
workflow_runs [('failed', 2), ('succeeded', 7)] comment evidence version=2 head=b533a773c57980ab9b555a42fb3eceaf8ea74694 base=f74b40a63ac5d8d88e2a839f4ce72955da24f8ea patch=25f79ccb1589df26ff9948dcd4a966e8cf5aea59 branch=kc-evidence/issue-1 count=3
cycle exit calls comments
1 0 3 1
2 0 5 1
3 0 6 1
4 1 7 1
场景 1 仅更新记录，原验证 `f241c2a52a212c0bc3813f960910386d394e3f48`（2027-01-02T16:59:21.340849+00:00），当前 `b533a773c57980ab9b555a42fb3eceaf8ea74694`。
installed/demoauth.py module wheel guest maintainer 1dc8fdd5dd98beb28138796486d14ace0b94a845cfa0b0c2dcc8a2fc0976a55a 5001f27718d3ca8bca258a1678c8ed2a2aab4c053c008b4776f8c9f75628b611 False True
installed/demoauth.py module wheel guest maintainer 1dc8fdd5dd98beb28138796486d14ace0b94a845cfa0b0c2dcc8a2fc0976a55a 5001f27718d3ca8bca258a1678c8ed2a2aab4c053c008b4776f8c9f75628b611 False True
```
