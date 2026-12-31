<p align="center">
  <img src="docs/assets/readme-header.svg" width="520" alt="">
</p>

<h1 align="center">FPWIN-MCP</h1>

<p align="center">
  <strong>让 AI 新建、读取、修改松下 PLC 工程，另存原生副本</strong><br>
  FPWIN Pro 7 工程 <code>.pro</code> · 用户库 <code>.sul</code> · FPWIN GR7 工程 <code>.fpx</code>
</p>

<p align="center">
  <a href="https://github.com/AMXZzzz/FPWIN-MCP/releases/tag/v0.26.0"><img src="docs/assets/readme-checks.svg" alt="v0.26.0 · 1014 local tests passed"></a>
  <a href="#快速安装"><img src="docs/assets/readme-runtime.svg" alt="Python 3.11+ · MCP stdio"></a>
</p>

<p align="center">
  <a href="https://github.com/AMXZzzz/FPWIN-MCP/releases/download/v0.26.0/FPWIN-MCP-0.26.0-win-x64-portable.zip"><strong>下载免安装包</strong></a> ·
  <a href="https://github.com/AMXZzzz/FPWIN-MCP/releases/download/v0.26.0/FPWIN-MCP-0.26.0-demo.zip">Demo</a> ·
  <a href="https://github.com/AMXZzzz/FPWIN-MCP/releases/tag/v0.26.0">发布</a> ·
  <a href="https://amxzzzz.github.io/FPWIN-MCP/">官网</a> ·
  <a href="README.en.md">English</a>
</p>

**FPWIN-MCP v0.26.0 正式版** 让 AI 助手编写松下 PLC 工程，也能通过独立的 MEWTOCOL 服务连接实体 PLC。Windows x64 免安装包自带 Python。

