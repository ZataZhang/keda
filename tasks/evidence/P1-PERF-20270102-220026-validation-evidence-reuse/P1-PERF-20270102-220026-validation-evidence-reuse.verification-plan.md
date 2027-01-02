# 复现步骤

从实现工作树根目录启动，激活工作树虚拟环境。T 为本机证据目录 scripts 的绝对路径，脚本不进入主线。各次独立生成临时 HOME、裸远端、证据与数据库，模型替身另起进程运行隔离安装断言。仅在本地 HTTPS 替身中模拟维护者身份和托管事件。

```sh
for group in full base missing auth foreign; do
    python "$T/fullv.py" "$group" > "$T/final-$group"
done
python "$T/probev.py"
```

真实入口为 kc run --repo-id demo --issue 1 --progress。独立探针核对远端对象、数据库、安装来源、授权差异、评论数和失败时签核日志。真实托管仓库复核另行执行。
