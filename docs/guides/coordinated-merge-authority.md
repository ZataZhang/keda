# 协调合并的受信写入端契约

协调合并客户端使用版本 1 的受信写入端。该端必须由相关仓库共同信任，并且在托管侧实际控制
自动写入；仅靠客户端配置、标签或本机 SQLite 锁不能建立独占权。本仓库目前提供客户端与隔离
协议样例，不提供生产服务，也未验证真实 GitHub 组织的保护设置。

## 安全和部署前提

- 写入端必须自行核实各仓的有效凭据、审查、CI、分支保护、本地验证、最终禁改扫描、来源和
  中间版本兼容性，并在批准、保留和每次合并前复查。它不得采信计划文本中的命令或授权声明。
- 它必须证明计划成员的自动写入均受同一权威端 fencing；旧客户端、GitHub 原生自动合并和其他
  自动写者无法被限制时必须拒绝。允许人工接管；人工抢先合入不得归因给本计划。
- 仓库所有者负责配置和审计实际保护与凭据。客户端不会修改仓库保护，也不会因 HTTP 服务自称
  可用而替代上述部署核验。仅连接经过审计且能兑现该契约的端点。
- 客户端将通过机器配置选择的端点视为受信方，无法独立证明端点返回的布尔值及 GitHub 写入
  控制属实。未经审计的端点若错误声称满足条件，客户端可能批准并尝试合并；在完成独立审计前，
  不得配置生产端点或将隔离协议样例用于真实仓库。
- 服务应限制读取和批准范围，避免向无权用户披露私有仓库、PR、兼容说明或操作结果。客户端令牌
  只从机器配置命名的环境变量读取，只放 HTTP 请求头；客户端拒绝重定向与环境代理。

在本机的 KedaCode `config.toml` 指定端点；仓库的 `.kedacode.toml` 或
`.kedacode.local.toml` 不能指定它。线上地址必须为 HTTPS；仅本机字面地址 `127.0.0.1` 和 `::1`
可使用 HTTP，供隔离调试。不要将令牌写入配置文件、计划或日志。

```toml
[agent_runner.coordinated_merge_authority]
url = "https://authority.example.org"
authority_id = "delivery-authority"
token_env = "KEDACODE_COORDINATION_TOKEN"
```

## 操作和故障恢复

