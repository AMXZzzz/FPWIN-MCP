# 让 AI 在 Pro7 副本中复制和修改程序

适用于 FPWIN-MCP v0.18.0。没有输入文件可以[新建工程](new-projects.md)。本文的示例只用公开的 [Mixed.pro](../demo/Mixed.pro)。执行文件操作无需 Pro7，不会连接 PLC。要核对编译结果，请用已安装的 Pro7 [离线全编译](pro7-automation.md)。

## 复现一个跨工程复制

在当前源码根目录安装并运行[示例脚本](../examples/native_copy.py)。每次使用新的空输出目录。

```powershell
py -3.12 .\install.py --source --root ".\demo" --output ".\work\copies" --skip-index
.\.venv\Scripts\python.exe -I -X utf8 .\examples\native_copy.py --output ".\work\copy-test"
```

脚本通过真实 stdio 会话打开测试工程，给内嵌 ST 中的 DT100、DT101 配置同地址变量，分别生成以下副本。中间副本也保留在指定的输出目录内。

| 文件 | 可以核对的内容 |
| --- | --- |
| `Source/Source.pro` | 新建 `SamplePair`、`DemoPlus`、`DemoWorker`、`DemoMain` 和 `AnotherLD`。两个新程序均绑定到 `Programs` |
| `CopyResult/CopyResult.pro` | 只指定 `DemoMain` 进行复制。包含依赖的 DUT、函数、FB 和全局变量。任务中只有 `Program_1`、`DemoMain`。全局变量 `G_CopyResult` 的最终地址为 `%MW5.153` |
| `Refactored/Refactored.pro` | 四个定义改名，同步声明、调用、函数返回赋值和程序绑定。`AnotherLD` 移至 20 ms 定时中断 |
| `Trimmed/Trimmed.pro` | 先移除调用方，再删除 FB、函数、DUT 和全局变量。保留原有主程序和 `AnotherLD` |
| `Channel/Channel.pro` | 将具名变量示例的 CH0 同时写入 PMX 和脉冲输出系统分配 |
| `ConvertedT/ConvertedT.pro` | 从复制结果免模板转换至 FP-XH 32k T 组。详见[换型前需核对的参数](plc-configuration.md#机型迁移) |

脚本输出 `verified=true` 表示副本已通过文件复核。`compiled=false` 表示脚本未启动 IDE。可让 AI 继续操作。

> 打开 CopyResult.pro，确认 DemoMain 的外部变量与 GVL 对应，并展示 DemoWorker 使用的 DUT 和函数。核对 Programs 任务顺序，列出 Program_1 中的内嵌 ST。仅报告文件证据。

## 如何使用预检与另存

1. 用 `open_project` 打开目标 `.pro`。先保存或撤销普通草稿。只读会话可以预检。
2. 选择下表的预检工具并核对返回内容。出现冲突、阻断原因或 `can_save=false` 时停止。预检不写磁盘。
3. 副本模式下调用对应的保存工具，传入原有业务参数、新副本名 `name` 和预检给出的 `plan_sha256`。换型只需把选定机型 `to_plc` 作为 `target_model` 连同名称和摘要传回。文件、库或参数变化后重新预检。
4. 以返回的 `path` 调用 `verify_saved_project`，再用 `open_project` 打开副本。另存后当前会话仍指向原件。继续修改时要明确选择上一步的副本。
5. 核对声明、任务、机型参数、地址和实际调用。保存前的编译缓存不能用于验收新程序。

| 目标 | 只读预检 | 另存新副本 |
| --- | --- | --- |
| 新建对象和绑定 | `inspect_pro7_additions` | `save_pro7_additions` |
| 跨工程复制 | `inspect_pro7_copy` | `save_pro7_copy` |
| 已有声明与 CSV 差异 | `inspect_pro7_variables` | `save_pro7_variables` |
| 删除、对象改名、调整调度 | `inspect_pro7_refactor` | `save_pro7_refactor` |
| 同步脉冲输出与 PMX | `inspect_pmx_channels` | `save_pmx_channels` |
| SFC 图形与关联正文 | `inspect_pro7_sfc` | `save_pro7_sfc` |
| 免模板换型 | `inspect_plc_migration` | `save_plc_migration` |

## 新建 LD、FB、FUN 和 DUT

`definitions` 可与[已有的新增参数](native-projects.md#预检新增计划)一起使用。下例可直接用于 `Mixed.pro`。仅加入函数和结构，不改变任务。

```json
{
  "definitions": [
    {"kind":"DUT","name":"SamplePair","variables":[
      {"name":"ValueA","type":"INT","initial":"0"},
      {"name":"ValueB","type":"INT","initial":"0"}
    ]},
    {"kind":"FUN","name":"DemoPlus","return_type":"INT","language":"ST",
     "variables":[{"name":"ArgX","type":"INT","scope":"VAR_INPUT"}],
     "code":"DemoPlus := ArgX + 1;"}
  ]
}
```

- `kind` 为 `DUT`、`FB`、`FUN` 或 `PRG`。DUT 只传名称、种类和字段。函数必须给出 `return_type`。函数与 FB 的 `enable` 取 `on` 或 `off`，默认关闭 EN/ENO。
- `language` 默认为 `ST`，只传程序正文。LD 和 FBD 传含网络的完整 `BODY … END_BODY`，可用 `get_pou_code` 分页读取并拼齐，保留原有网络结构。7.7.4 不能直接接收 7.7.5 的内嵌 ST 网络。
- `variables` 中的普通变量默认为 `VAR`，DUT 字段默认为 `STRUCT`。FB、FUN 可声明 `VAR_INPUT`、`VAR_OUTPUT`、`VAR_IN_OUT`。可用 `externals` 引用已定义的全局变量。
- 必须有可识别的本地 POU 目录。已核对的 FP-XH 布局可从空目录建立首个程序。每次最多 100 个新增项，每个定义最多 500 个声明。可用索引页、类型和记录布局仍有限制，遇到未识别结构会拒绝写入。

## 复制程序及依赖

先用 `open_project` 打开目标，再用 `source_path` 指向授权目录内的另一份 `.pro`、`.asc`、ZIP 工程包或可解析的 `.sul`。例如打开 `Mixed.pro` 后，可只对公开的 `Reference.asc` 做一次复制预检。

```json
{"source_path":"Reference.asc","names":["Main"],"task":"Programs","gvl":"GVL"}
```

预检可看到 `FB_Count` 与 `Main`。这是文件级演示，完整编译样本见上面的脚本。`names` 指定根对象，依赖按声明类型、外部声明和已识别调用递归收集。`task` 只绑定指定的程序，按输入顺序追加，不会复制源工程的整个任务配置。

检查 `objects`、`global_variables`、`bindings`、`reused`、`conflicts` 和 `unbound_new_programs`。目标中相同定义复用，同名不同定义或已有其他任务绑定会阻止另存。全部复用且没有变化时不重复写入。缺失或不唯一的已识别依赖、递归环和需要安装的外部库要先解决。静态分析无法穷举系统指令、间接引用和运行行为。

## 更新变量

在示例的 `Copied.pro` 上预检下面的变更。`owner` 可选工程自己的 GVL、POU 或 DUT。

```json
{
  "owner":"GVL",
  "changes":[
    {"name":"G_Demo","new_name":"G_CopyResult","address":"%MW5.150","comment":"复制结果"},
    {"name":"DemoA","new_name":"SourceValue"}
  ]
}
```

可指定 `type`、`initial`、`address`、`comment` 或 `new_name`。省略字段保留原值。仅全局变量支持固定地址。检查 `changes` 中的前后声明及 `changed_sources`，确认外部声明、直接引用和对应的内嵌 ST 一起更新。代码改名跳过注释、字符串、成员选择及命名实参的引脚名。重名、遮蔽局部变量、已识别的地址重叠会被拒绝。DUT 成员、已被调用的接口引脚不支持自动改名。类型、初值和其他引用还需由 IDE 编译检查。

批量更新 GVL 时，先用 `export_variable_csv(name="GVL")` 取得 `csv_text`。保留表头 `name,type,initial,address,comment,scope`，传入 `inspect_pro7_variables` 的 `variables_csv`，`owner` 仍选同一个 GVL。按名称匹配，检查 `added`、`unchanged` 和 `changes`。仅 `add_missing=true` 允许新增行。CSV 缺行不会删除变量。改名请用 `new_name`。一次最多 500 行，分页导出后每批只保留一份表头。

## 重构和任务

先打开例程生成的 `Source.pro`，向 `inspect_pro7_refactor` 提交下列参数。

```json
{
  "changes": [
    {"op":"rename_object","name":"DemoWorker","new_name":"CounterFB"},
    {"op":"rename_object","name":"DemoMain","new_name":"CountCycle"},
    {"op":"create_task","name":"AnotherLD","task":"Timer Interrupt","interval_ms":20}
  ]
}
```

检查 `impacts`、`blockers` 和 `can_save`。使用 `save_pro7_refactor` 时原样保留 `changes`，另传 `name` 与 `plan_sha256`。每批按序执行 1 至 50 项，失败时不发布部分结果。每步都回读声明、代码、任务和配置。已知两层索引内可拆分对象、声明、正文或空闲记录的叶页。

| op | 处理方式 |
| --- | --- |
| `rename_object` | 指定本工程的 PRG、FB、FUN 或 DUT。更新识别到的类型、函数返回、ST 直接调用、LD/FBD 块名和任务绑定。重名、只读库引用、未识别的表达式会阻止另存 |
| `delete_object` | 同步移除程序的任务绑定。存在调用方、类型引用或额外子对象时停止。需显式先删除调用方或移除其引用 |
| `delete_variable` | 用 `owner` 指定作用域。核对外部声明、显式地址、类型、初始化表达式、代码行和内嵌 ST 网络。被使用的接口保守拦截 |
| `unbind` | 解绑 `name` 所指程序，代码保留 |
| `move_program` | 移至 `task`，可传从 0 开始的 `index`。缺省追加。仅定时中断可指定 `interval_ms`，它会影响该任务内所有程序 |
| `create_task` | 用一个程序启用空预置任务。若标准 FP-XH 目录恰好缺少 `Programs`、`Interrupt 0` 至 `Interrupt 7` 或 `Timer Interrupt` 之一，可同时补建该任务及绑定 |

[松下任务列表](https://infohub.industry.panasonic.eu/data/fpwin/en/topics/t-0000014680.html)和[任务属性](https://infohub.industry.panasonic.eu/data/fpwin/en/topics/t-0000014681.html)说明调度和固定优先级。FP-XH 样本的任意命名循环任务会被 IDE 改名为重复的 Programs 并触发 C4001，因此拒绝此类创建。补建、解绑或重排后仍需核对中断条件、周期和调用顺序。

可用 `{"changes":[{"op":"delete_object","name":"DemoWorker"}]}` 验证拦截，`DemoMain` 的实例声明应出现在 `blockers`。工程外 HMI、其他工程、动态寻址和间接访问无法由这份文件穷举。此流程适用于普通原生工程，含 SFC 的图形编辑使用下一节的独立接口。

## 修改 SFC

可按[嵌套与回跳示例](sfc-creation.md)新建测试副本。打开原生图，先调用 `get_sfc_chart`，按 `id` 定位节点。`linked` 说明前后步是否连通。`body_resolved` 只说明是否关联独立正文。请查看 `condition.kind` 区分 `body`、`variable`、`address`、`constant` 和 `unresolved`。

Pro7 中供跳转使用的标签有独立名称。图中 `kind="label"` 的 `target` 给出目标步编号，`jump_ids` 是引用此标签的跳转编号。图中 `kind="jump"` 的 `label_id` 指向标签，`target` 指向目标步。改步名时保留标签名，改标签时同步更新它的全部引用。旧合成图里只有步名引用的记录显示为 `step_reference`，不能据此推断原生标签或终步。

`inspect_pro7_sfc` 接受程序名 `chart` 和 1 至 100 个按顺序应用的 `changes`。每项都传 `op` 和图元 `id`。以下编号应来自本次查询。

| `op` | 参数与限制 |
| --- | --- |
| `rename_step` | `name` 指定新步名，保留独立标签与跳转 |
| `rename_label` | `id` 指向标签，`name` 指定新标签名。`edits` 中的 `jump_ids` 列出同步修改的跳转 |
| `set_actions` | `actions` 用已有动作名称数组替换列表。空数组清空关联。未列出的动作和限定字段不会沿用 |
| `set_condition` | `condition` 指定本地 BOOL、布尔常量或已识别的位地址。已有独立正文时用 `set_body` |
| `set_body` | `body_id` 指向本节点关联的动作或转移正文。`code` 传完整 ST 正文或 LD/FBD 的 BODY。修改共享动作会影响其他引用该动作的步 |
| `redirect_jump` | `id` 指向跳转，`target` 指向同一序列中已有标签的目标步编号。仅支持回跳。修改后所有标签均需保留跳转引用 |
| `swap_branches` | `other` 指向同类的相邻分支入口，交换后继连接 |
| `insert_pair` | 在指定步和原转移之间插入一个转移和一个步。传 `condition`、`name` 和可选的 `actions`。优先复用空位，在已识别布局中可扩展连接表 |
| `remove_pair` | 以原图直线段的转移编号为 `id`，移除无独立正文的转移和后继普通步。先核对动作与跳转引用 |

保存前核对 `edits`、`elements`、`transitions` 和 `linked_transitions`。写入器会校验双向连线、跳转、条件与无关对象，并拒绝已识别的 FP 定时器动作重复使用。未知布局、未解析转移或无法无损还原的记录会停止。旧版 6.00.00 只读。含 SFC 的工程使用上述专用工具，不能混用普通程序写入器。

## 验证记录

| 场景 | 证据 |
| --- | --- |
| 示例创建两种程序、FB、FUN、DUT、外部声明及任务 | Pro7 7.7.5.0 离线全编译 101 步、0 错误、0 警告，保存后程序和任务回读一致 |
| 复制依赖、同步改名、修改地址和中文注释、CSV 差异导入 | Pro7 7.7.5.0 离线全编译 87 步、0 错误、0 警告。另对保存后的同类样本重新打开并全编译，结果一致 |
| ET 转 T，再用 IDE 保存的 T 转回 ET | 两次全编译均为 87 步、0 错误、0 警告。验证两组已识别的 FP-XH 32k 记录 |
| SFC 改步名、交换分支、插入、扩容、更新动作与 LD 正文、删除 | 升级后的旧图从 16 条转移增至 17 条，再增至 18 条，最后删回 16 条。三个副本均经 Pro7 7.7.5.0 全编译与保存回读，0 错误，各保留原样本 1 条 COM1 接收缓冲区警告 |
| SFC 嵌套和条件回跳 | 五图工程含三层分支、3 个标签和 4 个跳转，57 条转移均能读回。Pro7 7.7.5.0 离线全编译 1286 步，0 错误、0 警告。7.7.4 格式副本的图和 ST 子正文一致 |
| SFC 反例 | 在两个步中重复使用含 `TM_100ms_FB` 的同一动作，IDE 报错。预检已能识别该冲突。单独用一个步名引用替代标签、跳转和终步时，Pro7 报 C3020、C3024、C3010。新建接口拒绝该写法 |
| 工程快照与 ASC | 本机 Pro7 已分别生成 SFC 和常规工程的快照及完整 ASC，用 `verify_saved_project` 核对快照和导出文件。常规工程共 7 个对象，任务包含 3 个程序。导出没有执行编译 |
| 从 Pro7 生成的 ASC 复制回另一份原生工程 | 指定 `DemoMain` 与 `AnotherLD`，连同 DUT、函数、FB、全局变量和任务绑定另存，MCP 调用 Pro7 全编译 101 步、0 错误、0 警告 |
| [独立通讯服务](mewtocol.md) | 内存模拟、TCP/UDP 回环和模拟串口。未连接实体串口或 PLC |

以上 IDE 结果仅适用于列出的离线测试副本。7.7.4 兼容文件经过解析与回读，本轮没有使用 7.7.4 IDE 全编译。未验证在线下载、设备动作或运行等价性。
