# 协调合并的受信写入端契约

协调合并客户端使用版本 1 的受信写入端。该端必须由相关仓库共同信任，并且在托管侧实际控制
自动写入；仅靠客户端配置、标签或本机 SQLite 锁不能建立独占权。本仓库提供客户端和未完成的
服务端组件，也未验证真实 GitHub 组织的保护设置。

本仓库已有服务端组件与显式启动入口：专属 SQLite 账本、受认证主体范围约束的协议编排、仅回环
监听的 HTTP 边界，以及 GitHub 条件 squash 写入和分支保护只读观察。产品端尚未独立验证所有授权、
最终来源、兼容性及普通队列写入边界，因此不能作为生产
协调端配置。保护观察即使显示满足，也无法证明 App 凭据未被其他写者持有或旧请求已结束。

账本只在同一个协调服务的持久数据库中原子保留成员；不要把客户端各自的 SQLite 文件当作共享锁。
服务数据库及所在目录须限制其他用户访问。升级前备份，回退前停止受控写入、对账未决操作并导出
计划与预留；普通队列保留不会因超时自动解除。GitHub 写入组件使用预期 head，并在 squash 提交
信息中记录随机操作号。对账还需要核实 GitHub App 合并者、目标分支、候选、提交父版本和目标
引用；任一事实不完整时保持未知或标为归属未核实。操作号不是托管侧独占控制的证明。
服务端还以固定只读查询核对 PR 的审批、checks 和 head/base；读取失败或结果漂移时拒绝，且不会
接受计划提供的任意 GraphQL。其他规则集、令牌权限和凭据独占等未证明的条件仍会阻止批准。

服务端禁改终扫从服务进程自身的机器登记加载仓库与规则，并重新计算预览使用的策略摘要；登记中须
唯一、启用且显式指定 GitHub 仓库身份。它以固定 Git 命令读取本地已有的批准 base/head 对象，
扫描新增和删除路径（包括重命名前后），不 fetch 或执行计划提供的命令。读取前后登记、路径或
策略不一致，以及对象缺失、差异不完整或路径无效时均显示未知；显式检查子模块指针变化，不能由
仓库的 diff 配置隐藏。命中规则时显示不满足。该终扫
不会证明本地验证、正式来源、兼容性、令牌权限或写入排他。

服务端还会重新读取登记仓库的 Issue、PR 和完整的短评论列表，以配置的写入 App bot 稳定身份
核实 Issue 中记录的 PR 分支。自动合并授权来源必须与服务端当前策略及 Issue 标签完全一致；
PRD 锚点、归档文件和内容摘要从当前 head 的本地 Git blob 独立核对。登记、策略、Issue 或 PR
读取前后漂移、评论不完整、关联作者无法确认、Git 对象缺失时返回未知。
对于声明的同仓 Issue，服务端独立读取状态和身份，并将声明与上游快照绑定到来源摘要；同仓
Stack 还需确认唯一已合入 PR 的目标，以及合入提交是批准的 base 和 head 的祖先。跨仓来源按
服务端私有登记读取固定 GitHub 交付查询，复用既有交付图、验收、标签绑定和已授权就绪探针规则；
快照、登记、标签或声明漂移、探针过期、权限不可读时拒绝。服务还从当前 Issue 声明复核整个计划
的组内硬依赖，不能由客户端隐藏依赖或更改计划顺序。批准摘要必须与服务重算的来源摘要一致。

跨仓来源的 `delivery-sources.toml` 及已有 `delivery-pins/` 记录须由服务用户拥有且仅所有者
可读写，目录不得允许组或其他用户写入；缺少可信记录时返回未知。跨仓 Stack 的最终复验报告目前
位于工作树内，尚无服务端独立可信的报告来源，服务端不会把该报告或客户端的来源摘要当作证明，
因此跨仓 Stack 仍返回未知。本机同仓 Stack 不依赖这份工作树报告。

仅当仓库登记的验证命令恰好是 `git diff --check`、没有额外 pre-commit 命令且 Issue 不要求
Realistic Validation 时，服务才对已固定的 base/head 运行等价的只读 Git 差异检查。PR 正文的
不合规标记或未完成签收会阻止通过；其他验证契约仍为未知，服务不执行计划或仓库提供的 shell 命令。
单成员计划没有中间版本，兼容性检查可验证；多成员计划仍需独立的兼容性证据，说明文字不能代替。
仓库 API 明确返回无写角色时会报告权限不满足，但有写角色不能证明当前令牌具有 Contents 写权限，
因此权限正例仍为未知。上述局部结果不能满足完整授权或建立写入独占。

### 隔离启动产品服务

以下入口只供隔离环境验证拒绝行为。服务默认不启动，只接受显式指定的私有机器配置文件；
它尚不能批准可执行计划。仓库负责人完成上述缺失能力及部署审计前，不得用于业务仓库。
将下面的占位值替换为隔离环境的绝对路径和测试身份，配置文件及父目录应只允许受信用户写入，
文件本身应仅供所有者读取；Windows 上还须由管理员核实等效 ACL。

```toml
[coordinated_authority]
enabled = true
database_path = "/absolute/private/directory/authority.sqlite"
listen_port = 8765
authority_id = "delivery-authority"
policy_version = "policy-v1"
writer_app_id = 12345
writer_actor_id = 67890
principal = "delivery-operator"
repository_nodes = ["R_example_node"]
can_approve = true
can_execute = true
client_token_env = "KEDACODE_AUTHORITY_CLIENT_TOKEN"
github_token_env = "KEDACODE_AUTHORITY_GITHUB_TOKEN"
```

在启动进程的环境中分别注入不同的客户端令牌和 GitHub App 令牌，再显式运行：

```sh
uv run python -m backend.api.coordinated_authority_server --config /absolute/private/authority.toml
```

监听地址固定为 `127.0.0.1`；跨机器访问须经经过审计的 TLS 代理并限制客户端访问。配置的
`repository_nodes` 是该令牌主体可读取和操作的范围，不能从计划扩张。终止服务不会释放未知操作
或普通队列的保留；重启后需先对账。不要将真实令牌写入 TOML、日志、命令行或证据文件。
如需终扫和来源复核，服务进程的 `KEDACODE_CONFIG` 须显式指向绝对路径的私有机器登记文件；在 macOS 上，
文件须由服务用户拥有，权限位不得授予组或其他用户访问，父目录的权限位不得授予其写入。权限位
检查不证明 ACL 安全，部署负责人仍须独立核验 ACL。服务会在每次扫描前后重读登记，不能将路径或
规则放在计划内。Windows 的私有登记 ACL 尚未实现核验，因此该终扫在 Windows 返回未知，直到等效
ACL 检查完成，来源复核同样返回未知；其他服务端门禁的原有关闭行为不变。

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

这两个普通队列操作都要求认证主体具备执行权限。登记范围缩小时，当前范围外的成员只在账本确认没有旧预留时才返回 `unmanaged`；已有协调预留继续阻塞普通队列。持有者可在范围调整后用原仓库身份、owner、lease 和 generation 显式释放自己的普通租约，其他主体仍无法释放。这个账本协议不证明普通 GitHub 写入本身已受 fencing；host 无法证明旧客户端与在途请求受控时，服务仍拒绝建立受管预留。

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