> **[v0.26.0 更新](docs/v026.md)**　联动修改 GR7 多个程序块，配置四组 FP0R 串口，[对照 GR7 与 Pro7 的串口参数](docs/v026.md#对照-gr7-与-pro7-串口)。用不同扫描周期模拟 K0 和定位时序。Pro7 支持用完好原件修复两类正文异常，并可在变量 CSV 重导出核对后另存副本。

- **原生工程读写**　新建、修改 Pro 7 `.pro`、未保护的 `.sul` 和支持的 GR7 `.fpx`，另存副本。GR7 支持增删改程序块和梯形图网络、离线仿真。完整 `.fpx` 读写需要兼容的本地文件后端。
- **工程分析**　一次读取工程树、源码、声明、任务、DUT 和 SFC。对比工程与标准库，从 ST 改动追踪到梯形图调用网络。
- **实机通讯**　读取 DT、监视触点、按授权范围写入并回读。[FP-XH 台架记录](docs/mewtocol.md)包含连续 4 个 DT 字和 2 个 R 点的写入、回读与还原。默认工程服务离线运行，不提供实机 Y 输出强制。

*Panasonic FPWIN Pro 7 and GR7 MCP for AI. Native project editing, offline GR7 simulation and live PLC monitoring via MEWTOCOL. [Capabilities and hardware verification](https://amxzzzz.github.io/FPWIN-MCP/capabilities/).*

**[让 AI 安装](#让-ai-自主安装)** · [试改一个 .pro](#试改原生工程) · [工具索引](#工具索引) · [AI 功能索引](https://amxzzzz.github.io/FPWIN-MCP/llms.txt) · [v0.26.0 更新](docs/v026.md)

用 [9 份合成 Demo](demo/README.md) 即可离线试用。受支持的 Pro 7.7.4、7.7.5 工程可直接编辑，无需先导出 ASC。预览差异后另存，保留原件。

## 能力范围

| 交给 AI 的任务 | 支持的操作 |
| --- | --- |
| 解析工程结构 | 展开[对象树](docs/native-projects.md)、POU 源码与声明、全局变量 GVL、嵌套 DUT、任务顺序和 SFC 步、动作、转移。对比 `.pro`、ASC、ZIP，追踪 FB 调用到具体梯形图网络。 |
| 新建和修改 Pro 7 工程 | [从零创建](docs/new-projects.md) FP-XH、FP0R、FP0H 工程。编辑 [ST、LD、FBD、梯形图内嵌 ST](docs/native-edits.md) 和支持的 [SFC 分支](docs/sfc-creation.md)，复制 POU 及依赖，修改变量与任务绑定。 |
| 维护用户库 | 独立[创建和读写未保护的 `.sul`](docs/sul.md)，增删改 FB、FUN、结构体 DUT，替换 GVL。对比多台整机的库缓存，安装前检查重名。 |
| 编写和仿真 GR7 | [新建 `.fpx`、增删改 PB 和梯形图网络](#让-ai-从零创建-gr7-工程)，[核对读回件](docs/gr7-readback.md)。支持[离线单步、断点和回放](docs/gr7-extra-ops.md)及 [FP-XH 串口仿真](docs/gr7-offline-xh.md)。完整文件读写需要兼容的本地文件后端。 |
| 修改配置与编译 | 修改 Pro 7 支持的[串口、以太网、保持区及机型](docs/plc-configuration.md)，检查 [PMX 定位表](docs/pmx.md)和 [FP0R 轴控制字](docs/axis-control.md)。预检 [7.7.5 转 7.7.4](docs/pro7-775.md)，调用已安装的 [Pro 7 全编译](docs/pro7-automation.md)。 |
| 查手册与监视 PLC | 检索[本机 Pro 7 和 GR7 手册](docs/offline-manual.md)。工程服务不连接 PLC。另行启用并授权 [MEWTOCOL 服务](docs/mewtocol.md)后，可监视变量、备份 DT 和受控写入。 |

**为什么只看到 82 个工具？** v0.26.0 用 `--read-only` 启动时会隐藏写入工具。用 `--output` 指定独立输出目录后，副本模式共 **131 个工具**，含只读工具。再加 `--pro7-ide` 可启用隔离窗口和变量 CSV 流程，共 **139 个**。用 `get_project_status` 检查当前模式。

## 让 AI 自主安装

把下面整段复制给能在本机下载文件、运行命令和配置 MCP 的 AI 助手。首次接入只读随包 Demo，也可以[手动安装](#先用-demo-试一次)。

```text
请在本机为当前 AI 客户端安装并配置 FPWIN-MCP v0.26.0，使用 stdio，服务名为 fpwin。
只读访问随包 demo。不要开启副本写入或独立通讯服务，不连接 PLC。

从 https://github.com/AMXZzzz/FPWIN-MCP/releases/tag/v0.26.0 获取发布文件。
Windows x64 下载 FPWIN-MCP-0.26.0-win-x64-portable.zip 和同版 SHA256SUMS。
核对压缩包的 SHA-256，校验失败就停止。通过后解压到用户目录中的独立文件夹。
在含 runtime 的目录运行下方自检命令。
.\runtime\python.exe -I -X utf8 -m fpwin_mcp --root .\demo --read-only --doctor
其他平台按该版 README 检查兼容性，支持时用独立 Python 环境安装并做同样的只读自检。

确认自检返回 0.26.0、82 个只读工具。将 --doctor 换成 --config toml（Codex）或 --config json（mcpServers）。
先备份客户端配置，只合并 fpwin。相同配置直接复用，同名配置不一致时先问我。
重新加载后，通过 fpwin 调用 get_project_status 和 list_projects，确认只读且能看到 9 份 Demo。
打开 Mixed.pro，检查 Program_1 的第 2 网，报告 DT100 和 DT101 的赋值。
报告版本、安装路径和验证结果。如需我授权或重启客户端，请说明待完成的步骤。
```

## 先用 Demo 试一次

下面用 `Mixed.pro` 测试客户端能否找到梯形图中的 ST 网络。这个示例无需安装松下软件。

1. **解压**　下载[免安装包](https://github.com/AMXZzzz/FPWIN-MCP/releases/download/v0.26.0/FPWIN-MCP-0.26.0-win-x64-portable.zip)，在含有 `runtime` 的目录打开 PowerShell。
2. **接入**　运行下方命令，将 `[mcp_servers.fpwin]` 合并到 Codex 配置并重新加载服务。其他客户端可用 [JSON](#连接客户端)。
3. **提问**　把下方问题发给 AI，核对它能否找到内嵌 ST 网络。

```powershell
.\runtime\python.exe -I -X utf8 -m fpwin_mcp --root .\demo --read-only --config toml
```

> 用 fpwin 打开 `Mixed.pro`，找出 `Program_1` 中的内嵌 ST 网络。DT100 被赋了什么值？DT101 是怎么算的？只读检查。

**核对结果**　AI 应定位到第 **2** 网，指出 `DT100` 的赋值为 `1234`，再由 `DT101 := DT100 + 2` 算出 `1236`。

[对话示例](#对话示例)　·　[能力范围](#能力范围)　·　[其他安装方式](#快速安装)　·　[工具索引](#工具索引)　·　[验证与限制](#验证与限制)

## 试改原生工程

在上面的 Demo 配置中，把 `--read-only` 换成 `--output .\copies`，重新生成[副本模式配置](#免安装包)并加载。用 `get_project_status` 确认 `mode` 为 `offline-copy`，再把下面的话交给 AI。

> 打开随包的 Mixed.pro，只把 Program_1 第 2 网内嵌 ST 中给 DT100 赋的值从 1234 改成 2345。展示差异，等我确认后另存为 Edited.pro。重新打开副本，逐网与原件核对，不连接 PLC。

**核对结果**　副本第 2 网应写着 `DT100 := 2345`，下一句仍是 `DT101 := DT100 + 2`。第 1、3、4 网和原文件保持不变。

调用顺序为 `open_project` → `get_ladder_network` → `set_st_network` → `preview_changes` → `save_project`。保存时传入 `name="Edited"` 和预览返回的 `diff_sha256`。从零新建工程用 `inspect_new_pro7_project` 和 `create_pro7_project`。

> [!IMPORTANT]
> 写入前请核对计划。跨系列换型会将 PLC 硬件配置、串口站号和保持区重置为目标机型默认值。保存副本后仍需在目标版本 Pro7 中全编译。使用云端 AI 客户端前，请确认允许共享工具返回的代码和路径。

<details>
<summary><strong>按文件格式查看读写范围与限制</strong></summary>

**工程结构**　从对象树追到声明、任务和程序正文。DUT 支持递归展开字段和数组边界。SFC 可查步、转移、动作和分支，未解析的条件单独标记。通过 `inspect_project_structure(path=...)` 只读查看旧工程。支持 `SC!VERS` 目录识别，已核对两份旧文件。[7.5.x 仍为合成测试](docs/offline-validation.md#原版-75x-样本)。

**原生工程编辑**　按[新增计划](docs/native-projects.md#预检新增计划)创建程序、追加全局变量和外部引用、绑定已有任务。也可从其他工程复制程序及依赖，预检重名冲突，更新已有变量和引用。支持[编辑已识别的 SFC 步、转移和分支](docs/native-edits.md#修改-sfc)。保存到新副本后仍需在 Pro7 全编译。

**Pro7 混合网络**　AI 可按网络号和网内行号追踪调用、定位编译错误。普通保存保留输入版本。另存旧版副本时先检查网络、指令、字符串和配套库，遇到无法确认的混合逻辑会停止。生成的副本仍需在 Pro7 7.7.4 中编译全部。

**Pro7 用户库独立编解码**　AI 可以直接读取、创建和修改未保护的 Unicode `.sul`（格式 99、101），也可以与多台整机的 `.pro` 缓存对比。文件操作无需安装 Pro7、`sc_base.dll` 或 .NET 编译器。将库安装到工程、编译调用方仍需 Pro7。见[用户库读写](docs/sul.md)和[验收记录](docs/sul.md#用-pro7-复核)。

**本机知识库与机型核对**　从电脑上已安装的 Pro7 帮助和 GR7 操作指南建立索引。可检索参数、代码示例和 GR7 手册页，按子型号核对指令、系统变量与地址变动。见[本机建库与检索](docs/offline-manual.md)和[功能支持表](docs/status.md)。

**PLC 配置工具**　本版可修改 FP-XH 的 COM0 至 COM3、FP0R 的 TOOL 和 COM1、FP0H 的 COM0 至 COM2。可按端口设置站号、波特率、协议、数据位、校验和停止位。[五份串口示例](examples/serial.json)均有原版 Pro7 保存记录可供核对。FP0H ET 和 FP-XH ET 可按组设置 IP、DNS、SNTP、用户连接与接收区。[网络示例](examples/ethernet.json)包括两组缓冲区和四个任务。三系列八组机型之间的[免模板换型](docs/new-projects.md)有布局限制。跨系列副本会重置 PLC 硬件参数和保持区，先检查受影响字段及固定地址。详见 [PLC 配置操作指南](docs/plc-configuration.md)。

**FP-XH 定位**　读取 PMX 的 6 个通道和每通道 20 张定位表。按 CPU 能力同步分配 0+1、2+3、4+5 插补组。已启用单轴可编辑 22 个参数和 7 个表字段。保存前可查 F385 调用、数据源和可能覆盖的字段。见 [PMX 操作与复核](docs/pmx.md)。

**GR7 原生读写**　按 PB 和网络号读取指令、条件关系和三套 I/O 注释。可编辑已识别的串并联支路、零步图形和指定操作数。用 [`inspect_gr7_program_body`](docs/gr7-native.md) 独立复核 PB 的程序段和绘图段。`structural_only` 表示只确认结构，无法据此推断执行效果。完整 `.fpx` 的读写仍需[本地文件后端](docs/gr7-portable.md)。

**Pro7 离线编译**　副本模式下可调用 Windows 上的 Control FPWIN Pro 7.7.4 或 7.7.5。默认由操作员核对并确认批处理提示。临时服务可单独授权一次指定任务，勿写入常驻配置。支持读取错误、警告、行号和网络号。见[导入和编译实操](docs/pro7-automation.md)。

| 输入 | 可读取与比较 | 可写入新副本 |
| --- | --- | --- |
| `.pro` 原生工程 | PLC 型号、系统配置、电脑连接参数、任务、对象、声明、库引用、ST、LD 和 FBD | 从零新建 FP-XH 32k、FP0H 32k、FP0R 16k/32k 工程及 SFC，跨工程移植硬件配置组。新增程序、FB、FUN、DUT、变量和任务绑定，修改声明、部分 SFC、ST 本体和单个图形网络，编辑或插入内嵌 ST，预检并另存 7.7.4 兼容副本。四种已识别的 FP-XH 记录布局额外支持部分通讯、系统和 PMX 定位字段、任务编辑、已核对布局的免模板换型和模板迁移 |
| `.asc` 导出文件 | PRG、FB、FUN、DUT、GVL 及已识别的纯配置型 ASC 片段 | ST 本体、LD/FBD 网络、内嵌 ST、已有 GVL 变量的固定地址 |
| `.zip` 导入包 | 逐个读取包内 ASC，保留其余成员 | 与 ASC 相同，按原成员路径重新封装 |
| GR7 `.fpx` | 无后端可查看文件头、预检合成工程。完整文件后端可用时查 PB、指令、条件、注释及两份工程的差异 | 六组机型建档、PB 增删排序、批量编辑、跨块移动网络。导入 Pro7 后，`LD_GR` 只开放[已验证的网络和字段](docs/pro-edits-extra.md) |
| 独立 `.sul` 用户库 | FB、FUN、结构体 DUT、GVL、字段、注释和本体 | 新建空库或带对象的库，增删替换对象，编辑 ST、LD 或 FBD。GVL 可替换 |
| `.pro` 引用的 `lib/*.sul` | 读取缓存中的库对象，核对配套文件摘要 | 通常原样复制库文件，降版时单独列出需转换的库。库缓存只读，单独编辑库需打开对应的 `.sul` |

**写入范围**　常规编辑先暂存。新增和降版先预检，再按计划摘要另存到新目录。仅在显式调用导入、导出或编译工具时启动本机 Pro7。普通编辑保存的 `.pro` 可能保留旧编译缓存，跨系列换型会清除旧程序段，需单独执行“编译全部”。重构和 SFC 使用各自的专用预检与另存工具。工程服务不包含设备连接工具。全项目均不提供 PLC 程序下装、强制 I/O 或运动控制。

</details>

## 对话示例

**试试 FP-XH 串口仿真**　以下提问只用内存里的合成数据，无需安装 GR7 或准备工程。

> 用 fpwin 的 trace_gr7_program 在内存模拟 FP_XH_T，选 fp_xh 模型和 watch 视图。保持 X0 接通，驱动 R1。DT0、DT1 初值为 0，COM1 初始发送未就绪。扫描两次，第二扫注入 tx_complete=true 和 rx_hex="4142"。逐扫列出 DT0、DT1、R9038、R913A、R913B。不连接设备，不写文件。

第二扫应读到 `DT0 = 2`、`DT1 = 16961`，三个触点都接通。[查看完整请求和模型假设](docs/gr7-offline-xh.md)

下面的例子只使用随包 Demo 或新建工程。按当前模式展开，复制一条指令即可。

<details>
<summary><strong>只读模式　·　工程树、调用追踪、内嵌 ST、GR7 仿真等 12 个示例</strong></summary>

| 只读任务 | 可以直接发给 AI 的指令 |
| --- | --- |
| 工程树 | 检查 `Mixed.pro` 的任务，分别列出已绑定和空任务。找到 `Program_1` 的本体编号和语言。 |
| 声明导出 | 读取 `Reference.asc` 的 `FB_Count`，按输入、输出列出类型，导出变量 CSV 文本。 |
| 测试库对比 | 对照 `Demo.sul`，分别检查 `Reference.asc` 和 `Line_B.asc` 中的 FB_Count，指出哪个文件与测试库不同。 |
| 调用追踪 | 在 `Line_B.asc` 中定位调用 `FB_Count` 的梯形图网络，列出程序名、网络号、标题和实例名。 |
| 通讯参数 | 打开 `Mixed.pro`，用 `get_communication_parameters` 读取 PLC 侧 COM1 的站号、模式和速度原始值，另列电脑连接参数。保留枚举代码。 |
| 内嵌 ST | 列出 `Mixed.pro` 中 `Program_1` 的各网络类型，解释第 2 网如何计算 DT101。 |
| 兼容副本 | 预检 `Mixed.pro` 另存为 7.7.4 的转换方案，列出阻断项，再对照 `Legacy.pro` 的独立 ST 本体。 |
| 安装预检 | 只检查 `Mixed.pro` 中是否登记了 `Demo.sul`，库名用 `Demo`。不要安装。 |
| GR7 支路 | 检查本机 GR7 文件后端。如果可用，在 `Parallel.fpx` 中定位写入 R10 的网络并解释并联条件。如果不可用，只读取文件头。 |
| GR7 新建预检 | 用 `inspect_new_gr7_project` 规划 `FP_XH_T` 测试工程。Inputs 用 R8 驱动 R0，Main 用 R0 串联并联组（R1 或 R2）驱动 R20。列出各块的网络数、程序步和本机整文件后端状态。不要写文件。 |
| 轴控制字 | 用 `decode_motion_control` 分别按 FP0R 的 F172 和 F171 解读 `16#10000010`。为什么一个表示反转，另一个表示绝对定位？不要连接设备。 |
| 离线扫描 | 在内存中规划 FP0R16 工程，唯一网络为 `{"stages":["X0"],"outputs":[{"coil":"Y0"}]}`。X0、Y0 初值均为关。用 `trace_gr7_program` 让 X0 依次为关、开、关，列出每次的 Y0 值。不保存工程。 |

</details>

<details>
<summary><strong>副本模式　·　新建工程、编辑 GR7 支路、离线编译等 8 个示例</strong></summary>

| 副本任务 | 可以直接发给 AI 的指令 |
| --- | --- |
| 创建工程 | 新建 FP-XH 32k ET 工程 CounterDemo，声明 INT 全局变量 G_Count，生成引用该变量的 MainCycle 程序，正文 `G_Count := 7;`，绑定 Programs。展示计划，另存并复核，不启动 IDE。 |
| 创建 SFC | 按[分支示例](docs/new-projects.md#顺序选择和并行)生成 Sequence，检查 7 条转移的前后步和条件，再预检 7.7.4 兼容副本。 |
| 创建 FP0R 工程 | 按 [verify_v018.py](examples/verify_v018.py) 的规格创建 FP0R16，核对 COM1 站号 12 和 InspectCycle 的 7 条转移，指出 Retry 回到哪一步。预检换到 FP-XH 32k ET 会重置哪些设置，先不保存换型副本。 |
| 新增原生程序 | 在 `Mixed.pro` 预检新增 `INT` 全局变量 `G_Demo` 和 `DemoStep` 程序，正文用 `G_Demo := 7;`，将变量加入 `externals`，程序追加至 `Programs`。确认后另存为 `DemoAdded`，回读绑定顺序，不启动 IDE。 |
| 编辑函数 | 把 `Demo.sul` 中 `F_Add` 的 `iValue + 1` 改成 `iValue + 2`。先展示差异，确认后另存并回读。 |
| 写回内嵌 ST | 把 `Mixed.pro` 的 `Program_1` 第 2 网中 DT100 的赋值改为 2345，保留其他语句和相邻网络。先展示差异，确认后另存副本。 |
| 离线编译 | 检查本机 Pro7 版本及组件状态，列出编译阻断原因。若已安装 7.7.5，编译 `Mixed.pro` 的临时副本，列出错误和警告，并标明网络号及网内行号。 |
| 修改 GR7 支路 | 先检查 GR7 文件后端。可用时，打开 `Branch20.fpx`，在 Main 第 2 网中找出驱动 R21 的条件，展示新增并联触点的方案。等我确认触点地址和插入位置后再编辑，另存并核对相邻网络和注释。 |

</details>

## 快速安装

| 下载 v0.26.0 | 适用环境 | 如何开始 |
| --- | --- | --- |
| **[Windows x64 免安装包](https://github.com/AMXZzzz/FPWIN-MCP/releases/download/v0.26.0/FPWIN-MCP-0.26.0-win-x64-portable.zip)** | 希望直接接入 AI 的 Windows 用户 | 解压后按[首次试用](#先用-demo-试一次)操作，内含 Python 运行环境 |
| [Python 3.12 离线包](https://github.com/AMXZzzz/FPWIN-MCP/releases/download/v0.26.0/FPWIN-MCP-0.26.0-win-amd64-cpython312-offline.zip) | 已装 64 位 CPython 3.12 的 Windows x64 工作站 | 内含依赖，在 `install.py` 所在目录安装 |
| [源码 ZIP](https://github.com/AMXZzzz/FPWIN-MCP/releases/download/v0.26.0/FPWIN-MCP-0.26.0-source.zip) | 开发或使用其他受支持的 Python 3.11+ 环境 | 安装时从本机配置的软件源获取依赖 |
| [Python wheel](https://github.com/AMXZzzz/FPWIN-MCP/releases/download/v0.26.0/fpwin_mcp-0.26.0-py3-none-any.whl) | 已有独立 Python 环境 | 使用 pip 安装，依赖另行提供 |
| [仅下载 9 份 Demo](https://github.com/AMXZzzz/FPWIN-MCP/releases/download/v0.26.0/FPWIN-MCP-0.26.0-demo.zip) | 已经接入 MCP 的用户 | 解压后将 `--root` 指向 `demo` |

[SHA-256 校验清单](https://github.com/AMXZzzz/FPWIN-MCP/releases/download/v0.26.0/SHA256SUMS)　·　[查看发布记录](https://github.com/AMXZzzz/FPWIN-MCP/releases/tag/v0.26.0)　·　[免安装包说明](docs/portable.md)

### 免安装包

在解压后的 `FPWIN-MCP` 目录中运行 `.\demo-check.cmd`，可检查握手并生成只读 JSON 配置。切换为副本模式时，在 PowerShell 运行下面的命令。它只允许在 `demo` 下读取输入，将结果另存到 `copies`。

```powershell
.\runtime\python.exe -I -X utf8 -m fpwin_mcp --root .\demo --output .\copies --config toml
```

`--root` 可替换为自己的工程目录，也可以重复指定。请把 `--output` 指向单独的副本目录。首次接入建议只读。

<details>
<summary><strong>Python 3.12 离线包与源码安装</strong></summary>

在含有 `install.py` 的目录打开 PowerShell。使用 Git 可直接获取本次发布的源码。已解压源码包或 Python 离线包的用户可跳过此步。

```powershell
git clone --branch v0.26.0 --depth 1 https://github.com/AMXZzzz/FPWIN-MCP.git
Set-Location FPWIN-MCP
```

先在只读模式下试用随包提供的 `demo` 文件夹。只使用测试样本时可以跳过本机手册索引。

```powershell
py -3.12 .\install.py --root ".\demo" --read-only --skip-index
```

需要另存副本时，指定一个单独的输出目录。`--root` 可重复传入。相对工程路径以第一个根目录为基准。

```powershell
py -3.12 .\install.py --root ".\demo" --output ".\work\demo-copies" --skip-index
```

如果电脑未安装 `py` 启动器，可以用 `& "D:\Python312\python.exe"` 替代 `py -3.12`。直接运行 `install.py` 时默认为副本模式，输出位置为项目内的 `work/`。

安装程序创建或复用项目内的 `.venv/`，执行依赖检查并通过真实 stdio 子进程完成握手。成功时打印版本、模式和工具数量。v0.26.0 只读模式为 **82** 个，副本模式为 **131** 个。程序随后生成 `fpwin.local.toml` 和 `fpwin.local.json`，不会改动任何客户端的全局设置。

**只查工程结构**　取得源码后可直接用 Python 标准库检查工程。下面的命令不安装依赖，也不启动 MCP 服务。

```powershell
py -3.12 -X utf8 -S -m fpwin_mcp.structure demo/Mixed.pro --view tasks --limit 2
```

</details>

### 各自在本机建立索引

使用 `install.py` 且未指定 `--skip-index` 时，程序会自动发现 Pro7 与 GR7，使用本机现有手册。在非默认安装目录，可用下列命令指定来源。只填写已安装产品的参数。显式指定目录时，仅索引本次列出的来源。

```powershell
py -3.12 .\install.py --root ".\demo" --read-only --help-dir "D:\Panasonic\Control FPWIN Pro 7" --gr7-dir "D:\Panasonic\FPWIN GR7"
& .\.venv\Scripts\python.exe -I -X utf8 -m fpwin_mcp --index-status
```

若没有本机资料，工程工具仍然可用。`--skip-index` 跳过建库。索引、手册、个人配置和用户工程均不随分发包提供。

免安装包可使用 `.\runtime\python.exe` 运行 [手册索引命令](docs/offline-manual.md)，无需安装程序。

## 连接客户端

在免安装包的 PowerShell 命令中选用 `--config toml` 或 `--config json`。使用 `install.py` 时，两份配置会保存在当前项目中。

| AI 客户端 | 免安装包 | Python 离线包或源码 |
| --- | --- | --- |
| Codex | `--config toml` | 复制 `fpwin.local.toml` 的 `[mcp_servers.fpwin]` 段 |
| 支持 `mcpServers` 的客户端 | `--config json` | 合并 `fpwin.local.json` 的 `mcpServers.fpwin` 项 |

```powershell
.\runtime\python.exe -I -X utf8 -m fpwin_mcp --root .\demo --read-only --config json
```

保留客户端原有的其他服务，加载新的 `fpwin` 条目。让 AI 先调用 `get_project_status` 查看模式与访问目录，再调用 `list_projects`。换电脑或移动目录后，请重新生成配置。

<details>
<summary>在 PowerShell 中检查连接、运行合成示例或重新输出配置</summary>

可独立复查安装或重新输出配置。下列命令使用虚拟环境的解释器，工作目录为项目根目录。

```powershell
$python = ".\.venv\Scripts\python.exe"
& $python -I -X utf8 -m fpwin_mcp --root ".\demo" --read-only --doctor
& $python -I -X utf8 -m fpwin_mcp --demo
& $python -I -X utf8 -m fpwin_mcp --root ".\demo" --output ".\work\demo-copies" --config toml
& $python -I -X utf8 -m fpwin_mcp --root ".\demo" --output ".\work\demo-copies" --config json
```

`--doctor` 验证初始化、工具发现及状态读取。`--demo` 用两份临时 ASC 验证对比和调用追踪，不需要用户工程或模型账号。仅指定工程目录和模式直接启动时，stdio 服务会等待客户端输入。`--read-only` 模式也可显式指定 `--output` 来复核历史副本。

</details>

### 升级与移除

关闭当前 MCP 会话，保留工程、已生成的副本和原配置。将新版解压到独立目录，沿用原来的根目录和访问模式生成新配置。验证后切换客户端的 `fpwin` 条目。需要回退时重新指向旧目录。移除时先删除客户端中的服务条目，确认工程和输出已备份后再清理本地安装目录。

## 典型工作流

[新建 FP0R 和嵌套 SFC](docs/new-projects.md#fp0r16嵌套-sfc-与降版)　·　[复制 POU 与依赖](docs/native-edits.md)　·　[设置硬件](docs/plc-configuration.md)

以下示例按任务分组。涉及 `.venv` 或额外脚本的命令使用 Python 离线包或源码目录。

<details>
<summary><strong>用随包 Demo 新增程序并复核</strong></summary>

从 Python 离线包或源码安装 v0.26.0 后，在含有 `install.py` 的目录运行以下命令。示例通过真实 MCP 会话读取 `demo/Mixed.pro`，导入三个变量，给已有的 `Program_1` 追加外部声明，新增 `DemoStep` 并绑定到 `Programs`。接着将内嵌 ST 的两个直接地址替换成指向相同地址的变量。示例只生成副本。重复运行请换一个空输出目录。

```powershell
.\.venv\Scripts\python.exe -X utf8 examples/native_program.py --output .\work\Named
```

生成 `DemoAdded` 和 `DemoNamed` 两个目录。后者是最终副本。已安装 Pro7 时，可按[离线编译指南](docs/pro7-automation.md)单独编译最终副本。实测 7.7.5.0 为 42 步、0 错误、0 警告。另见 [CSV 和外部变量参数](docs/native-projects.md)。

</details>

<details>
<summary><strong>修改内嵌 ST 与生成兼容副本</strong></summary>

| 目标 | 让 AI 调用的工具 | 关键检查 |
| --- | --- | --- |
| 读取或修改一个 ST 网络 | `list_ladder_networks` → `get_ladder_network` → `set_st_network` | 选择 `network_type=ST`，提交完整的 `st_code` 和该网络的摘要 |
| 在现有网络后插入 ST | `get_pou_code` → `insert_st_network` | 使用最新的本体摘要。`after_network=0` 表示插入到首网前 |
| 保存同版本副本 | `preview_changes` → `save_project` → `verify_saved_project` | 复核相邻网络、任务和库引用 |
| 生成 7.7.4 副本 | `inspect_pro7_downgrade` → `save_pro7_downgrade` | 对已保存的 7.7.5.0 `.pro` 先读差异和阻断项。仅在 `can_save=true` 时使用 `plan_sha256` 另存 |

空图形网与 ST 可合并为独立 ST。包含实际梯形图逻辑时，目前只转换简单赋值。测试中一份混合程序从 47 步增加到 52 步，交付前请在目标版本复编并检查剩余容量。[完整示例与限制](docs/pro7-775.md)

</details>

<details>
<summary><strong>新建和编辑 Pro7 用户库</strong></summary>

在副本模式中，可以让 AI 按以下顺序维护用户库。新建默认使用格式 101，修改时保留原库格式。

| 阶段 | AI 调用的工具 | 核对内容 |
| --- | --- | --- |
| 自检 | `get_sul_status` | `available=true`、`backend="portable"`、`vendor_dll=false`。对应 `--doctor` 的 `sul_native` 字段 |
| 打开或新建 | `open_project` 或 `create_sul_library` | 打开独立 `.sul` 或新建空库。工程里的库缓存只读 |
| 查看与编辑 | `get_sul_object` → `edit_sul_object` | 修改完整定义时传最新的 `staged_sha256`。只改 ST 时用 `get_pou_code` → `set_pou_code`，传本体的 `sha256` |
| 保存与复核 | `preview_changes` → `save_project` → `verify_saved_project` | 按最新 `diff_sha256` 另存。核对 `same_binary`、`same_objects` 和 `same_library_content` |

**安装前避免 C5042**　让 AI 用 `check_sul_install` 检查已保存的 `.pro`、导航器中的库名和相对工程目录的库路径。同名同路径返回 `skip`，若 `file_exists=false` 需恢复配套文件。遇到 `conflict` 或 `blocked` 时停止安装。只有 `should_install=true` 才调用现有安装流程。预检不会打开安装窗口或刷新库缓存。见[预检与构建脚本接入](docs/sul.md#安装前检查)。

<details>
<summary>独立验证格式 99 和 101 的创建、编辑与回读</summary>

安装后运行[用户库示例](examples/sul.py)。脚本另起一个本地 stdio 会话，在指定目录创建含 DUT、FB、FUN 和 GVL 的合成库，重开后将函数的 `+ 1` 改成 `+ 2`，另存第二份并校验两份文件。重复执行时请换用新的 `--name` 或输出目录。

```powershell
$python = ".\.venv\Scripts\python.exe"
& $python -I -X utf8 .\examples\sul.py --output .\work\sul-demo --name McpCheck101 --format-code 101
& $python -I -X utf8 .\examples\sul.py --output .\work\sul-demo --name McpCheck99 --format-code 99
```

`verified=true` 表示文件回读校验通过。`compiled=false` 表示示例未启动编译器。工程验收时，请在 Pro7 中安装库副本并编译实际引用它的 `.pro`。详见[用户库指南](docs/sul.md)和[只读预检示例](examples/check_sul_install.py)。

</details>

</details>

<details>
<summary><strong>查看官方依据并检查机型</strong></summary>

| 工具 | 参数 | 用途 |
| --- | --- | --- |
| `get_manual_status` | `{}` | 核对已安装语言、版本和缺页 |
| `search_manual` | `{"query":".fpx","product":"gr7","language":"zh"}` | 找到 GR7 操作指南原页 |
| `search_manual` | `{"query":"GR7 导入","product":"pro7"}` | 查看 Pro7 导入路径与限制 |
| `get_instruction` | `{"name":"F385","plc":"FP-XH C60T"}` | 核对同一编号的多个候选名称 |
| `get_system_variable` | `{"name":"sys_bIsFirstScan","plc":"FP7 CPS31E"}` | 查询目标机型的地址 |
| `check_plc_compatibility` | `{"plc":"FP-XH C60ET","issues_only":true}` | 在 `open_project` 之后筛选需核对的引用 |

</details>

<details>
<summary><strong>导入 GR7 或启动 Pro7 编译</strong></summary>

1. 用 `get_pro7_status` 确认 `enabled=true`，再用 `open_project` 打开已保存的文件。
2. 将 `sha256` 作为 `expected_sha256`。对 `.fpx` 调用 `import_gr7_project`，对 `.pro` 调用 `compile_project`。核对 Pro7 弹窗中的路径与 `batch_path` 完全一致，再决定是否执行。
3. 在同一连接中用 `get_pro7_status` 轮询 `job_id`。转换成功后打开返回的 `path`，调用 `get_gr7_program`、`get_gr7_network` 和 `search_gr7_devices`。先阅读 `GR_1_README`，再单独编译转换稿。
4. 仅 `state=compiled` 且 `passed=true` 表示此次重建通过。检查警告和 `verify_saved_project` 结果。详见[工作流、诊断和独立示例](docs/pro7-automation.md)。

</details>

### 读取 Pro7 编译记录

打开已保存、无草稿的 `.pro`。在工程同目录保存一份 Pro7 编译输出，默认文件名为 `FPWIN_Pro7_编译记录.txt`。调用 `get_compile_report`，默认参数为 `{}`。也可指定 `{"filename":"compile.log"}`。文件需包含一次编译从项目标题到错误数、警告数的完整文本，最大 4 MiB。

工具返回 `errors`、`warnings`、`steps`，并统计日志中出现的程序本体名称与当前工程匹配的数量。日志较旧、出现陌生名称、缺少程序代码统计等情况会使 `has_review_flags` 为真。没有警告标记也不能证明当前副本已编译。文本未绑定工程哈希，`project_match_proven` 和 `compiled_by_mcp` 始终为 `false`。

### 让 AI 从零创建 GR7 工程

> 使用 fpwin 检查本机 GR7 文件后端。在空目录预检一个 FP_XH_T 测试工程，Inputs 用 R8 驱动 R0，Main 用 R0 和并联条件 R1 或 R2 驱动 R20。给网络加注释。后端可用时创建 Lab20.fpx，重新打开，给 Main 增加 R3 并联支路并另存副本。核对 PB 顺序、程序步和注释。不要启动 IDE 或连接 PLC。

`inspect_new_gr7_project` 支持 `FP0R16`、`FP0R_C32`、`FP0R_T32`、`FP0R_F32`、`FP0R_C32CTT23` 和 `FP_XH_T`。预检无需模板或 DLL。`create_gr7_project` 按规格和计划摘要生成新文件及校验清单，完整 `.fpx` 需要兼容的本地文件后端。可试用 [Branch20.fpx](demo/Branch20.fpx) 或运行[六组机型示例](examples/verify_v021.py)。

### 复核 GR7 原生工程

**核对两个版本**　调用 [`compare_gr7_readback`](docs/gr7-readback.md)，传入两份已保存的本地文件路径及 `alignment_offset=0`。先看程序字、网格与分区，再检查重复网络导致的配对歧义。只改时间戳的文件可通过复核。此操作不从 PLC 上载程序。

**预演批量修改**　`inspect_gr7_batch` 可用同一组输入比较改动前后的指定点位。确认变更后用 `edit_gr7_batch` 暂存，再复核副本。`simulate_gr7_controller` 支持在内存里分段运行和回放。`TMX K0` 默认阻止执行，显式指定的假设只适用于仿真。

**直接读取和写回**　先调用 `get_gr7_native_status` 确认后端，再用 `open_project` 打开 `.fpx`，调用 `get_gr7_program`。按 PB 编号和网络号查 `get_gr7_network` 和 `get_gr7_instructions`，设置 `include_flow=true` 读取整个网络的条件关系。每次编辑都传最新的整份文件 `sha256`。核对 `preview_changes` 后调用 `save_project`，再用 `verify_saved_project` 复核。详见[嵌套并联和离线档案指南](docs/gr7-portable.md)。

**原样副本**　没有匹配组件或档案时仍可用 `inspect_gr7_project` 查文件头，或按下表建立供 GR7 人工修改的副本。

| 步骤 | 工具 | 示例参数 |
| --- | --- | --- |
| 1 | `open_project` | `{"path":"Parallel.fpx"}` |
| 2 | `create_review_copy` | `{"name":"Parallel_Checked","expected_sha256":"<步骤 1 的 sha256>"}` |
| 3 | GR7 | 打开步骤 2 返回的副本路径，完成修改、保存并关闭文件 |
| 4 | `compare_project` | `{"other_path":"<步骤 2 的 path>"}` |
| 5 | `verify_saved_project` | `{"path":"<步骤 2 的 path>"}` |

`same_header` 和 `same_payload` 比较字节。原样副本的清单只记录文件头和摘要，`same_program` 为 `null`。原生编辑的清单还比较 PB、程序步、网格和按地址排列的三套注释。GR7 保存时可能重排注释表。

<details>
<summary><strong>对比测试库和两个计数程序</strong></summary>

将测试库作为当前工程，可以在一次调用中对比最多八份其他文件。工具使用对象类型和名称配对，摘要包含语言、返回类型、声明、变量注释和完整本体。对象内部编号不参与摘要。换行、空白或注释变化也可能导致差异。

直接对照 `.sul` 用户库和 `.pro` 工程缓存时，`compare_libraries` 会排除默认 EN/ENO 引脚及正文末尾换行的存储差异，具体条件见[用户库指南](docs/sul.md)。

| 步骤 | 工具 | 示例参数 |
| --- | --- | --- |
| 1 | `open_project` | `{"path":"Demo.sul"}` |
| 2 | `compare_libraries` | `{"other_paths":["Reference.asc","Line_B.asc"],"kind":"FB","differences_only":true}` |
| 3 | `get_object_diff` | `{"name":"FB_Count","other_path":"Line_B.asc"}` |
| 4 | `open_project` | `{"path":"Line_B.asc"}` |
| 5 | `get_call_graph` | `{"name":"FB_Count"}` |
| 6 | `validate_project` | `{}` |

`same` 表示定义一致，`missing` 表示至少一个项目缺少该对象，`different` 表示已有定义之间存在差异。`sha256` 数组与返回的 `paths` 顺序一致，缺项为 `null`。若同时存在缺项和定义差异，状态为 `different`。选择 `kind="ALL"` 可同时比较 FB、FUN 和 DUT。检查整机接线、GVL 和任务时另用 `compare_project`。

</details>

<details>
<summary><strong>修改计数增量并另存</strong></summary>

下面的尖括号表示前一步的实际返回值。`expected_sha256` 来自本体或单个网络，`diff_sha256` 来自当前草稿的完整差异，二者不可互换。

| 步骤 | 工具 | 示例参数 |
| --- | --- | --- |
| 1 | `open_project` | `{"path":"Line_B.asc"}` |
| 2 | `get_pou_code` | `{"name":"FB_Count"}` |
| 3 | `replace_pou_text` | `{"name":"FB_Count","old":"value + 2","new":"value + 3","expected_sha256":"<步骤 2 的 sha256>"}` |
| 4 | `preview_changes` | `{"offset":0,"limit":12000}` |
| 5 | `validate_project` | `{}` |
| 6 | `save_project` | `{"name":"Counter_Checked","diff_sha256":"<步骤 4 的 diff_sha256>"}` |
| 7 | `verify_saved_project` | `{"path":"<步骤 6 的 path>"}` |

- `old` 必须在目标范围内唯一。完整替换 ST 时先按 `next_line` 读完全部代码，避免将分页片段作为完整本体传回。
- 修改内嵌 ST 时，先用 `get_ladder_network` 读 `st_code` 和网络摘要，再用 `set_st_network` 传完整正文。插入时用 `get_pou_code` 返回的本体摘要调用 `insert_st_network`。
- 修改 LD 时先调用 `list_ladder_networks`、`get_ladder_network`。替换文字时传入 `number` 及该网络的摘要。完整替换网络时应保留 `NET_WORK` 到 `END_NET_WORK` 的全部内容。
- 修改 ASC 或 ZIP 中的固定地址时，先用 `get_variables` 获得旧值。`set_variable_address` 接受 `name`、`variable`、`expected_address` 和 `new_address`。新地址使用 IEC 格式，由工程师根据点表或分配表确定。服务会拒绝已识别的地址重叠。
- 预览显示 `truncated=true` 时按 `next_offset` 继续读取。每次修改后需重新预览。配置编辑使用 `config_sha256`，模板迁移使用 `migration_sha256`。`discard_changes` 撤销当前连接的全部草稿。未保存时拒绝切换或关闭工程，进程退出会丢失草稿。

</details>

<details>
<summary><strong>保存与复核</strong></summary>

保存前重新核对输入文件和依赖库。服务在输出目录的临时子目录中写入、回读并核对声明、程序和配套库，通过后再发布至新目录。副本名只能包含 1 至 64 个汉字、字母、数字、短横线或下划线，不带路径或扩展名。已有目录不会被覆盖。成功后当前会话转向新副本。

```text
demo-copies/
└── Counter_Checked/
    ├── Counter_Checked.asc
    └── review.json
```

`review.json` 记录源文件、副本、变更、对象、PMX 字段和配套库的摘要，以及任务和 PLC 信息。F385 参数表达式只返回给客户端，清单不保存程序正文。清单包含工程对象名称，仍应按工程资料管理。使用 Pro7 编译并保存后，可再次调用 `verify_saved_project`。

| 返回字段 | 复核内容 |
| --- | --- |
| `same_binary` | 整个文件的 SHA-256 是否一致 |
| `same_library_content` | 独立 `.sul` 的格式、对象顺序和定义摘要是否一致，包含 GUID 和注释 |
| `same_objects`、`changed_objects` | 已解析的声明、程序、返回类型或对象名称是否变化 |
| `same_libraries` | 外部库引用及文件摘要是否变化 |
| `same_metadata` | PLC、任务中的程序顺序、版本是否变化 |
| `same_configuration`、`changed_settings`、`changed_blocks` | 配置字段、PLC 类型块、连接记录或 PMX 等原生数据是否变化。旧版清单及 ASC、ZIP 返回 `null` |
| `changed_pmx_fields` | 外部保存后变化的 PMX 字段。若清单或当前工程缺少可识别的 PMX 快照则返回 `null`。同时检查 `changed_blocks` 以发现预留区变化 |
| `type_block_time_only` | 在已识别的 Pro7 类型块中，是否仅保存时间字段变化。其他块与系统字段仍需独立核对 |

若文件摘要变化而对象一致，仍需检查工具未解析的内容。若对象有变化，请与源工程或保留的编译前副本做 `get_object_diff` 比对。清单用于复核，不提供防篡改签名，也不能还原丢失的代码。需要回退时重新打开保留的源工程。

</details>

## 工具索引

调用成功时，服务同时返回 JSON 文本和 MCP 的 `structuredContent` 对象。自动化客户端可直接读取结构化字段，失败时应先检查 `isError`，再读取错误说明。

<details>
<summary><strong>工程工具　·　按任务查找接口名称和参数用途</strong></summary>

| 分类 | 工具 | 用途 |
| --- | --- | --- |
| 无模板建工程 | `inspect_new_pro7_project`、`create_pro7_project`¹ | 从结构化参数生成原生 .pro、声明、程序、SFC 和任务绑定 |
| 硬件配置组 | `inspect_pro7_hardware`、`save_pro7_hardware`¹ | 跨工程移植输入、运动、串口、以太网或运行参数，支持同步换型 |
| 编译预检 | `inspect_pro7_build` | 检查已保存的 .pro，列出本机状态及 7.7.4、7.7.5 的处理路径 |
| 机型模板 | `find_plc_templates` | 在授权目录按目标机型分页试算模板兼容性。命中后仍需检查配置差异 |
| 一次读取 | `get_project_snapshot` | 读取完整对象树、声明、任务、源码、DUT 和 SFC。支持按部分筛选，省略路径时查看当前草稿 |
| 外部工程诊断与修复 | `diagnose_pro7_file`、`inspect_pro7_repair`、`save_pro7_repair`¹ | 诊断打不开的 .pro，使用相同布局的完好原件预检并修复两类已知异常，另存副本 |
| 工程结构 | `inspect_project_structure`、`get_dut_structure`、`get_sfc_chart` | 查询工程树、声明、任务、DUT 及 SFC 拓扑 |
| 变量 CSV | `export_variable_csv`、`save_variable_csv`¹ | 预览并按页另存变量，支持 MCP 六列格式及 Pro7 七列全局变量格式 |
| 原生新增 | `inspect_pro7_additions`、`save_pro7_additions`¹ | [新增程序、FB、FUN、DUT、GVL 变量和任务绑定](docs/native-edits.md) |
| 跨工程复制 | `inspect_pro7_copy`、`save_pro7_copy`¹ | 追踪依赖、复用相同对象、检查冲突，按需绑定任务 |
| 声明更新 | `inspect_pro7_variables`、`save_pro7_variables`¹ | 修改名称、注释、地址、初值或类型，按 CSV 更新 GVL |
| 原生重构 | `inspect_pro7_refactor`、`save_pro7_refactor`¹ | 检查变量、类型、代码和任务引用，按计划改名、删除或调整程序调度 |
| SFC 编辑 | `inspect_pro7_sfc`、`save_pro7_sfc`¹ | 预检步、动作、转移、跳转与相邻分支变更，复核后另存 |
| 会话 | `list_projects`、`open_project`、`get_project_status`、`close_project` | 列出候选文件、打开快照、查看状态、关闭 |
| 用户库读取 | `get_sul_status`、`get_sul_object` | 自检两种格式的独立编解码，分页读取单个库对象的可编辑定义 |
| 用户库安装前检查 | `check_sul_install` | 按工程内登记的库名和路径判断是否跳过安装，返回冲突原因和已有引用 |
| 用户库写入¹ | `create_sul_library`、`edit_sul_object` | 新建用户库，暂存单对象的新增、替换或移除 |
| GR7 | `inspect_gr7_project`、`get_gr7_native_status` | 不切换工程即可查看文件头，检查本机文件组件 |
| GR7 系统配置 | `get_gr7_system_registers`、`check_gr7_communication`、`set_gr7_serial_ports`、`set_gr7_retention` | 对照 Pro7 转换件的串口参数。FP-XH T 32k 支持 COM0 至 COM3 及保持区，四组 FP0R 支持 TOOL 和 COM1 |
| GR7 多程序块时序 | `analyze_gr7_timing` | 比较脉冲到达时刻与同一扫描中后续写入对结果的影响 |
| GR 梯形图 | `get_gr7_program`、`get_gr7_network`、`search_gr7_devices`、`get_gr7_steps`、`get_gr7_instructions` | 查网络、图元、地址引用、程序字及指令条件关系。前三个也可查 Pro7 转换稿 |
| GR7 建档 | `inspect_new_gr7_project`、`create_gr7_project`¹ | 无模板规划六组 FP0R、FP-XH 机型，检查文件后端后生成完整工程 |
| GR7 批量编辑 | `inspect_gr7_batch`、`edit_gr7_batch`¹ | 预检多步编辑，比较修改前后的观察点，再按摘要暂存 |
| GR7 读回件 | `compare_gr7_readback` | 对比两份已保存的工程，按位置及唯一匹配关系定位 PB 和网络差异 |
| GR7 离线仿真 | `trace_gr7_program`、`simulate_gr7_controller` | 跟踪扫描、观察点、断点和回放，核对初值、执行范围及模型假设 |
| GR7 整块编辑¹ | `edit_gr7_program_block` | 新增、删除、重命名、调整顺序、启停与复制 PB |
| GR7 分支与跨块编辑¹ | `edit_gr7_network`、`transfer_gr7_networks` | 局部编辑并联支路、嵌套输出和操作数，按范围移动或复制网络及注释 |
| GR7 程序块 | `inspect_gr7_program_body` | 独立编解码 `networks` 或 `body`，也可按名称导出已打开工程的 PB |
| GR7 编辑¹ | `splice_gr7_networks`、`set_gr7_rung`、`set_gr7_parallel`、`copy_gr7_network`、`set_gr7_operand`、`set_gr7_device`、`set_gr7_io_comment` | 插入、删除、整段替换、暂存串并联、同 PB 网络复制、同类操作数或地址替换、第一套 I/O 注释 |
| Pro7 批次 | `inspect_pro7_batch`、`advance_pro7_batch`、`list_pro7_jobs` | 按摘要逐项处理最多 16 个离线任务，查看本会话的历史记录 |
| Pro7 隔离窗口 | `open_pro7_ide_copy`、`get_pro7_windows`、`manage_pro7_window` | 需显式启用 `--pro7-ide`，仅操作本会话创建的副本 |
| IDE 变量表 | `export_pro7_ide_csv`、`inspect_pro7_ide_import`、`import_pro7_ide_csv`、`verify_pro7_ide_csv`、`save_pro7_ide_csv_copy`¹ | 预览变量替换，按确认名单导入，重新导出核对后从原始声明生成副本 |
| Pro7 状态 | `get_pro7_status` | 检测本机安装、等待任务，按页读取诊断 |
| 本机 Pro7¹ | `import_gr7_project`、`compile_project`、`export_pro7_project` | 用临时副本执行 GR7 导入、全编译或工程快照与 ASC 导出 |
| 对象 | `list_objects`、`get_variables` | 按种类、名称、变量、地址或注释检索。`io_only=true` 仅列出物理 I/O |
| 程序 | `get_pou_code`、`search_code` | 分页读取 ST/LD，按字面量查找行和网络 |
| 梯形图 | `list_ladder_networks`、`get_ladder_network` | 读取标题、网络文本及网络摘要 |
| 比较 | `compare_project`、`compare_libraries`、`get_object_diff` | 整机差异、多库定义比较、单对象差异 |
| 检查 | `validate_project`、`get_call_graph`、`get_compile_report` | 检查地址、声明、引脚及静态调用关系，读取已有 Pro7 编译记录 |
| 复核 | `preview_changes`、`verify_saved_project` | 查看草稿差异、复核已保存副本 |
| 本机手册 | `get_manual_status`、`search_manual`、`get_manual_topic` | 索引状态、中英文检索、Pro7 章节和 GR7 PDF 页 |
| 机型与资料 | `list_plc_types`、`get_instruction`、`get_system_variable`、`get_system_register` | 子型号、指令、系统变量及配置字段说明 |
| 机型核对 | `check_instruction_support`、`check_plc_compatibility` | 按 Pro7 机型表核对单条指令或整个工程 |
| 配置读取 | `get_plc_configuration`、`get_system_registers`、`get_communication_parameters`、`get_plc_serial_ports` | PLC 型号、系统字段、电脑及 PLC 端口参数 |
| 配置对比 | `compare_plc_configuration`、`inspect_plc_migration` | 字段差异、保持区影响与模板或免模板适配检查 |
| 免模板换型¹ | `save_plc_migration` | 核对计划、专属字段和目标机型，另存 FP-XH、FP0H 或 FP0R 副本 |
| FP0R 控制字 | `decode_motion_control`、`encode_motion_control` | 解读和生成支持的 F171、F172 控制字，核对通道端子与方向 |
| FP0R 轴分析 | `inspect_axis_configuration`、`analyze_axis_logic`、`simulate_axis_motion` | 查脉冲通道配置、调用与参数，离线估算单轴理想曲线 |
| 定位读取 | `get_pmx_configuration`、`get_pmx_table`、`get_pmx_runtime_writes` | 通道、轴参数、定位表与 F385 写入位置 |
| PMX 通道 | `inspect_pmx_channels`、`save_pmx_channels`¹ | 同步启用位及脉冲输出分配，保留轴和表参数 |
| PLC 以太网 | `get_plc_ethernet`、`set_plc_ethernet`¹ | 按组读取和暂存地址、端口、DNS 和时间同步设置 |
| 定位编辑¹ | `set_pmx_axis`、`set_pmx_table` | 暂存已启用单轴的部分参数，列出可能被程序覆盖的字段 |
| 配置编辑¹ | `set_plc_serial_port`、`set_communication_parameters`、`set_system_registers`、`set_task_order`、`stage_plc_migration` | PLC 串口、电脑连接、系统字段、任务顺序、按目标模板迁移程序 |
| 混合网络¹ | `set_st_network`、`insert_st_network` | 修改或插入 7.7.5 的内嵌 ST 正文 |
| 降版预检 | `inspect_pro7_downgrade` | 预览网络转换、阻断原因与正文差异 |
| 兼容副本¹ | `save_pro7_downgrade` | 核对计划摘要后另存 7.7.4.0 工程与配套库 |
| 编辑¹ | `set_pou_code`、`set_ladder_network`、`replace_pou_text`、`set_variable_address` | 暂存正文、网络、唯一文字替换或固定地址变更 |
| 副本¹ | `discard_changes`、`save_project`、`create_review_copy` | 放弃草稿、另存修改或创建原样复核副本 |

¹ 只在副本模式下注册。对象名重名时，可用 `list_objects` 返回的 `id` 组成 `#123` 指定对象。行号和网络编号从 1 开始，列表和差异的 `offset` 从 0 开始。列表每页最多 500 条，代码每页最多 5000 行，差异每页最多 50000 字符。

</details>

### 独立的 MEWTOCOL 工具

单独启动 `fpwin_mcp.mewtocol` 才会注册以下接口，不计入上面的 82 / 131 个工程工具。先用[模拟器配置](docs/mewtocol.md#用模拟器试用)试用，不需 PLC 或网络。

<details>
<summary><strong>独立通讯服务　·　端口、采样和受限 DT 写入</strong></summary>

| 模式 | 工具 | 验证范围 |
| --- | --- | --- |
| 离线帧判别 | `identify_panasonic_protocol` | 区分 C-NET 标签与 MEWTOCOL-COM 读应答，离线核对单帧和按字读取的多帧记录，不访问端口 |
| 本机端口与单站检查 | `list_mewtocol_ports`、`probe_mewtocol_target` | 枚举本机串口。仅对启动时指定的目标进行一次授权读取 |
| 查询 | `get_mewtocol_status`、`read_mewtocol_dt`、`monitor_mewtocol_dt` | DT 读数、限次采样和变化记录 |
| 变量核对 | `monitor_mewtocol_variables` | 用 `--watch` 读取 DT/SD 字内位和 WX、WY、WR、WL 触点字。可传 `expected` 逐次比对，触点字需授权全部 16 点 |
| 分帧与趋势 | `read_mewtocol_range`、`monitor_mewtocol_points` | 一次读至多 1,024 字，多点轮询可按条件或变化停止，支持触发后采样与 CSV。跨帧采样可能漏掉短脉冲 |
| 按启动参数开放 | `read_mewtocol_cpu`、`monitor_mewtocol_contacts`、`monitor_mewtocol_sd` | 只读监视 CPU 状态、指定 R/X/Y 和特殊 DT。普通串口和 UDP 仅开放读取 |
| USB 隔离台架 | `preview_usb_dt_test`、`apply_usb_dt_test` | 启动时单独授权一个已确认空闲的非保持 DT 字。固定测试 0 → 1 → 0，回读确认。默认关闭 |
| DT 备份 | `backup_mewtocol_dt`、`compare_mewtocol_dt_backup`、`rehearse_mewtocol_restore` | 明确授权目录和范围。两次读取一致才保存，可在内存逐字复核恢复结果 |
| 快照核对 | `inspect_mewtocol_recovery` | [离线核对](docs/dt-recovery.md)两份同址同长快照，按连续变化和当前写区边界分组。不会访问 PLC 或生成写入计划 |
| 恢复预览 | `preview_mewtocol_restore` | 仅允许已授权原地址的 1～8 字，需用一次性计划另行执行。USB 写入默认关闭 |
| 轴状态 | `monitor_axis_status` | FP0R 按通道读经过值，FP-XH 需给出工程中已确认的位置镜像地址 |
| 仅内存仿真 | `preview_simulated_relays`、`apply_simulated_relays` | 预览并更新模拟器内指定的 R 触点，不能强制实机 I/O |
| 显式授权的 DT 写入 | `preview_mewtocol_write`、`apply_mewtocol_write` | 在模拟器、TCP 或指定的 FP-XH USB 台架上按计划核对、单次写入和回读。USB 需单独授权普通 DT 写区及备份目录 |

</details>

## 验证与限制

[v0.26.0 验收说明](docs/v026.md)记录了 **1014 项自动化测试**。5 组 GR7 与 Pro7 转换样本共 12 个串口、96 个字段全部匹配。两份修复副本经 Pro7 7.7.5 全编译，各 0 错误、3 警告。变量 CSV 样本重导出 3 项一致，另存副本仍需全编译。参见[早期 GR7 指令验证](docs/v024.md)。

免安装包可直接运行 `.\runtime\python.exe -I -B -X utf8 .\examples\verify_v022.py`，演练备份、模拟下载、扫描和恢复。示例只用合成文件，不连接设备。

[独立通讯服务](docs/mewtocol.md)在 FP-XH 隔离台架上核对了 USB 读取、单个空闲 DT 字的写入、回读与恢复。整段恢复只做过内存演练。快照不含程序或系统配置。另用隔离台架验证了短时 RUN、R0 采样与回 PROG。实机整项目传输由原厂 GR7 完成。MCP 不提供实机程序上下载、在线断点调试或专用 C-NET 编程会话。

<details>
<summary><strong>以往版本、用户库和其他回归验证</strong></summary>

[以往离线验收](docs/offline-validation.md)记录了 25 份 Pro7 7.7.4 和 7.7.5 全编译结果，以及 GR7 2.21 对两份合成工程的打开与重存验证。

[0.18.0 验收记录](docs/status.md#0180-验收)覆盖 365 项自动测试。运行 [verify_v018.py](examples/verify_v018.py) 可从空目录生成并回读两份 FP0R 测试工程。

[0.17.0 验收记录](docs/status.md#0170-验收)覆盖从零创建、配置移植、多记录正文和 SFC。运行 [new_project.py](examples/new_project.py) 可在空目录生成 6 份测试工程。在 Python 3.12 环境，计数程序、配置移植副本、分支 SFC 及其 7.7.4 格式副本与 IDE 测试输入逐字节相同。在 Pro7 7.7.5.0 上的结果分别为 73、73、192、192 步，均为 0 错误、0 警告。免安装包用 Python 3.14 重建时，压缩结果和部分 GUID 有差异，六份程序与配置一致。7.7.4 IDE 尚未复编这些新样本。

[0.16.0 验收记录](docs/status.md#0160-验收)包括 90 个新程序的索引扩容、任务补建和移动、四类对象改名、删除及两种方向换型。随包[示例](examples/native_copy.py)通过 stdio 生成 `Refactored.pro` 和 `Trimmed.pro`，输入文件与 Pro7 7.7.5 离线编译使用的副本逐字节一致。

[当前源码示例](examples/native_copy.py)中的 LD、FB、FUN 和 DUT 创建样本通过 Pro7 全编译，**101 步、0 错误、0 警告**。跨工程复制样本经过 Pro7 7.7.5.0 全编译、保存和重新打开，再次全编译得到 **87 步、0 错误、0 警告**。7.7.5 SFC 副本完成过全编译与保存回读，保留原样本 1 条 COM1 缓冲区警告。各项文件验证、IDE 实测和未验证边界见[验证记录](docs/native-edits.md#验证记录)。

v0.14.0 在 Windows x64、Python 3.12 环境中通过 **215 项本地测试**。Pro7 7.7.5.0 的一份综合测试副本包含 35 个全局变量、任务绑定、内嵌 ST、串口、IPv4、保持区及 PMX 修改，编译为 133 步、0 错误、0 警告。[查看验证范围](docs/native-projects.md#已验证范围)。独立混合网络样本通过 Pro7 7.7.5.0 的离线全编译。本次另用 7.7.4 IDE 全编译 `Legacy.pro` 副本，35 步、0 错误、3 条直接地址警告。

此前的用户库验收中，8 份不同的用户库重新编码后与原件逐字节一致。禁用松下组件调用和子进程后，格式 99 和 101 均完成新建、修改、保存与回读。另用 Pro7 7.7.4.0 将两份库装入同一临时工程，调用两个库函数并编译全部，结果为 **0 错误、0 警告**。详见[用户库验收记录](docs/sul.md#用-pro7-复核)。

</details>

- **格式**　支持 `7.7.4.0`、`7.7.4.1` 和 `7.7.5.0` 的已识别记录布局和 ASC 子集。7.7.4.1 仅经合成文件回归。ASC 支持 UTF-8、带 BOM 的 UTF-16LE/BE。ZIP 支持未加密的 Store 或 Deflate，最多 256 个成员，单个成员不超过 16 MiB，解压合计不超过 64 MiB。单个输入文件上限为 128 MiB。服务不会将输入 ZIP 解压到工程目录。
- **静态检查**　`invalid_address`、`address_overlap`、`odd_double_word`、`unknown_word_span` 分别提示地址未识别、占用重叠、双字起始地址为奇数和字长无法判定。还检查外部变量、FB 实例、可识别的 LD 引脚和调用目标。未知类型、对齐、别名、设备地址范围及运行时行为仍需人工复核。
- **调用图**　从全部 PRG 出发，解析识别到的 ST 直接调用和 LD 块。`unreachable_fb` 仅表示未从这些入口识别到可达路径。ASC 缺少原生任务信息，库引用和动态行为也可能导致漏报。
- **保护原件**　仅开放指定根目录和输出目录。`.pro` 只接受本地相对引用 `lib/*.sul`。配套库缺失时仍可查阅缓存，但会拒绝保存。把工程内的注释和文本视为待审数据。客户端可接收代码与路径，接入前应确认使用范围。
- **正文容量**　`.pro` 的 ST 和 LD 修改先用 zlib 压缩。若放不下且未压缩记录不超过 64 KiB，再尝试 Zopfli。已识别索引可分片保存长正文，必要时以 32 KiB 为单位增大副本。未知记录链或索引不能扩展时拒绝写入。独立 `.sul` 的正文上限为 16 MiB，不支持系统库、受保护库或非 Unicode 格式。
- **验收**　合成测试覆盖协议、只读隔离、GR 梯形图、失效摘要、编译记录和清单复核。真实 IDE 另行验证。`compiled_by_mcp` 表示已执行编译，成功与否看 `state` 和 `passed`。

### 常见问题

| 现象 | 处理方法 |
| --- | --- |
| 找不到 `fpwin_mcp` 或客户端启动后退出 | 核对 `command` 是否指向本包的 `runtime` 或 `.venv` 内的解释器，重新生成配置并运行 `--doctor` |
| 仅有 82 个工具 | 当前为只读会话。需另存时使用 `--output` 重新生成配置并重启该 MCP 进程 |
| 无法打开或版本不符 | 检查是否为受支持的工程、导出文件或导入包。`list_projects` 会显示扩展名匹配的候选 ZIP |
| 索引或分片无法扩展 | 保留预览差异，改用 ASC 导入或在 Pro7 内编辑。不要手动扩展二进制记录 |
| 工程、库或差异摘要已变化 | 先保留差异，再重新打开最新文件，按最新内容重新应用并预览 |
| 复核清单与副本不对应 | 使用 `save_project` 返回的原始副本路径，确保同目录有对应的 `review.json` |

## 开发和发布

<details>
<summary><strong>项目目录与模块职责</strong></summary>

```text
fpwin_mcp/
├── __main__.py       # 命令行、配置输出、握手自检
├── demo.py           # 无设备的本地 stdio 对比演示
├── server.py         # MCP 工具与会话锁
├── project.py        # 原生记录、对象解析及长正文分片回读
├── catalog.py        # 记录索引、容量扩展和分片写入
├── new_project.py    # 从结构化参数新建 FP-XH、FP0H 或 FP0R 原生工程
├── hardware.py       # 跨工程移植硬件配置组
├── sfc_create.py     # 新建顺序、选择及并行 SFC
├── asc.py            # ASC 语法、ZIP 成员和文本区间修改
├── configuration.py  # 系统寄存器、连接记录、保持区与配置差异
├── pmx.py            # 轴设定、定位表、字段范围和二进制回读
├── pmx_usage.py      # F385 调用与结构体成员分析
├── slots.py          # 串口记录的预分配空间与索引复核
├── compile_report.py # 外部编译记录及其与工程的关联检查
├── gr7.py            # GR7 文件头与分区对比
├── fpx.py            # 原生 PB、程序步、网格与三套 I/O 注释
├── fpx_project.py    # 无模板建档、程序块和局部记录重建
├── fpx_network_edit.py # 分支修改、跨块移动和注释重定位
├── fpx_instructions.py # 指令、条件关系、程序字重组和操作数修改
├── fpx_parallel.py   # 嵌套并联、输出分支与网格复核
├── fpx_profile.py    # 私有工程档案和本机参数接口
├── fpx_codec.py      # 可选的本机松下文件组件桥接器
├── gr7_ladder.py     # 转换后的 LD_GR 梯形图、元件与注释
├── downgrade.py      # 7.7.5 内嵌 ST 转换及 7.7.4 兼容副本预检
├── pro7.py           # 本机导入、编译、诊断与输出复核
├── sul.py            # Pro7 用户库目录、对象定义和 GUID
├── sul_install.py    # 用户库安装前检查与本地构建脚本入口
├── sul_codec.py      # 独立编解码格式 99、101，压缩与回读校验
├── native_bridge.py  # GR7 可选文件组件的校验与隔离调用
├── manual_index.py   # 本机 Pro7 HTML 和 GR7 PDF 建库
├── manual.py         # 全文检索、型号与适用条件
├── compatibility.py  # ST 与 LD 引用和机型核对
├── analysis.py       # 声明摘要、地址检查、调用关系
└── workspace.py      # 目录限制、草稿、差异、保存和复核
tests/                # 合成数据与 stdio 集成测试
examples/new_project.py # 在空目录中通过 stdio 生成和回读原生工程
examples/verify.py    # 使用自有离线工程的端到端验证
install.py            # 项目本地安装
portable.py           # 构建并校验 Windows x64 免安装包
release.py            # 从干净 Git 提交创建分发件
```

</details>

开发依赖需另行安装。在项目根目录执行以下命令。

```powershell
py -3.12 -m venv .venv
$python = ".\.venv\Scripts\python.exe"
& $python -m pip install -e ".[dev]"
& $python -m unittest discover -s tests -t . -v
& $python -m ruff check .
& $python -m ruff format --check .
```

下面的示例用测试 ASC 和兼容副本验证编辑、重读和原件保护。每次执行时使用新的副本名。

```powershell
& $python .\examples\verify.py ".\demo\Line_B.asc" ".\work" "CheckASC" --st "FB_Count" --ld "Main"
& $python .\examples\verify.py ".\demo\Legacy.pro" ".\work" "CheckST" --st "Program_1"
```

发布前提交源码与测试，保持 Git 工作区干净。`release.py` 从当前提交构建源码 ZIP、Demo ZIP、wheel 和 `dist/SHA256SUMS`。`--offline` 额外收集当前解释器和平台适用的依赖。Windows 免安装包使用 [portable.py 单独构建](docs/portable.md)。公开发布时请将所有分发包一起列入校验清单。已有本地依赖目录时可追加 `--wheels .\dist\wheels`。离线安装包中的第三方依赖保留各自的许可文件。

```powershell
& $python -m pip install "setuptools>=68" wheel
& $python .\release.py --offline
Get-FileHash .\dist\*.zip -Algorithm SHA256
```

`demo/` 只允许九份已核验的离线样本和说明文件。打包时检查文件名与 SHA-256，拒绝未登记或被替换的样本。请勿提交现场工程、配套库、厂商手册、生成的索引、用户配置、运行目录或分发包。

FPWIN-MCP 由社区独立维护，与松下无隶属关系。产品名称用于标识兼容的软件和文件格式。

[项目主页](https://amxzzzz.github.io/FPWIN-MCP/) · [下载与版本记录](https://github.com/AMXZzzz/FPWIN-MCP/releases) · [反馈与贡献](CONTRIBUTING.md)
