# 基线变化、缺件和外部引用

第一组在比对完成后用另一克隆推送 main，发布前拒绝旧基线。第二组用另一个 Git 仓库中同名、同内容的证据链接替换本地文件。第三组删除原始材料。三组均未给新提交签核，原评论未指向新提交。早期版本在外链组会执行命令并继续发布，本次已在命令执行前拒绝该来源。

实现提交 `42298ab8971cc26eccd3e61f22059be1d4c4e99f`，树 `85beb092ad258dd9ce2b5e6516eb98fe390a7ea8`，开发基线 `fedcb6f5f0ef634025ef9d07b4bf89dbb323e69d`。macOS，Python 3.13，真实 kc、SQLite、Git、本地 wheel 和隔离安装。托管接口及外部模型使用本地替身，不能证明 GitHub 权限或替代独立验收。

以下为独立进程读取的 Git 对象、SQLite 工作流汇总、命令计数和证据评论。每行数值按轮次、kc 退出码、安装后检查累计次数、证据评论数排列。最后两行分别取首次和末次检查。时间为原始 UTC。

```text
base base aab9fe84df3856f9a62aed396d6840f6c1f6a67b head b533a773c57980ab9b555a42fb3eceaf8ea74694 tree ee3cbc831806d1b4a1923b826d854e673290edfd
workflow_runs [('failed', 2), ('succeeded', 5)] comment evidence version=2 head=f241c2a52a212c0bc3813f960910386d394e3f48 base=f74b40a63ac5d8d88e2a839f4ce72955da24f8ea patch=25f79ccb1589df26ff9948dcd4a966e8cf5aea59 branch=kc-evidence/issue-1 count=3
cycle exit calls comments
1 0 3 1
2 0 5 1
3 1 6 1
installed/demoauth.py module wheel guest maintainer 1dc8fdd5dd98beb28138796486d14ace0b94a845cfa0b0c2dcc8a2fc0976a55a 5001f27718d3ca8bca258a1678c8ed2a2aab4c053c008b4776f8c9f75628b611 False True
installed/demoauth.py module wheel guest maintainer 1dc8fdd5dd98beb28138796486d14ace0b94a845cfa0b0c2dcc8a2fc0976a55a 5001f27718d3ca8bca258a1678c8ed2a2aab4c053c008b4776f8c9f75628b611 False True
foreign base f74b40a63ac5d8d88e2a839f4ce72955da24f8ea head b533a773c57980ab9b555a42fb3eceaf8ea74694 tree ee3cbc831806d1b4a1923b826d854e673290edfd
workflow_runs [('failed', 2), ('succeeded', 5)] comment evidence version=2 head=f241c2a52a212c0bc3813f960910386d394e3f48 base=f74b40a63ac5d8d88e2a839f4ce72955da24f8ea patch=25f79ccb1589df26ff9948dcd4a966e8cf5aea59 branch=kc-evidence/issue-1 count=3
cycle exit calls comments
1 0 3 1
2 0 5 1
3 1 5 1
installed/demoauth.py module wheel guest maintainer 1dc8fdd5dd98beb28138796486d14ace0b94a845cfa0b0c2dcc8a2fc0976a55a 5001f27718d3ca8bca258a1678c8ed2a2aab4c053c008b4776f8c9f75628b611 False True
installed/demoauth.py module wheel guest maintainer 1dc8fdd5dd98beb28138796486d14ace0b94a845cfa0b0c2dcc8a2fc0976a55a 5001f27718d3ca8bca258a1678c8ed2a2aab4c053c008b4776f8c9f75628b611 False True
missing base f74b40a63ac5d8d88e2a839f4ce72955da24f8ea head b533a773c57980ab9b555a42fb3eceaf8ea74694 tree ee3cbc831806d1b4a1923b826d854e673290edfd
workflow_runs [('failed', 2), ('succeeded', 6)] comment evidence version=2 head=f241c2a52a212c0bc3813f960910386d394e3f48 base=f74b40a63ac5d8d88e2a839f4ce72955da24f8ea patch=25f79ccb1589df26ff9948dcd4a966e8cf5aea59 branch=kc-evidence/issue-1 count=3
cycle exit calls comments
1 0 3 1
2 0 5 1
3 1 5 1
installed/demoauth.py module wheel guest maintainer 1dc8fdd5dd98beb28138796486d14ace0b94a845cfa0b0c2dcc8a2fc0976a55a 5001f27718d3ca8bca258a1678c8ed2a2aab4c053c008b4776f8c9f75628b611 False True
installed/demoauth.py module wheel guest maintainer 1dc8fdd5dd98beb28138796486d14ace0b94a845cfa0b0c2dcc8a2fc0976a55a 5001f27718d3ca8bca258a1678c8ed2a2aab4c053c008b4776f8c9f75628b611 False True
```
