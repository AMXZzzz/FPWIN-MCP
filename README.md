<p align="center">
  <img src="docs/assets/readme-mark.svg" width="64" height="64" alt="">
</p>

<h1 align="center">FPWIN-MCP · 让 AI 助手读写松下 PLC 工程</h1>

<p align="center">面向 Codex 等 AI 客户端的本地 MCP 服务，支持 FPWIN Pro 7 与 GR7 工程、用户库和离线编译。</p>

<p align="center">
  <img src="docs/assets/readme-checks.svg" alt="v0.14.0 本地测试通过 215 项">
  <img src="docs/assets/readme-runtime.svg" alt="Python 3.11+ · MCP stdio">
</p>

<p align="center">
  <a href="https://amxzzzz.github.io/FPWIN-MCP/">项目官网</a> ·
  <a href="https://github.com/AMXZzzz/FPWIN-MCP/releases/download/v0.12.1/FPWIN-MCP-0.12.1-win-amd64-cpython312-offline.zip"><strong>下载 v0.12.1 离线包</strong></a> ·
  <a href="https://github.com/AMXZzzz/FPWIN-MCP/releases/download/v0.12.1/FPWIN-MCP-0.12.1-demo.zip">只下载 Demo</a> ·
  <a href="#快速安装">安装指南</a> ·
  <a href="#连接客户端">接入 AI</a> ·
  <a href="#对话示例">对话示例</a> ·
  <a href="docs/status.md">功能支持表</a> ·
  <a href="#工具索引">工具索引</a> ·
  <a href="README.en.md">English</a>
</p>

