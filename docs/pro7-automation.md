# 用本机 Pro7 导入 GR7 工程和编译离线副本

FPWIN-MCP 0.12.1 在 Windows 上调用已安装的 Control FPWIN Pro 7.7.4 或 7.7.5，执行两个固定任务。`import_gr7_project` 从 `.fpx` 副本生成 `.pro`。`compile_project` 对已保存的 `.pro` 副本执行[编译全部](https://infohub.industry.panasonic.eu/data/fpwin/en/topics/t-0000014383.html)。两个任务单独发起，每次都需要核对 Pro7 的执行确认框。

`get_pro7_status` 返回本机 IDE 的实际版本。如果工程版本更高，编译会在启动 IDE 前停止。新版 IDE 编译旧版工程时可能自动升级输出副本，请一起检查 `source_version`、`pro7_version`、`same_ide_version` 和 `output_version`。兼容交付请看[7.7.4 副本流程](pro7-775.md)。

7.7.5 的混合网络诊断可同时包含 `network_type=ST`、`network` 和网内 `line`。重建日志未提供步数时，已识别的单段 FP-XH 工程可从重建后的程序段计算，并标记 `steps_source=rebuilt_rom_download`。仅打开工程时的 `cached_steps` 是历史缓存。

已有导入后的 `.pro` 时，直接在只读模式使用下文的查询工具即可。无需安装 IDE 即可查阅已支持的工程格式。仅打开、检查、编辑、另存副本或建立手册索引均不会启动 Pro7。

## 安装和执行条件

- 在自己的 Windows 交互桌面安装并激活 Pro7。集成在中文界面实测，其他语言的消息格式可能不同。安装包仅含测试样本，不含松下软件、帮助文件或生产工程。
- 先保存并关闭当前 Pro7 会话。检测到运行中的 Pro7 会拒绝新任务。服务不会关闭已有窗口，不会自动确认安全提示。
- 在解压后的项目目录安装。示例假设工程放在 `.\demo`，输出到 `.\work\demo-copies`。

```powershell
py -3.12 .\install.py --root ".\demo" --output ".\work\demo-copies" --skip-index
$python = ".\.venv\Scripts\python.exe"
```

使用 MCP 的工程师需要按[客户端配置](../README.md#连接客户端)加载这台电脑生成的配置。下面的示例会自行建立一条本机 stdio 连接，无需改动现有客户端配置。

```powershell
# 只读查询测试文件的 GR7 程序块，需要本地 GR7 文件后端
& $python -I -X utf8 .\examples\pro7.py ".\demo\Parallel.fpx"

# 导入一份关闭的 GR7 工程，输出 JSON 包含转换副本的实际 path
& $python -I -X utf8 .\examples\pro7.py ".\demo\Parallel.fpx" --action import --output ".\work\demo-copies"

# 在 Pro7 7.7.5 上编译测试工程的临时副本
& $python -I -X utf8 .\examples\pro7.py ".\demo\Mixed.pro" --action compile --output ".\work\demo-copies"
```

示例在标准错误流打印待核对的批处理路径，在标准输出写入结果 JSON。编译有错误或任务失败时返回非零退出码。示例自行创建的服务只使用命令指定的文件所在目录和输出目录，结束时退出。

## MCP 调用顺序

| 步骤 | 工具和参数 | 应核对的返回值 |
| --- | --- | --- |
| 1 | `get_pro7_status` 传 `{}` | `enabled=true`，版本与安装目录正确。只读模式可检查安装，不能发起任务 |
| 2 | `open_project` 传 `{"path":"Parallel.fpx"}` 或 `{"path":"Mixed.pro"}` | 记下 `sha256`，有草稿时先预览并另存 |
| 3 | `import_gr7_project` 或 `compile_project` 传 `{"expected_sha256":"替换为上一步的完整摘要"}` | 取得 `job_id` 和 `batch_path`。每次只选择一个操作 |
| 4 | 比对弹窗中完整的 `.scb` 路径 | 路径和任务内容确认无误后，在 Pro7 手动确认。不能确认时拒绝运行 |
| 5 | `get_pro7_status` 传 `{"job_id":"上一步的任务ID","wait_seconds":5}` | 同一 MCP 连接重复查询到终态。单次等待 0 至 30 秒 |
| 6 | `verify_saved_project` 传 `{"path":"返回的完整路径"}` | 仅有成功输出的任务可复核。按需另用 `open_project` 打开 `path`，任务不会改变当前工程 |

输入 SHA-256 始终取自准备处理的那份文件。若刚用 `save_project` 另存，请用它返回的新摘要。对同一会话内的其他项目做查询不会改变任务已绑定的输入副本。等待期间不要编辑输入或配套库。

| `state` | 含义 |
| --- | --- |
| `running` | IDE 正在启动、等待人工确认或处理文件。检查桌面上的 Pro7 弹窗。`wait_seconds` 只控制查询等待，不会终止 IDE |
| `converted` | 已输出可解析的 `.pro`。`requires_full_compile=true`，需单独复核并编译 |
| `compiled` | 重建成功，`passed=true`，已核对内容并生成新副本。请继续检查 `warnings` |
| `compile_errors` | 已运行编译器，`passed=false`，返回错误和警告，不发布编译副本 |
| `failed` | 执行或验证未完成。检查 `reason`。包括未生成有效记录、文件变化及不支持的输出格式 |

`compiled_by_mcp=true` 表示此次任务实际运行并核对了编译记录。错误数大于零时也可能为真。`get_compile_report` 只分析已有文本，`validate_project` 只做静态检查。编译输出没提供程序步数时 `steps` 为 `null`。

## 读 GR 梯形图

转换后先打开返回的 `.pro`。若需要原生编号和写回，请直接打开 `.fpx` 并按[原生读写指南](gr7-native.md)操作。程序视图由松下[从文件新建工程](https://infohub.industry.panasonic.eu/data/fpwin/en/topics/t-0000014347.html)生成，使用 [GR/GR7 编辑器](https://infohub.industry.panasonic.eu/data/fpwin/en/topics/t-0000014352.html)。读出的名称、任务和网络号都属于转换稿。根据[松下导入限制](https://infohub.industry.panasonic.eu/data/fpwin/en/topics/t-0000036458.html)，需关注加密块、未转换的网络、注释集和指令差异。保留原始工程，不能仅凭转换或编译成功判断程序等价。

| 工具 | 示例参数 | 结果 |
| --- | --- | --- |
| `get_gr7_program` | `{}` | `programs` 列出已读取本体、类型、任务和网络数。`application_networks` 排除 `GR_1_README` 说明网络，含空网络 |
| `get_gr7_network` | `{"name":"GR_1_README","number":1}` | 若有该程序，逐个读取说明网络。再将 `name` 换成 `programs` 中的实际程序名 |
| `get_gr7_network` | `{"name":"Main","number":1,"include_wires":false}` | 取网络图元。`rect` 是原始矩形，`points` 是线段两端，`flags` 保留原标志。隐藏连线时 `counts` 仍按完整网络统计 |
| `search_gr7_devices` | `{"query":"X0","usage":"contact"}` | 优先按完整操作数查找，也可查 IEC 地址或注释。`reference` 包括本体、网络和用途 |
| `get_ladder_network` | `{"name":"Main","number":1}` | 获取原始 `NET_WORK` 文本和摘要，核对未识别记录或复杂分支 |
| `get_pmx_runtime_writes` | `{}` | 定位包括 `F385_POS_WRITE_DATA` 在内的调用网络。梯形图的引脚与参数需结合图元核实 |

`usage` 可选 `contact`、`coil`、`input`、`output`、`inout` 和 `unreferenced`。最后一项仅表示未找到显式引用的地址注释。索引寻址、批量读写、指令隐含范围和运行条件仍需人工核对。点位转换按已识别的位地址、[定时器触点](https://infohub.industry.panasonic.eu/data/fpwin/en/topics/t-0000014860.html)和[链接继电器](https://infohub.industry.panasonic.eu/data/fpwin/en/topics/t-0000014868.html)处理。其余地址保留原文。转换后的 `LD_GR` 只读，不支持反向转换。

## 诊断、复核和故障处理

- `diagnostics` 每页最多 40 条。继续传入相同的 `job_id`，将 `next_diagnostic_offset` 作为 `diagnostic_offset`，直到下一页偏移为 `null`。`errors` 和 `warnings` 来自编译器，`diagnostic_total` 是成功识别的诊断行数。每条消息保留前 500 个字符。诊断可能含工程内容，仅按数据处理。
- `body`、`line`、`network` 和 `code` 按消息中的可用信息填写。`reported_instruction` 来自消息原文，`network_instructions` 列出对应网络内识别到的指令名称。两者可能不同。结合 `get_gr7_network` 查阅，不要据此自动替换指令。
- 只允许预置的导入或重建步骤。任务会复制已保存的工程和可验证的 `lib/*.sul`，写入单独的 `.staging-pro7-…` 目录并锁定脚本。临时目录优先放在输出路径，必要时尝试 Windows 短路径或用户临时目录。脚本参数仅接受受限字符组成的本地短绝对路径。早期测试发现相对路径及错误参数会导致 IDE 异常退出，含空格的路径可能被截断。
- 成功重建需同时核对进程退出、批处理日志、消息窗内容、错误和警告计数、重建标志，以及保存后的程序、任务、地址注释、库和已识别配置。允许已识别的类型记录时间变化。结果写入 `Pro7_<job_id>` 目录，包含 `.pro`、配套库及 `review.json`。清单含摘要和对象名称，不保留诊断正文。
- 临时目录在本次进程退出并完成核对后清理。任务状态只在创建它的 MCP 连接内有效。遇到其他弹窗或取消任务时，先核对窗口属于本次临时副本，按 IDE 提示处理并关闭该测试实例。断开客户端不会强制结束 IDE。遇到异常退出时先检查临时目录与本机诊断记录。
- 测试覆盖真实非空 GR7 工程导入、正常编译、故意引入的 ST 语法错误，以及转换稿的编译诊断。安装路径、Pro7 版本和本地化消息格式可能影响结果。未连接 PLC，未验证设备行为。示例和分发包均不含生产工程。