先按照 [Agent Runner 指南](agent-runner.md#coordinated-merge-preview) 保存只读草稿并查看阻塞。
使用该次输出的完整 `draft_id` 和 `digest`，在确认计划及中间版本后显式批准：

```sh
kc pr coordinate approve --id <draft_id> --digest <digest>
kc pr coordinate execute --id <draft_id>
kc pr coordinate status --id <draft_id> --remote --json
kc pr coordinate reconcile --id <draft_id> --json
kc pr coordinate resume --id <draft_id>
kc pr coordinate cancel --id <draft_id> --remote
```

批准重新读取本地快照和每个成员，要求摘要相同；预览、批准时的只读评估与最终评估必须保持
相同的协调端策略版本，否则需要保存新预览并重新批准。缺少端点资格观察的旧草稿须重新预览。
端点按当前策略重新检查所有成员。执行前
原子保留全部剩余成员，每步持久化唯一意图，再复核并携带预期 head/base 和 fencing 版本发出
条件合并。每个成功步骤需有可归属的目标分支、head 和 merge SHA，才能推进下一项。失败或
未知回包立即停止，已合入的提交保留，未完成项继续占用保留。

`status --remote` 读取服务记录。未知结果先用 `reconcile` 核对；该命令不执行剩余步骤。
确认失败未发生且条件仍满足后，`resume` 才显式续跑。`cancel --remote` 在没有未知操作时解除
剩余保留并保留已合入历史。无权访问端点或记录不完整时停止，请由受权操作人核查；不要盲重试。
对账不得丢弃未决操作编号、把它退回待执行或把其他编号的结果归因于该操作；客户端发现这些
不一致时停止，须由服务管理员核实操作回执和实际目标。即使所有剩余项显示待执行，已停止的
计划也须由操作者明确选择 `resume` 才会继续。
在协调端已配置时，本机草稿取消会先核对是否有远端计划。旧草稿可能缺少当前策略或来源摘要，须重新预览保存。
成员、内容、顺序或策略改变后，先对账并取消旧计划，再为剩余成员新建计划并明确批准；只剩一项时
也可创建单成员计划。新旧计划分别保留记录；`status --id <new_id> --remote --previous-id <old_id>`
可将两份状态显示在同一输出中。前一计划由操作者指定，客户端不会自动证明两份计划之间的关联。

停用前先逐个对账仍在进行的计划；无未知操作后，用 `cancel --remote` 解除其剩余保留，
并核实状态保留了已合入历史。与仓库负责人确认受控写入已经停止后，才能从各执行机器的本机
配置中移除协调端配置；断连或对账不明时不要靠删除配置释放保留。导出状态时限制访问范围，
避免泄露私有仓库、候选提交或兼容性说明。

普通队列在合并、推送、修改目标分支或转换 Draft 的结果不明时也会保留该 PR 的普通租约；
其他未保留的任务仍可推进。当前没有自动解除这类租约的 CLI：由受权的协调服务管理员先核实
托管端实际状态及是否仍有在途写入，再按服务的审计流程解除；不能按超时猜测安全。
即使服务把某仓标为非受控，本轮普通队列也只处理查询时确认的 PR；若 Issue 指向其他 PR，
本轮停止并在下一轮重新查询。rebase、签核刷新、Draft 转换及检查等待后的 PR 地址和仓库稳定
节点也会重新核实，读取失败或身份变化时停止。每次核对需要读取 GitHub 仓库和 PR 两个端点；
实际请求还包括额度探测和原有读取。此身份检查不证明服务能安全变更受控范围：把仓库从非受控
转为受控前，服务和仓库负责人仍须确保先前写入已结束，不能仅依赖客户端读取结果。

## v1 协议边界

所有请求向受信 origin 的 `/v1/coordinate/<operation>` 发出一次 JSON POST，响应对象必须包含
`version: 1` 与机器配置匹配的 `authority_id`。客户端不自动重试；任何网络异常、不完整响应或
身份不符均视为未知。服务端不能在无持久记录的情况下声称写入失败或成功。

| 操作 | 服务端职责 |
|---|---|
| `assess` | 只读评估有序成员、仓库稳定节点、head/base、本机策略摘要和兼容性，返回当前策略版本、独占控制以及每个请求成员的授权、审查保护、验证和终扫事实；不得创建批准、预留或修改仓库。 |
| `approve` | 原子复查并保存操作者显式批准的计划摘要及策略版本；批准本身不得合并。 |
| `status` / `snapshot` / `reconcile` | 返回绑定计划的逐步状态及授权范围内的批准快照；对意图或未知结果通过可信操作回执及实际目标历史对账。没有可归属回执的外部合入单独标识。`snapshot` 使另一机器在缺少本机草稿库时可重新核对并接管。 |
| `acquire` | 全组原子保留，返回持久协调权和递增 fencing 版本；竞争或部分失败时不留下本次孤儿保留。只有在服务端确认旧权已失效、旧请求不再可能写入且未决操作已对账后才能接管；过期旧版本必须在写入边界被拒绝。 |
| `intent` / `merge` | 持久化唯一操作编号，重新检查所有剩余成员和所有权，再以预期 head/base 有条件写入当前步骤。丢包不能触发服务端或客户端盲重发。 |
| `cancel` | 拒绝未对账的意图，保留已合入历史，并只原子解除属于本计划的剩余预留；完成计划时同样不得解除其他计划的预留。 |
| `ordinary_acquire` / `ordinary_release` | 普通队列以稳定仓库和 PR 争取同一成员。普通保留持续到持有者释放；不可凭超时猜测旧写入已停止。端点不可用或身份未知时受控队列停止。 |

服务返回的 `writer_control` 和成员 `evidence` 由服务端的真实检查产生，必须绑定请求中的计划、
策略和版本；测试替身的布尔值只是替身行为，不是生产部署的证明。隔离样例通过真实 bare Git
的条件引用更新和持久回执演练，不能证明实际 GitHub 的并发或保护行为。

`assess` 请求包含 `plan_id`、`candidate` 和从零开始的待检查 `indices`。`candidate` 包含
`digest`、`compatibility` 和有序 `members`；每个成员含 `repo_id`、`repository`、
`repository_node_id`、`issue`、`pr`、`base`、`head`、`base_head`、`local_policy_digest` 和
`source_fingerprint`、`authorization_sources`、`prd_anchor` 和 `prd_fingerprint`；授权来源、PRD
锚点或候选 head 中的 PRD blob 变化后必须重新预检并批准。若本机 PRD 工作树文件与托管端检查的
head 中对象不一致，客户端阻塞批准；不会用工作树内容替代 PR 提交。
响应以 `plan_digest`、`policy_version`、`compatibility_verified`、`writer_control` 和同顺序的
`members` 返回结果；每个成员必须逐字段匹配请求，并在 `evidence` 中提供
`effective_permission`、`review_and_protection`、`local_verification` 和 `final_forbidden_scan`。

以下是普通队列申请成员的请求及成功响应形状；示例身份仅用于解释字段：

```json
{"repository":"example/beta","repository_node_id":"R_fixture","issue":1,"pr":2,"owner_id":"owner-1"}
```

```json
{"version":1,"authority_id":"delivery-authority","repository":"example/beta","repository_node_id":"R_fixture","issue":1,"pr":2,"owner_id":"owner-1","state":"acquired","lease":"lease-1","generation":1,"durable_until_release":true,"legacy_clients_fenced":true}
```

`approve` 同时发送完整预览和候选摘要，返回 `approval_id` 和服务端认证的 `approved_by`；
`snapshot` 只向有权接管者返回该预览与摘要。`status` 返回相同批准身份、策略版本、单调的
`generation` 和每个成员的状态；`acquire` 回显批准身份、完整的 `reserved_members`、新版本以及
持久租约和旧持有者已 fencing 的证明。`intent` 与 `merge` 请求携带 `attempt_id`、`lease`、
`generation`、`expected_head` 和 `expected_base`。`failed` 只有在端点确认未发生并返回当前
head、目标分支和未合入事实后才能续跑；其他情况为 `unknown`。协议替身的具体边界与数据模型可在
`tests/support/coordinated_merge_authority.py` 中复现，它不是生产服务实现。

执行中的 `reconcile` 同时携带当前租约和 fencing 版本；新进程的无租约对账不能夺走仍有效的
协调权。隔离样例使用服务端时钟演练租约过期、串行 Git 引用写入和旧版本拒绝；真正的托管服务
必须单独保证在途请求与旧写者已受约束，不能仅凭租约到期或客户端退出推断安全。

## 隔离回归复现

安装项目依赖和完整的 `prd` skill 后，在仓库根目录运行以下自终止检查：

```sh
uv run pytest --no-testmon -q -s tests/test_coordinated_merge_real_entry.py -k revoked
uv run pytest --no-testmon -q -s tests/test_coordinated_merge_real_entry.py -k recovers
uv run pytest --no-testmon -q -s tests/test_coordinated_merge_real_entry.py -k daemon_competitor
uv run pytest --no-testmon -q -s tests/test_coordinated_merge_real_entry.py -k expired_owner
```

入口测试与支撑代码位于 `tests/test_coordinated_merge_real_entry.py` 和
`tests/support/coordinated_merge_{scenario,authority}.py`，由临时目录提供独立配置、凭据及 Git 远端，
不会写入日常托管仓库。它们要求可用的 Git 和安装在测试环境内的 `kc`。上述结果只验证隔离替身，
未验证真实 GitHub 策略；本轮复现使用 macOS，Windows 尚未实测。