**main 源码 v0.14.0**　AI 可以查询工程树、嵌套 DUT 和 SFC，给原生 `.pro` 新增 ST 程序、变量和任务绑定。[示例脚本](examples/native_program.py)生成的副本已在 Pro7 7.7.5 离线全编译通过，0 错误、0 警告。[查看参数与 Pro7 编译记录](docs/native-projects.md) · [从源码安装](#快速安装)

**下载版** [**v0.12.1**](https://github.com/AMXZzzz/FPWIN-MCP/releases/tag/v0.12.1)　不含上述新增工具。随包提供 [6 份测试 Demo](demo/README.md)，不用准备自己的工程。源码包和 Windows 离线包已含全部样本。已有 MCP 的用户可[单独下载 Demo](https://github.com/AMXZzzz/FPWIN-MCP/releases/download/v0.12.1/FPWIN-MCP-0.12.1-demo.zip)。

## 对话示例

在含 `install.py` 的目录中运行下面的命令，按[接入指南](#连接客户端)加载配置后，就可以把示例直接发给 AI。第一次对比无需安装松下软件、建立手册索引或连接 PLC。

```powershell
py -3.12 .\install.py --root ".\demo" --read-only --skip-index
```

> 请用 fpwin 比较 Line_B.asc 和 Reference.asc 中的 FB_Count，列出改动的 ST 语句，再找出调用它的程序、梯形图网络号和实例名。全程只读。

**预期结果**　计数增量由 1 变为 2。调用点在 `Main` 第 1 网，实例名为 `counter`。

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

需要保存修改时，按[副本模式](#快速安装)重新接入。以下任务都使用相同的 Demo 文件。

| 副本任务 | 可以直接发给 AI 的指令 |
| --- | --- |
| 新增原生程序 | 在 `Mixed.pro` 预检新增 `INT` 全局变量 `G_Demo` 和 `DemoStep` 程序，正文用 `G_Demo := 7;`，将变量加入 `externals`，程序追加至 `Programs`。确认后另存为 `DemoAdded`，回读绑定顺序，不启动 IDE。 |
| 编辑函数 | 把 `Demo.sul` 中 `F_Add` 的 `iValue + 1` 改成 `iValue + 2`。先展示差异，确认后另存并回读。 |
| 写回内嵌 ST | 把 `Mixed.pro` 的 `Program_1` 第 2 网中 DT100 的赋值改为 2345，保留其他语句和相邻网络。先展示差异，确认后另存副本。 |
| 离线编译 | 检查本机 Pro7 版本。若已安装 7.7.5，编译 `Mixed.pro` 的临时副本，列出错误和警告，并标明网络号及网内行号。 |

**main 源码的只读模式**提供 54 个工具，适合评审和查询。**副本模式**提供 82 个工具，可暂存修改、另存新文件和发起离线编译。常规工程服务不连接 PLC。[独立 MEWTOCOL 服务](docs/mewtocol.md)可在纯内存模式下试用 DT 监视和读写，默认不注册写工具。AI 客户端会收到工具返回的代码和路径，使用云端模型前请核对工程资料的共享要求。

## 能力范围

**工程结构**　从对象树追到声明、任务和程序正文。DUT 支持递归展开字段和数组边界。SFC 可查步、转移、动作和分支，未解析的条件单独标记。旧版 6.00.00 通过 `inspect_project_structure(path=...)` 直接只读查询。

**原生新增**　按[新增计划](docs/native-projects.md#预检新增计划)创建 ST 程序、追加全局变量和外部引用、绑定已有任务。支持导出变量 CSV、批量导入 `VAR_GLOBAL`。预检给出未绑定程序和计划摘要，保存时复核目录、索引、引用和配置。

**Pro7 混合网络**　AI 可按网络号和网内行号追踪调用、定位编译错误。普通保存保留输入版本。另存旧版副本时先检查网络、指令、字符串和配套库，遇到无法确认的混合逻辑会停止。生成的副本仍需在 Pro7 7.7.4 中编译全部。

**Pro7 用户库独立编解码**　AI 可以直接读取、创建和修改未保护的 Unicode `.sul`（格式 99、101），也可以与多台整机的 `.pro` 缓存对比。文件操作无需安装 Pro7、`sc_base.dll` 或 .NET 编译器。将库安装到工程、编译调用方仍需 Pro7。见[用户库读写](#新建和编辑-pro7-用户库)和[验收记录](docs/sul.md#用-pro7-复核)。

**本机知识库与机型核对**　从电脑上已安装的 Pro7 帮助和 GR7 操作指南建立索引。可检索参数、代码示例和 GR7 手册页，按子型号核对指令、系统变量与地址变动。见[本机建库与检索](docs/offline-manual.md)和[功能支持表](docs/status.md)。

**PLC 配置工具**　可在两组 FP-XH 的四种记录布局中直接按端口、站号、波特率和协议名编辑 PLC 串口。支持分别查看电脑连接、系统配置、保持区变化和任务顺序，自动查找匹配的机型模板，再迁移同一应用。详见 [PLC 配置操作指南](docs/plc-configuration.md)。

**FP-XH 定位**　读取 PMX 的 6 个通道和每通道 20 张定位表，修改已启用单轴的部分速度、时间与坐标。保存前可查 F385 调用、数据源和可能覆盖的字段。独立 CH0 副本已通过 Pro7 7.7.5 离线全编译。其他工程仍需复核初值并编译全部。见 [PMX 操作与复核](docs/pmx.md)。

**GR7 原生读写**　读取 `.fpx` 的 PB、指令、条件关系和三套 I/O 注释。可重建嵌套并联和多线圈网络，替换已核验的操作数，另存原生副本。匹配的私有档案支持在没有松下 DLL 的工作站上处理已收录记录。新工程通常需先在参考机准备。见[原生读写](docs/gr7-native.md)和[无 DLL 工作站示例](docs/gr7-portable.md)。

**Pro7 离线编译**　副本模式下可调用 Windows 上的 Control FPWIN Pro 7.7.4 或 7.7.5。每个导入或编译任务均需人工核对并确认 Pro7 的批处理提示。支持读取错误、警告、行号和网络号，完整重建且回读通过才输出编译副本。见[导入和编译实操](docs/pro7-automation.md)。

| 输入 | 可读取与比较 | 可写入新副本 |
| --- | --- | --- |
| `.pro` 原生工程 | PLC 型号、系统配置、电脑连接参数、任务、对象、声明、库引用、ST、LD 和 FBD | 追加 ST 程序、全局变量和任务绑定，修改 ST 本体和单个图形网络，编辑或插入内嵌 ST，预检并另存 7.7.4 兼容副本。四种已识别的 FP-XH 记录布局额外支持部分通讯、系统和 PMX 定位字段、任务内重排、模板迁移 |
| `.asc` 导出文件 | 支持的 PRG、FB、FUN、DUT、GVL 及其声明和代码 | ST 本体、LD/FBD 网络、内嵌 ST、已有 GVL 变量的固定地址 |
| `.zip` 导入包 | 逐个读取包内 ASC，保留其余成员 | 与 ASC 相同，按原成员路径重新封装 |
| GR7 `.fpx` | 文件头和摘要。外层编解码可用时，查程序步、指令、网格、地址引用与注释 | 限定的串并联编辑、网络复制和操作数修改后另存 `.fpx`。也可原样复制或单独导入 Pro7。转换后的 `LD_GR` 只读 |
| 独立 `.sul` 用户库 | FB、FUN、结构体 DUT、GVL、字段、注释和本体 | 新建空库或带对象的库，增删替换对象，编辑 ST、LD 或 FBD。GVL 可替换 |
| `.pro` 引用的 `lib/*.sul` | 读取缓存中的库对象，核对配套文件摘要 | 通常原样复制库文件，降版时单独列出需转换的库。库缓存只读，单独编辑库需打开对应的 `.sul` |

**写入范围**　常规编辑先暂存。新增和降版先预检，再按计划摘要另存到新目录。只有显式调用导入和编译工具才启动本机 Pro7。`.pro` 副本沿用原有编译缓存，需单独执行“编译全部”。当前不支持删除原生程序、覆盖已有声明或写回 SFC。工程服务不包含设备连接工具。全项目均不提供 PLC 程序下装、强制 I/O 或运动控制。

## 快速安装

**只查工程结构**　取得源码后可直接用 Python 标准库检查工程。下面的命令不安装依赖，也不启动 MCP 服务。

```powershell
py -3.12 -X utf8 -S -m fpwin_mcp.structure demo/Mixed.pro --view tasks --limit 2
```

**接入 AI 客户端**　使用新增工具请先执行下面的 Git 命令。需要 v0.12.1 的 Windows x64 工作站可下载下表中的离线包，使用 [SHA256SUMS](https://github.com/AMXZzzz/FPWIN-MCP/releases/download/v0.12.1/SHA256SUMS) 核对后解压。

```powershell
git clone https://github.com/AMXZzzz/FPWIN-MCP.git
Set-Location FPWIN-MCP
```

推荐使用 Windows x64 和 CPython 3.12。使用 ZIP 时，将分发包解压到有写权限的目录，在含有 `install.py` 的目录打开 PowerShell。目录可以包含中文及空格。

| 分发件 | 适用场景 | 依赖来源 |
| --- | --- | --- |
| [`FPWIN-MCP-0.12.1-demo.zip`](https://github.com/AMXZzzz/FPWIN-MCP/releases/download/v0.12.1/FPWIN-MCP-0.12.1-demo.zip) | 已安装服务，只需样本 | 解压后将工程根目录指向 `demo`，内含 6 份离线样本与使用说明 |
| [`FPWIN-MCP-0.12.1-win-amd64-cpython312-offline.zip`](https://github.com/AMXZzzz/FPWIN-MCP/releases/download/v0.12.1/FPWIN-MCP-0.12.1-win-amd64-cpython312-offline.zip) | Windows x64、CPython 3.12 的离线工作站 | 附带 `wheelhouse/`，安装前核验各 wheel 的 SHA-256，安装时使用 `--no-index`。需自行安装 Python |
| [`FPWIN-MCP-0.12.1-source.zip`](https://github.com/AMXZzzz/FPWIN-MCP/releases/download/v0.12.1/FPWIN-MCP-0.12.1-source.zip) | 需要阅读、修改源码，或采用其他受支持的 Python 版本 | 安装时从已配置的 Python 包索引解析依赖 |
| [`fpwin_mcp-0.12.1-py3-none-any.whl`](https://github.com/AMXZzzz/FPWIN-MCP/releases/download/v0.12.1/fpwin_mcp-0.12.1-py3-none-any.whl) | 已有独立 Python 环境 | 使用 pip 安装，依赖需另行提供 |

先在只读模式下试用随包提供的 `demo` 文件夹。只使用测试样本时可以跳过本机手册索引。

```powershell
py -3.12 .\install.py --root ".\demo" --read-only --skip-index
```

需要另存副本时，指定一个单独的输出目录。`--root` 可重复传入。相对工程路径以第一个根目录为基准。

```powershell
py -3.12 .\install.py --root ".\demo" --output ".\work\demo-copies" --skip-index
```

如果电脑未安装 `py` 启动器，可以用 `& "D:\Python312\python.exe"` 替代 `py -3.12`。直接运行 `install.py` 时默认为副本模式，输出位置为项目内的 `work/`。

安装程序创建或复用项目内的 `.venv/`，执行依赖检查并通过真实 stdio 子进程完成握手。成功时打印版本、模式和工具数量。只读模式为 **54** 个，副本模式为 **82** 个。程序随后生成 `fpwin.local.toml` 和 `fpwin.local.json`，不会改动任何客户端的全局设置。

### 各自在本机建立索引

安装时自动发现 Pro7 与 GR7，使用本机现有手册。在非默认安装目录，可用下列命令指定来源。只填写已安装产品的参数。显式指定目录时，仅索引本次列出的来源。

```powershell
py -3.12 .\install.py --root ".\demo" --read-only --help-dir "D:\Panasonic\Control FPWIN Pro 7" --gr7-dir "D:\Panasonic\FPWIN GR7"
& .\.venv\Scripts\python.exe -I -X utf8 -m fpwin_mcp --index-status
```

若没有本机资料，工程工具仍然可用。`--skip-index` 跳过建库。索引、手册、个人配置和用户工程均不随分发包提供。

## 连接客户端

安装程序生成的配置指向本机的 Python 解释器和你指定的工程目录。选择客户端支持的格式，将 `fpwin` 条目合并到现有 MCP 配置，保留其他服务。换电脑或移动项目目录后，请在新位置重新生成配置。

| AI 客户端 | 要合并的配置 |
| --- | --- |
| Codex | `fpwin.local.toml` 中的 `[mcp_servers.fpwin]` 段，包含 `command` 和 `args` |
| 使用 `mcpServers` 的 JSON 客户端 | `fpwin.local.json` 中的 `mcpServers.fpwin` 条目 |

重新加载客户端的 MCP 服务后，发送[第一条对比指令](#对话示例)。AI 可通过 `get_project_status` 核对 `mode`、`roots`、`output`，用 `get_sul_status` 检查用户库编解码，再用 `list_projects` 查找文件。打开工程前请先在 IDE 中保存，优先使用关闭的离线副本。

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

升级前结束当前 MCP 会话并保留需要的副本。将新版本解压到独立目录，按原来的根目录及模式重新运行安装程序，更新客户端条目。若需回退，重新指向上一版虚拟环境。移除时先从客户端移除 `fpwin` 条目，确认 `projects/`、`work/` 和自定义输出目录中没有待保留的工程，再清理本地安装目录。

## 典型工作流

### 用随包 Demo 新增程序并复核

在装好 main 源码的目录中运行。示例通过真实 MCP 会话读取 `demo/Mixed.pro`，导入三个变量，给已有的 `Program_1` 追加外部声明，新增 `DemoStep` 并绑定到 `Programs`。接着将内嵌 ST 的两个直接地址替换成指向相同地址的变量。示例只生成副本。重复运行请换一个空输出目录。

```powershell
.\.venv\Scripts\python.exe -X utf8 examples/native_program.py --output .\work\Named
```

生成 `DemoAdded` 和 `DemoNamed` 两个目录。后者是最终副本。已安装 Pro7 时，可按[离线编译指南](docs/pro7-automation.md)单独编译最终副本。实测 7.7.5.0 为 42 步、0 错误、0 警告。另见 [CSV 和外部变量参数](docs/native-projects.md)。

### 修改内嵌 ST 与生成兼容副本

| 目标 | 让 AI 调用的工具 | 关键检查 |
| --- | --- | --- |
| 读取或修改一个 ST 网络 | `list_ladder_networks` → `get_ladder_network` → `set_st_network` | 选择 `network_type=ST`，提交完整的 `st_code` 和该网络的摘要 |
| 在现有网络后插入 ST | `get_pou_code` → `insert_st_network` | 使用最新的本体摘要。`after_network=0` 表示插入到首网前 |
| 保存同版本副本 | `preview_changes` → `save_project` → `verify_saved_project` | 复核相邻网络、任务和库引用 |
| 生成 7.7.4 副本 | `inspect_pro7_downgrade` → `save_pro7_downgrade` | 对已保存的 7.7.5.0 `.pro` 先读差异和阻断项。仅在 `can_save=true` 时使用 `plan_sha256` 另存 |

空图形网与 ST 可合并为独立 ST。包含实际梯形图逻辑时，目前只转换简单赋值。测试中一份混合程序从 47 步增加到 52 步，交付前请在目标版本复编并检查剩余容量。[完整示例与限制](docs/pro7-775.md)

### 新建和编辑 Pro7 用户库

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

### 查看官方依据并检查机型

| 工具 | 参数 | 用途 |
| --- | --- | --- |
| `get_manual_status` | `{}` | 核对已安装语言、版本和缺页 |
| `search_manual` | `{"query":".fpx","product":"gr7","language":"zh"}` | 找到 GR7 操作指南原页 |
| `search_manual` | `{"query":"GR7 导入","product":"pro7"}` | 查看 Pro7 导入路径与限制 |
| `get_instruction` | `{"name":"F385","plc":"FP-XH C60T"}` | 核对同一编号的多个候选名称 |
| `get_system_variable` | `{"name":"sys_bIsFirstScan","plc":"FP7 CPS31E"}` | 查询目标机型的地址 |
| `check_plc_compatibility` | `{"plc":"FP-XH C60ET","issues_only":true}` | 在 `open_project` 之后筛选需核对的引用 |

### 导入 GR7 或启动 Pro7 编译

1. 用 `get_pro7_status` 确认 `enabled=true`，再用 `open_project` 打开已保存的文件。
2. 将 `sha256` 作为 `expected_sha256`。对 `.fpx` 调用 `import_gr7_project`，对 `.pro` 调用 `compile_project`。核对 Pro7 弹窗中的路径与 `batch_path` 完全一致，再决定是否执行。
3. 在同一连接中用 `get_pro7_status` 轮询 `job_id`。转换成功后打开返回的 `path`，调用 `get_gr7_program`、`get_gr7_network` 和 `search_gr7_devices`。先阅读 `GR_1_README`，再单独编译转换稿。
4. 仅 `state=compiled` 且 `passed=true` 表示此次重建通过。检查警告和 `verify_saved_project` 结果。详见[工作流、诊断和独立示例](docs/pro7-automation.md)。

### 读取 Pro7 编译记录

打开已保存、无草稿的 `.pro`。在工程同目录保存一份 Pro7 编译输出，默认文件名为 `FPWIN_Pro7_编译记录.txt`。调用 `get_compile_report`，默认参数为 `{}`。也可指定 `{"filename":"compile.log"}`。文件需包含一次编译从项目标题到错误数、警告数的完整文本，最大 4 MiB。

工具返回 `errors`、`warnings`、`steps`，并统计日志中出现的程序本体名称与当前工程匹配的数量。日志较旧、出现陌生名称、缺少程序代码统计等情况会使 `has_review_flags` 为真。没有警告标记也不能证明当前副本已编译。文本未绑定工程哈希，`project_match_proven` 和 `compiled_by_mcp` 始终为 `false`。

### 复核 GR7 原生工程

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

### 对比测试库和两个计数程序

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

### 修改计数增量并另存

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

### 保存与复核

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

## 工具索引

调用成功时，服务同时返回 JSON 文本和 MCP 的 `structuredContent` 对象。自动化客户端可直接读取结构化字段，失败时应先检查 `isError`，再读取错误说明。

| 分类 | 工具 | 用途 |
| --- | --- | --- |
| 机型模板 | `find_plc_templates` | 在授权目录按目标机型分页试算模板兼容性。命中后仍需检查配置差异 |
| 工程结构 | `inspect_project_structure`、`get_dut_structure`、`get_sfc_chart` | 查询工程树、声明、任务、DUT 及 SFC 拓扑 |
| 变量 CSV | `export_variable_csv` | 分页导出变量文本，导入使用新增计划的 `variables_csv` 参数 |
| 原生新增 | `inspect_pro7_additions`、`save_pro7_additions`¹ | [预检并另存 ST 程序、GVL 变量和任务绑定](docs/native-projects.md) |
| 会话 | `list_projects`、`open_project`、`get_project_status`、`close_project` | 列出候选文件、打开快照、查看状态、关闭 |
| 用户库读取 | `get_sul_status`、`get_sul_object` | 自检两种格式的独立编解码，分页读取单个库对象的可编辑定义 |
| 用户库安装前检查 | `check_sul_install` | 按工程内登记的库名和路径判断是否跳过安装，返回冲突原因和已有引用 |
| 用户库写入¹ | `create_sul_library`、`edit_sul_object` | 新建用户库，暂存单对象的新增、替换或移除 |
| GR7 | `inspect_gr7_project`、`get_gr7_native_status` | 不切换工程即可查看文件头，检查本机文件组件 |
| GR 梯形图 | `get_gr7_program`、`get_gr7_network`、`search_gr7_devices`、`get_gr7_steps`、`get_gr7_instructions` | 查网络、图元、地址引用、程序字及指令条件关系。前三个也可查 Pro7 转换稿 |
| GR7 编辑¹ | `set_gr7_rung`、`set_gr7_parallel`、`copy_gr7_network`、`set_gr7_operand`、`set_gr7_device`、`set_gr7_io_comment` | 暂存串并联、同 PB 网络复制、同类操作数或地址替换、第一套 I/O 注释 |
| Pro7 状态 | `get_pro7_status` | 检测本机安装、等待任务，按页读取诊断 |
| 本机 Pro7¹ | `import_gr7_project`、`compile_project` | 用临时副本执行 GR7 导入或 Pro7 编译全部 |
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
| 配置对比 | `compare_plc_configuration`、`inspect_plc_migration` | 字段差异、保持区影响与模板适配检查 |
| 定位读取 | `get_pmx_configuration`、`get_pmx_table`、`get_pmx_runtime_writes` | 通道、轴参数、定位表与 F385 写入位置 |
| 定位编辑¹ | `set_pmx_axis`、`set_pmx_table` | 暂存已启用单轴的部分参数，列出可能被程序覆盖的字段 |
| 配置编辑¹ | `set_plc_serial_port`、`set_communication_parameters`、`set_system_registers`、`set_task_order`、`stage_plc_migration` | PLC 串口、电脑连接、系统字段、任务顺序、按目标模板迁移程序 |
| 混合网络¹ | `set_st_network`、`insert_st_network` | 修改或插入 7.7.5 的内嵌 ST 正文 |
| 降版预检 | `inspect_pro7_downgrade` | 预览网络转换、阻断原因与正文差异 |
| 兼容副本¹ | `save_pro7_downgrade` | 核对计划摘要后另存 7.7.4.0 工程与配套库 |
| 编辑¹ | `set_pou_code`、`set_ladder_network`、`replace_pou_text`、`set_variable_address` | 暂存正文、网络、唯一文字替换或固定地址变更 |
| 副本¹ | `discard_changes`、`save_project`、`create_review_copy` | 放弃草稿、另存修改或创建原样复核副本 |

¹ 只在副本模式下注册。对象名重名时，可用 `list_objects` 返回的 `id` 组成 `#123` 指定对象。行号和网络编号从 1 开始，列表和差异的 `offset` 从 0 开始。列表每页最多 500 条，代码每页最多 5000 行，差异每页最多 50000 字符。

### 独立的 MEWTOCOL 工具

单独启动 `fpwin_mcp.mewtocol` 才会注册以下接口，不计入上面的 54 / 82 个工程工具。先用[模拟器配置](docs/mewtocol.md#用模拟器试用)试用，不需 PLC 或网络。

| 模式 | 工具 | 验证范围 |
| --- | --- | --- |
| 查询 | `get_mewtocol_status`、`read_mewtocol_dt`、`monitor_mewtocol_dt` | DT 读数、限次采样和变化记录 |
| 明确指定可写区间 | `preview_mewtocol_write`、`apply_mewtocol_write` | 计划校验、写前复读、单次写入及回读。已通过模拟器和本机 TCP 回环，未联机验证 |

## 验证与限制

v0.14.0 源码在 Windows x64、Python 3.12 环境中通过 **215 项本地测试**。Pro7 7.7.5.0 的一份综合测试副本包含 35 个全局变量、任务绑定、内嵌 ST、串口、IPv4、保持区及 PMX 修改，编译为 133 步、0 错误、0 警告。[查看验证范围](docs/native-projects.md#已验证范围)。独立混合网络样本通过 Pro7 7.7.5.0 的离线全编译。兼容副本已通过旧解析器复读，仍需在 7.7.4 IDE 上编译全部。

此前的用户库验收中，8 份不同的用户库重新编码后与原件逐字节一致。禁用松下组件调用和子进程后，格式 99 和 101 均完成新建、修改、保存与回读。另用 Pro7 7.7.4.0 将两份库装入同一临时工程，调用两个库函数并编译全部，结果为 **0 错误、0 警告**。详见[用户库验收记录](docs/sul.md#用-pro7-复核)。

- **格式**　支持 `7.7.4.0`、`7.7.4.1` 和 `7.7.5.0` 的已识别记录布局和 ASC 子集。7.7.4.1 仅经合成文件回归。ASC 支持 UTF-8、带 BOM 的 UTF-16LE/BE。ZIP 支持未加密的 Store 或 Deflate，最多 256 个成员，单个成员不超过 16 MiB，解压合计不超过 64 MiB。单个输入文件上限为 128 MiB。服务不会将输入 ZIP 解压到工程目录。
- **静态检查**　`invalid_address`、`address_overlap`、`odd_double_word`、`unknown_word_span` 分别提示地址未识别、占用重叠、双字起始地址为奇数和字长无法判定。还检查外部变量、FB 实例、可识别的 LD 引脚和调用目标。未知类型、对齐、别名、设备地址范围及运行时行为仍需人工复核。
- **调用图**　从全部 PRG 出发，解析识别到的 ST 直接调用和 LD 块。`unreachable_fb` 仅表示未从这些入口识别到可达路径。ASC 缺少原生任务信息，库引用和动态行为也可能导致漏报。
- **保护原件**　仅开放指定根目录和输出目录。`.pro` 只接受本地相对引用 `lib/*.sul`。配套库缺失时仍可查阅缓存，但会拒绝保存。把工程内的注释和文本视为待审数据。客户端可接收代码与路径，接入前应确认使用范围。
- **正文容量**　`.pro` 的 ST 和 LD 修改先用 zlib 压缩。若放不下且未压缩记录不超过 64 KiB，再尝试 Zopfli。若仍超限，7.7.5 可在正文索引、物理链和预留容量均通过检查时复用文件内的预留区，其他情况拒绝修改。独立 `.sul` 的正文上限为 16 MiB，不支持系统库、受保护库或非 Unicode 格式。
- **验收**　合成测试覆盖协议、只读隔离、GR 梯形图、失效摘要、编译记录和清单复核。真实 IDE 另行验证。`compiled_by_mcp` 表示已执行编译，成功与否看 `state` 和 `passed`。

### 常见问题

| 现象 | 处理方法 |
| --- | --- |
| 找不到 `fpwin_mcp` 或客户端启动后退出 | 重新运行安装程序，检查配置中是否指向项目自己的 `.venv`，再运行 `--doctor` |
| 工具只有 54 个 | 当前为只读会话。需另存时使用 `--output` 重新生成配置并重启该 MCP 进程 |
| 无法打开或版本不符 | 检查是否为受支持的工程、导出文件或导入包。`list_projects` 会显示扩展名匹配的候选 ZIP |
| 压缩后超出原记录 | 保留预览差异，改用 ASC 导入或在 Pro7 内编辑。不要手动扩展二进制记录 |
| 工程、库或差异摘要已变化 | 先保留差异，再重新打开最新文件，按最新内容重新应用并预览 |
| 复核清单与副本不对应 | 使用 `save_project` 返回的原始副本路径，确保同目录有对应的 `review.json` |

## 开发和发布

```text
fpwin_mcp/
├── __main__.py       # 命令行、配置输出、握手自检
├── demo.py           # 无设备的本地 stdio 对比演示
├── server.py         # MCP 工具与会话锁
├── project.py        # 原生记录、对象解析、定长回写
├── asc.py            # ASC 语法、ZIP 成员和文本区间修改
├── configuration.py  # 系统寄存器、连接记录、保持区与配置差异
├── pmx.py            # 轴设定、定位表、字段范围和二进制回读
├── pmx_usage.py      # F385 调用与结构体成员分析
├── slots.py          # 串口记录的预分配空间与索引复核
├── compile_report.py # 外部编译记录及其与工程的关联检查
├── gr7.py            # GR7 文件头与分区对比
├── fpx.py            # 原生 PB、程序步、网格与三套 I/O 注释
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
examples/verify.py    # 使用自有离线工程的端到端验证
install.py            # 项目本地安装
release.py            # 从干净 Git 提交创建分发件
```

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

发布前提交源码与测试，保持 Git 工作区干净。`release.py` 从当前提交构建源码 ZIP、Demo ZIP、wheel 和 `dist/SHA256SUMS`。`--offline` 额外收集当前解释器和平台适用的依赖。已有本地依赖目录时可追加 `--wheels .\dist\wheels`。离线安装包中的第三方依赖保留各自的许可文件。

```powershell
& $python -m pip install "setuptools>=68" wheel
& $python .\release.py --offline
Get-FileHash .\dist\*.zip -Algorithm SHA256
```

`demo/` 只允许六份已核验的离线样本和说明文件。打包时检查文件名与 SHA-256，拒绝未登记或被替换的样本。请勿提交现场工程、配套库、厂商手册、生成的索引、用户配置、运行目录或分发包。

FPWIN-MCP 由社区独立维护，与松下无隶属关系。产品名称用于标识兼容的软件和文件格式。

[项目主页](https://amxzzzz.github.io/FPWIN-MCP/) · [下载与版本记录](https://github.com/AMXZzzz/FPWIN-MCP/releases) · [反馈与贡献](CONTRIBUTING.md)
