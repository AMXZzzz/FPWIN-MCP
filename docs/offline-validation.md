# FPWIN-MCP 离线验收

当前版本见 [v0.21.0 验收范围和复核方法](v021.md)。下文保留 v0.20.0 的原厂 IDE 记录。

[v0.20.0](https://github.com/AMXZzzz/FPWIN-MCP/releases/tag/v0.20.0) 已通过 441 项自动测试。工程服务提供 65 个只读工具和 108 个副本模式工具。通讯服务独立启动。原版 IDE 验证只使用合成程序和临时副本。

## v0.20.0 新增的 GR7 验收

[从零建档与分支编辑](gr7-020.md)已通过两种机型的原版 GR7 打开和另存。FP0R 的 17 个分区、FP-XH 的 18 个分区全部一致，只有时间变化。另有 19 块授权样本的可逆编辑检查。完整工程仍需要匹配的文件后端。

## 11 项结果

| 优先级 | 项目 | 已验证的操作 | 边界 |
| --- | --- | --- | --- |
| P0 | 实机通讯 | 模拟器、串口替身、本机 TCP/UDP 回环和错误响应 | 现场没有授权的测试 PLC。未访问现场端口，未验证设备运行 |
| P0 | C-NET 和 MEWTOCOL | [`identify_panasonic_protocol`](mewtocol.md) 区分连接标签、有效读数和从站报错，支持 `%` 或 `<` 单帧及按字读取的多帧应答 | 只核对已记录的 RT、RDD、RDL、RDF、RCS、RCP 和 RCC 读事务。不能由连接标签确认端口协议 |
| P0 | 原版 7.7.4 复编 | 混合网络、五图 SFC 及三份四任务工程从 7.7.5 降版后，在 7.7.4 全编译并回读 | 具体结果见下表。每份实际交付工程仍需独立复编 |
| P1 | IDE 窗口与弹窗 | 在真实启动确认框上核对进程、窗口归属、按钮、批处理路径、锁定状态及输入摘要 | 服务只报告识别结果。未知窗口和执行中弹窗保留人工判断，未自动点击 |
| P1 | 32 位加载诊断 | 7.7.5 的 `sc_app`、`sc_base`、`mew_lib`、`fp2asc`、`us_cg` 在独立 x86 子进程中分别加载、核对路径并卸载。7.7.4 另核对实际 IDE 使用的五个模块 | 诊断限已核对的标准安装和文件摘要。未检测所有可选插件及延迟调用 |
| P1 | GR7 混合网络 | GR7 2.21.0.0 打开并重存 FP0R 的 [47 步和 208 步两份样本](gr7-native.md)，程序字、图元、注释一致 | IDE 打开和重存不代表下载或运行通过 |
| P1 | GR7 独立编解码 | `inspect_gr7_program_body` 从图元和助记符重建了一个授权样本的 19 个 PB，共 480 个网络、2,878 条指令记录、6,524 步。两段摘要逐 PB 一致。可在受支持的网络上插入、删除或替换 | [文件外层](gr7-portable.md)另需适用后端。未知指令只保留，未覆盖全部机型和指令 |
| P1 | 系统和以太网配置 | FP-XH 支持 18 个移植子组，FP0H ET 同型支持 13 个以太网子组。三系列支持按字段设置输入捕捉、中断及[六项串口参数](plc-configuration.md#plc-侧串口)。两款 ET 的离线校时、缓冲区和四任务工程均通过原版复编 | 以 `editable` 为准。未开放任意系统寄存器、FTP 凭据和 EtherNet/IP 内部结构编辑 |
| P2 | 建工程和换型 | 3 个系列共 8 个机型组，每组向其余 7 组换型。在两个文件版本上共 112 个用例通过回读 | 原版 Pro7 7.7.4 编译仅覆盖下表列出的组合。跨系列会重建硬件和保持区 |
| P2 | 7.5.x | 9 个版本标记的两种 `.pro` 目录、ASC、混合编码 ZIP 和拒写回归。另用两份实际旧文件核对 `SC!VERS` 解析 | 旧文件的版本分别为 7.2.3.0、7.6.0.0。尚无原版 7.5 工程或 IDE 证据。写入仍拒绝 |
| P2 | 复杂 Demo | [9 份演示文件](../demo/README.md)，新增 `Branch20.fpx`、`Sequence.pro`、`Process.fpx` 和可复现的 JSON 描述 | [单独下载 Demo](https://github.com/AMXZzzz/FPWIN-MCP/releases/download/v0.20.0/FPWIN-MCP-0.20.0-demo.zip)。无客户工程、手册、厂商 DLL 或私有档案 |

## 原版 Pro7 7.7.4.0 编译记录

使用独立目录中的原版 7.7.4.0，核对进程的程序文件、代码生成器和核心组件的版本与 SHA-256。选择“编译全部”后读取编译消息，再保存、关闭并解析文件。15 份回读的机型、程序、SFC 图、任务、库引用、地址注释和配置都通过核对。未用历史步数代替编译结果，未执行批处理确认。

| 样本与操作 | 份数 | 每份步数 | 错误 | 警告 |
| --- | ---: | ---: | ---: | ---: |
| `Mixed.pro` 降版，输出与 `Legacy.pro` 相同 | 1 | 35 | 0 | 3，DT100 与 DT101 直接地址 |
| 5 张 SFC、57 条转移的 7.7.5 工程降版 | 1 | 1286 | 0 | 0 |
| 新建 T32、FP-XH ET 转 F32 | 2 | 252 | 0 | 0 |
| 726 字节记录的 T32 转 C32、T32 转 FP-XH ET | 2 | 252 | 0 | 0 |
| 新建 FP0H ET 并设置 COM1 和 IP、FP0H ET 转 FP-XH ET | 2 | 252 | 0 | 0 |
| T32 转 FP0H T、T32 转 FP0H ET | 2 | 252 | 0 | 0 |
| FP0H T 绑定循环、定时中断、中断 0 和中断 7，未启用两路输入 | 1 | 49 | 0 | 2 |
| 上一组在独立副本中将 `system:240` 和 `system:247` 设为 `#1` | 1 | 49 | 0 | 0 |
| 下表 7.7.5 的三份无警告工程降版，涵盖 FP0R T32、FP0H ET 与 FP-XH ET | 3 | 49 | 0 | 0 |

两份 FP0H T 中断测试仅核对编译器对不同输入配置的响应。`interrupt_warnings` 会指出已绑定程序但输入未启用的任务。预检不会自动启用任何物理输入。各机型的输入分配和触发方式应按实际电气设计复核。

## 原版 Pro7 7.7.5.0 编译记录

以下五份输入和网络配置的全编译使用独立的合成副本。全部绑定循环、定时中断、中断 0 和中断 7，显式启用 X0、X7 中断与 X3 捕捉。重存后逐条核对完整系统记录，FP0H ET 的 256 条、FP-XH ET 的 284 条和 FP0R T32 的 94 条均与各自输入逐字节一致。

| 配置与机型 | 份数 | 每份步数 | 每份错误 | 每份警告 |
| --- | ---: | ---: | ---: | ---: |
| FP0R T32，三项输入设置 | 1 | 49 | 0 | 0 |
| FP0H ET、FP-XH ET，接收区从 DT21000 和 DT21200 起，无对应 GVL 数组 | 2 | 49 | 0 | 4 |
| 两种 ET，接收区改为 DT100 至 DT299、DT300 至 DT329，并在 GVL 声明等长 WORD 数组 | 2 | 49 | 0 | 0 |

三份无警告工程分别用 `save_pro7_downgrade` 生成兼容副本。原版 7.7.4.0 全编译后回读，系统记录逐字节一致。

反例各有两条编译器保留区重叠警告和两条全局声明不匹配警告。正例可用 [ethernet.json](../examples/ethernet.json) 复现，按机型设 `model` 为 `FP0H_ET` 或 `ET`。每份正例设定 40 个字段，包含每周校时、时区、超时、重试、9 组连接数量及第 1、9 组接收区。以上只核对工程中存储的配置，未联网校时或收发数据。

### 串口与通信格式

在 `7.7.5.0` 上另测五份工程。每份均使用 [sequence.json](../examples/sequence.json) 的程序和 [serial.json](../examples/serial.json) 中相应机型的配置，均编译为 252 步，0 错误、0 警告。重新编译同一副本只计一次。

| 机型 | 验证方法 | 逐字节核对的系统记录 |
| --- | --- | ---: |
| FP0H ET | 在 IDE 修改 COM0 数据长度、COM1 协议与格式、COM2 协议，对照 MCP 输出 | 256 |
| FP0R T32 | 在 IDE 修改 TOOL 速度与校验、COM1 协议与速度，对照 MCP 输出 | 94 |
| FP0H T | MCP 创建 COM0 至 COM2，IDE 全编译并重存 | 114 |
| FP0R 16k | MCP 创建 TOOL 和 COM1，IDE 全编译并重存 | 79 |
| FP-XH T | MCP 创建 COM0 至 COM3，IDE 全编译并重存 | 148 |

五组共 691 条记录逐字节相同，程序、任务、SFC 和库引用均一致。摘要按字段编号升序拼接解压后的完整记录计算，包含配置标志。可在源码包中运行 `python -m unittest tests.test_serial19` 复核。两版 Pro7 合计 25 份全编译记录，0 错误、13 条警告，其中 21 份没有警告。编译和文件一致性均未验证物理串口或接线。

## 在自己的电脑复现

使用源码环境运行下方脚本。便携版将解释器路径替换为 `.\runtime\python.exe`。输出目录需可写，重复运行时换一个空目录。

```powershell
.\.venv\Scripts\python.exe -I -X utf8 .\examples\verify_v019.py --output .\work\demo19
```

脚本调用真实 MCP 会话，读取 [process.json](../examples/process.json)，独立生成并还原 PB 的程序和网格，核对第 1 网的 18 条指令和 4 个输出的条件关系，再按 [sequence.json](../examples/sequence.json) 创建 FP0R T32、迁移到 FP0H ET、核对两个工程的任务和 SFC。随后另建并回读 FP0H T 三串口工程和 FP0H ET 网络配置工程。预期返回 `serial_verified=true`、`ethernet_verified=true`、`verified=true`、`gr7_steps=47`、`gr7_body_verified=true` 和 `compiled=false`。脚本不启动 IDE、不访问 PLC。前两份 Pro7 输出在 7.7.4 中全编译的参考结果均为 252 步、0 错误、0 警告。

### 可选的 GR7 文件写回

默认只验证独立程序块，结果中 `gr7_file` 为 `null`。安装了[匹配的本机组件](gr7-native.md)时，可在新的输出目录额外生成 `Process/Process.fpx`。

```powershell
.\.venv\Scripts\python.exe -I -X utf8 .\examples\verify_v019.py --output .\work\write19 --write-fpx
```

工具先读取 `Parallel.fpx` 的 PB1 网络总数，再用 `process.json` 整段替换。原样本有两网程序和一网空行，替换时应计入空行。脚本先确认只有程序和网格两段变化，再另存、重新打开并逐字节比较。预期 `gr7_file.verified=true`。本机回读结果与 GR7 验过的 `Process.fpx` 仅文件头的保存时间不同，原样本未变。不会打开 IDE 或连接设备。

### 只读复核所有 GR7 程序块

运行 `python -I -X utf8 examples/verify_gr7_blocks.py demo/Process.fpx`，文件后端只用于打开工程。脚本按网号读取布局并单独重建每个 PB，核对程序与网格摘要，再验证源文件没有变化。授权非空样本中 247 个网络可从常规定义恢复，233 个需保留布局。详细口径见 [GR7 复原说明](gr7-native.md)。不随包提供该样本。

### 原版 7.5.x 样本

**尚未取得原版 7.5.x 工程或 IDE。** 当前把两种目录都纳入合成测试。一种带 `Pro!Vers:` 和 `PLC!Type:`，另一种在旧目录的第 4、5 条元数据中存放 `SC!VERS`。对后一种 7.x 记录，解析器要求两条记录的相互引用和版本一致，再按不含声明 GUID 的旧格式读取。`version_source="SC!VERS"` 时机型仍未知，`plc` 返回 `null`。缺记录、版本冲突、重复记录、链接损坏均有拒绝测试。

另用两个公开的旧版文件核对 `SC!VERS` 读取路径。只读检查树、对象、变量、任务、正文及写入拒绝，未在 IDE 中打开，文件不随包分发。

| 公开文件 | 记录版本 | 树节点 | 对象 | 声明 | 梯形图正文 | 已分配程序的任务 |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| [Fluxtronic 样本](https://github.com/fluxtronic-medical/Fluxtronic/blob/7c8c5ec8ce042924428d8d83fce727c6e1d2d646/Firmware/CLP/OLD/Respirador%20-%20v2.pro) | 7.2.3.0 | 69 | 8 | 161 | 6 | 1 |
| [AquilaElecta 课程样本](https://github.com/AquilaElecta/Grundlagen-der-SPS-Programmierung/blob/2c52d9ce7d92b0c9bcffcee05e154642c341422e/LiyangJi_Alarmanlage_Zusatzaufgaben.pro) | 7.6.0.0 | 54 | 2 | 47 | 1 | 1 |

测试按[松下版本记录](https://infohub.industry.panasonic.eu/data/fpwin/en/topics/t-0000014305.html)的 7.5.0.0、7.5.0.1、7.5.1.0、7.5.1.1、7.5.2.0、7.5.2.1、7.5.3.0、7.5.3.1 和 7.5.4.0 各自生成带该版本号的测试输入。每个版本均检查带 BOM 的 UTF-16LE、UTF-16BE 变量声明与 UTF-8 ST 源码共存的 ZIP，版本混用时拒绝打开。`listed_release` 仅描述版本号是否出现在该记录中，`inspection_only` 表示只读。

若有原版 7.5.x 样本，可在只读会话调用 `inspect_project_structure(path=文件路径)`，依次核对 `overview`、`tree`、`objects`、`variables`、`tasks` 和 `source`。也可运行 `python -m fpwin_mcp.structure D:\Tests\legacy.pro --view tasks`。只读解析接受能识别的布局，未识别部分不做推断。请用原 IDE 或同一工程的原始导出核对对象、任务和正文，再记录兼容结论。
