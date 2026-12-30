# GR7 并联网络、指令与离线工作站

v0.20.0 还提供[完整 PB 布局复核](gr7-native.md#复原复杂图形)，可将图元、助记符和指令顺序交给另一台电脑重建独立 PB。新建时增加边沿、F11 和部分乘除及浮点组合。以下说明整文件读写流程及既有测试记录。

FPWIN-MCP 0.21.0 支持直接重建原生 `.fpx` 的程序字和网格。工程结构由 Python 处理。读写外层文件时按下表选一种方式。全程只处理已获授权、未设置保护的工程副本。

| `get_gr7_native_status` 返回值 | 工作站需要什么 | 能处理的文件 |
| --- | --- | --- |
| `panasonic` | 匹配的本机文件组件和 x86 C# 编译器 | 默认方式。支持[已测的普通工程布局](gr7-native.md) |
| `records` | 私有 `.fpxprofile` 和对应工程 | 可在没有松下 DLL 的工作站上读写已收录的记录及其组合。陌生工程和新记录通常需要参考机 |
| `owner_aes` | 权利人自行提供的兼容 `.fpxparam` | 标准 AES-ECB 参数接口。仅用自建测试数据验证，未用真实松下工程确认这一方式 |

显式设置 `--fpx-profile` 后不会探测或回退到松下文件组件。`vendor_dll=false` 表示本次外层文件处理不调用松下 DLL。`available=true` 只说明后端可用。请用 `get_gr7_program` 确认具体工程可解码。Pro7 导入和编译仍各自需要本机 IDE。

## 在两台电脑上复现 27 步测试

两台电脑先按 [README](../README.md) 安装。在参考机上准备一份已关闭的空白测试副本。第一个 PB 应启用，前两行均为普通空行。以下路径可替换，目录应已存在。

```powershell
$python = ".\.venv\Scripts\python.exe"
& $python -I -X utf8 .\examples\gr7_parallel.py "D:\PLC\Tests\blank.fpx" --prepare-profile "D:\Private\blank.fpxprofile"
```

只将该副本及档案交给有工程权限的工作站。**档案包含明文工程数据**，应和源程序一样保管。不要上传到公开仓库、MCP 对话或分发包。输出文件名不能已经存在。

在第二台电脑上执行以下命令。

```powershell
$python = ".\.venv\Scripts\python.exe"
& $python -I -X utf8 .\examples\gr7_parallel.py "D:\PLC\Tests\blank.fpx" --fpx-profile "D:\Private\blank.fpxprofile" --output "D:\PLC\Review"
```

[示例](../examples/gr7_parallel.py)通过独立的 stdio 进程写两个网络，分别为 21 和 6 步。它检查程序字、网格、地址注释和落盘文件。应返回 `backend=records`、`steps=27`，且 `verified` 中的 `same_binary`、`same_program` 和 `same_address_comments` 均为真。重跑时用 `--name` 指定新目录名。另用支持该机型的 GR7 打开输出副本并离线检查。

要让本机生成的 MCP 配置使用档案，可在安装时传入同一参数。

```powershell
py -3.12 .\install.py --root "D:\PLC\Tests" --output "D:\PLC\Review" --fpx-profile "D:\Private\blank.fpxprofile" --skip-index
```

## 为自己的工程准备档案

在参考机运行以下命令。省略 `--plan` 时只收录原工程记录，适合阅读和比较。若需更改程序，先列好备选操作，再在参考机生成新档案。

```powershell
& $python -I -X utf8 -m fpwin_mcp.fpx_profile "D:\PLC\Tests\blank.fpx" --output "D:\Private\review.fpxprofile" --plan "D:\Private\review.fpxplan.json"
```

`review.fpxplan.json` 使用 UTF-8。最外层是备选方案，每组都从相同的原始副本开始。组内按顺序执行，每次都回读验证。这个例子要求第一个 PB 的第一行为空。

```json
[
  [
    {"operation":"parallel","args":{"name":"#1","number":1,"stages":["R0",[["R1","/R2"],["R3"]]],"outputs":[{"coil":"R4"}]}},
    {"operation":"device","args":{"name":"#1","number":1,"row":1,"column":10,"address":"R5"}}
  ],
  [
    {"operation":"rung","args":{"name":"#1","number":1,"contacts":["R0","R1"],"coil":"R6"}}
  ]
]
```

`operation` 可选 `parallel`、`copy`、`operand`、`rung`、`device` 或 `comment`，参数与下表及[基本编辑工具](gr7-native.md)一致。仅在本地方案中省略 `expected_sha256`。档案保存已验证的 16 字节记录映射，用文件头代码和创建字段限制适用范围，用 SHA-256 检查损坏。它不包含通用编解码参数。即使只有一个字符变化，也可能需要新记录。若遇到缺失，操作会停止，已暂存的版本保留。请在参考机用原工程和包含所需变更的完整方案重新准备。

`.fpxparam` 接口仅供有权使用对应格式参数的环境。文件内容为本地提供的 16、24 或 32 字节二进制参数。工具不包含厂家参数，不处理工程密码。不要将参数内容填入工具调用或配置。私有档案、方案和参数均已列入 `.gitignore`。

## 如何读指令和重建网络

1. `open_project` 打开工程，`get_gr7_program` 给出 `instruction_count`、`instruction_counts`、`instruction_words` 和 `reassembled_networks`。最后一项只统计有程序字、且按图元与指令重新编码后逐字相同的网络。
2. `get_gr7_network` 返回图元和 `topology`。后者由程序字还原，再以相同结构重建并比对全部网格字节。返回 `null` 时仍可检查原始图元或使用受限的指令级操作。
3. `get_gr7_instructions` 接受 `{"name":"#1","number":1,"offset":0,"limit":100,"include_flow":true}`。请求里的 `offset` 是列表记录序号。每条指令里的 `offset` 是该指令在网络内的首字偏移，`step` 是 PB 内步号，两者从零起计。`words` 保留原始十六进制字。
4. `flow.nodes` 按执行顺序列出条件。`START` 建立起始条件，`AND` 和 `OR` 合并前序节点及当前触点或比较结果，`EDGE` 表示边沿。`flow.outputs[].condition` 以首字偏移引用输入条件，无当前条件时为 `null`。返回的是完整网络的依赖关系，指令列表仍分页。未知指令或条件栈不闭合时 `flow` 为 `null`。
5. 编辑时传最新的整份工程 `expected_sha256`。按 `preview_changes`、`save_project`、`verify_saved_project` 的顺序另存并复核。具体参数见[原生读写流程](gr7-native.md)。

| 工具 | 输入要点 | 保护范围 |
| --- | --- | --- |
| `set_gr7_parallel` | `name`、`number`、`stages`、`outputs` | 目标须为普通空行或能精确重建的已启用网络。每行最多 10 列，输出末格为第 10 列，合计至多 32 行 |
| `copy_gr7_network` | `name`、`source_number`、`number` | 同一个 PB，从源指令重新组装程序字并保留原网格，目标须为空行。拒绝未知编码和跨网控制指令。检查重复线圈和数据写入 |
| `set_gr7_operand` | `name`、`number`、`offset`、`index`、`operand` | 用返回记录的首字偏移和 `editable_operands` 中从 1 起的序号。限同类同宽的 DT、I0DT、I5DT、WY、WR、I、K、H、T 和 32 位 `float_bits:` 字段 |

以下 `set_gr7_parallel` 参数表示先经过 R0，再从两个支路中取一路。上支路要求 R1 接通且 R2 或 R3 接通，下支路要求 R4 断开。之后分成两组输出。第一组经 R5 后同时驱动 R10、R11，第二组经 R6 驱动 R12。

```json
{
  "name": "#1",
  "number": 1,
  "stages": ["R0", [["R1", [["R2"], ["R3"]]], ["/R4"]]],
  "outputs": [
    {"contacts": ["R5"], "branches": [{"coil": "R10"}, {"coil": "R11"}]},
    {"contacts": ["R6"], "coil": "R12"}
  ],
  "expected_sha256": "<当前工程的完整摘要>"
}
```

`stages` 按串联顺序排列。字符串表示触点，数组表示两条或更多支路，每条支路又是一组串联条件。支持 `/R1`、`↑R1`、`↓R1`、普通 R 触点和已验证的 X、Y、L、T 组合。R 触点字编号 0 至 999，R 输出字编号 0 至 511，X、Y、L 字编号 0 至 99。普通位的末位是十六进制位号。T 编号为十进制 0 至 1023。输出支持 R、Y 的 `OT`、`SET`、`RST` 和 L 的 `OT`。实际地址范围、特殊继电器及堆栈容量需按具体 CPU 核对。

### 混合支路示例

下面的 `set_gr7_parallel` 示例要求 R0 接通，并且满足两条并联条件之一。上路比较 DT17 和 DT34，下路串联 R1 常开和 R2 常闭。公共条件成立后，R3 控制定时器，R4 控制两条数据指令。

```json
{
  "name": "#1",
  "number": 1,
  "stages": ["R0", [[{"compare": ">=", "bits": 16, "left": "DT17", "right": "DT34"}], ["R1", "/R2"]]],
  "outputs": [
    {"contacts": ["R3"], "timer": "T3", "mode": "TMX", "preset": "K31"},
    {"contacts": ["R4"], "branches": [
      {"function": "F0", "operands": ["K10", "DT2"]},
      {"function": "F22", "operands": ["DT10", "K2", "DT12"]}
    ]}
  ],
  "expected_sha256": "<当前工程的完整摘要>"
}
```

| 类型 | 支持的字段与取值 | 占用列数 |
| --- | --- | --- |
| 比较条件 | `compare` 可选 `=`、`<>`、`>`、`<`、`>=`、`<=`。`bits` 取 16 或 32，`left` 和 `right` 可用 DT、十进制 K、十六进制 H。可放在 `stages` 或输出支路的 `contacts` | 3 |
| 定时器 | `timer` 取 T 地址，`mode` 可选 TMX、TMY、TMR，`preset` 可用 K 或 DT | 2 |
| 数据指令 | `function` 可选 F0、F1、F20、F22、F23、F25、F27、F28、F35、F36。`operands` 按指令顺序给出，源可用 DT、K、H，末项为直接 DT 目标。F35 和 F36 只填一个 DT | 指令编号占 1 列，每个操作数占 1 列 |

先用 `get_gr7_instructions` 核对 `logic`、`operator`、`bits`、`time_base_ms` 和 `flow.outputs`。对 TMX、TMY、TMR，`set_gr7_operand` 的 `index=1` 表示编号，`index=2` 表示预置值。TMX 和 TMR 在 T255 与 T256 之间切换会改变编号的字数，须通过可重建网络的 `set_gr7_parallel` 整网调整。`float_bits:` 使用 GR7 文件的十六进制原始字段，含十进制尾数与指数。`0.23.0.dev1` 起可直接写 `REAL#3.5`，对应 `float_bits:403567E0`，详见[常量与导入验证](v023-dev1.md)。

合成程序字和网格测试覆盖 36 种比较组合、混合输出网络的 256 种条件组合，以及扩展地址增减程序步后的偏移复核。另用本机松下 7.7.5.0 文件组件，通过独立 stdio 会话对 `demo/Parallel.fpx` 的临时副本执行 7 次编辑。混合支路替换、触点及置位线圈换址、比较常量、定时器和 F0 操作数修改后，总步数从 27 变为 51。仅程序和网格分区有变化，第二网的起始步从 21 移至 45，程序字和图元不变。另存复核通过，再启动独立只读进程核对全部程序字。以上 51 步样本仅通过文件回读。v0.20.0 另用 GR7 2.21 打开并重存了 [47 步和 208 步示例](gr7-native.md)，程序字和网格均一致。

## 实测覆盖与限制

| 检查 | 结果 |
| --- | --- |
| FP0R、FP-XH 空白测试副本 | GR7 2.21 打开并再保存 27 步并联程序。按最终算法生成的两个正文分别与对应再保存文件逐字节一致，比较从字节偏移 448 开始 |
| 三输出逻辑 | 穷举 12 个布尔输入的 4,096 种组合，条件图给出的三个输出均符合各自表达式 |
| 一份 FP-XH ET 非空工程 | 19 个 PB，480 个网络，340 个带程序字。6,524 个字合为 2,878 条记录，5,959 个字有图元依据，565 个字归为推断的栈操作，未匹配字为 0。340 个网络都能从指令和网格重新生成原程序字 |
| 触点和线圈 | 77 个有输出的纯触点线圈网络全部能由条件和输出结构重建原程序字及网格，其中 56 个多行。将 23 行、78 字的网络在空行重建，独立回读通过 |
| 指令交叉检查 | 与同一工程的 Pro7 转换稿核对，26 种 F 指令的 307 次出现及 138 个比较表达式的频次一致。另识别 95 个定时器 |
| 无 DLL 的运行路径 | 三个工程均通过禁用松下组件调用的 MCP 子进程读写及回读，再由参考机的文件组件单独确认正文一致 |

`grid` 指有匹配图元和编码证据，`inferred_stack` 指由字码和栈关系推断，`structural` 只确认结构，`raw` 保留未识别内容。栈助记符及指令用途可查[松下 FP-XH 编程手册](https://industry.panasonic.eu/storage/custom-upload/Factory%20%26%20Automation/PLC/Manuals/mn_fpxh_cpu_programming_pid_en.pdf)。二进制对应关系来自样本比对。以上覆盖率仅适用于已测工程。未实现 GR7 全指令目录或任意网络自由汇编。当前 GR7 2.21 不支持该 ET 机型，ET 结果仅覆盖文件层。未对这些副本执行 PLC 下装、运行或现场验证。
