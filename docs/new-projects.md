# 让 AI 从空目录生成 Pro7 工程

## 支持的 8 个机型组

`inspect_new_pro7_project` 的 `spec.model` 接受下表的缩写或完整机型名。换型请使用 `inspect_plc_migration` 返回的完整名称。

| 缩写 | 对应机型 | 离线配置 |
| --- | --- | --- |
| `ET` / `T` | FP-XH 32k C40ET,C60ET / C30T/P,C40T,C60T/P | 现有 FP-XH 串口、定位及 ET 以太网 |
| `FP0R16` | FP0R 16k C10,C14,C16 | TOOL 与 COM1 串口参数 |
| `FP0R_C32` / `FP0R_T32` / `FP0R_F32` | FP0R 32k C32 / T32 / F32 | TOOL 与 COM1 串口参数。新建时分别使用 DT32450、DT32450、DT24574 作为保持起点 |
| `FP0H_T` / `FP0H_ET` | FP0H 32k C32T/P / C32ET/EP | COM0 至 COM2 串口参数、X0 至 X7 中断输入的 #0 和 #1，ET 另开放 IPv4、DNS、SNTP、系统与用户连接的部分字段 |

在支持的 726 和 730 字节布局中，跨系列及 FP0R、FP0H 各型号间的转换要求原记录类型码为 `0xC14`，重建目标机型的默认硬件和保持区，移除旧编译缓存。先核对 `affected_fields`、`non_default_fields`、`retention_impact_counts` 和 `interrupt_warnings`。有自定义 PMX、EtherNet/IP 或 FP0H 的 FTP 和 SD 设置时会停止。FP-XH ET/T 间仍沿用下文的配置保留规则。

[松下 FP0R 手册](https://mediap.industry.panasonic.eu/assets/custom-upload/Factory%20%26%20Automation/PLC/Manuals/mn_fp0r_user_pid_en.pdf#page=109)列出的 DT 地址上界为 16k 的 DT12314 和 32k 的 DT32764。检查占用范围时计入数组和多字类型的末字，地址上界不能代替编译器分配或保持范围的检查。

v0.20.0 可以用 `examples/verify_v019.py` 在本地重建 T32、转 FP0H ET 并核对任务和 SFC。脚本还会用 [serial.json](../examples/serial.json) 的 `FP0H_T` 设置生成 `Serial.pro`，并按 [ethernet.json](../examples/ethernet.json) 生成 FP0H ET 网络样本。`settings` 同时指定 X0 和 X7 的中断以及 X3 的脉冲捕捉。将 `model` 改成 `ET` 可创建同配置的 FP-XH ET 样本。原版 7.7.4 的[实测结果](offline-validation.md)另列。

## 原生工程的创建流程

v0.20.0 可以在本机新建上述 8 个机型组的原生 `.pro` 工程。无需打开已有工程、准备模板或启动松下软件。生成器按所选机型建立系统配置、内存分区、任务目录和空 GVL，再写入指定的程序与声明。源码中的 `tools/build_fpxh_defaults.py` 从核对过摘要的公开测试样本提取 FP-XH 记录定义。

## 先试用一条指令

> 用 fpwin 创建一个 FP-XH 32k ET 工程 CounterDemo，版本 7.7.5.0，COM1 站号设为 12。声明 INT 全局变量 G_Count，让程序 MainCycle 引用它并在每次执行时赋值 7。把 MainCycle 绑定到 Programs。先列出计划，再保存到新目录。回读文件和任务，检查编译条件。不要启动 IDE 或连接 PLC。

在只读会话中可以预检。保存需要以 `--output` 指定输出目录。不要沿用已存在的副本名。AI 应将以下对象作为 `inspect_new_pro7_project` 的 `spec` 参数。

```json
{
  "model": "ET",
  "version": "7.7.5.0",
  "global_variables": [{"name": "G_Count", "type": "INT"}],
  "definitions": [
    {"kind": "PRG", "name": "MainCycle", "externals": ["G_Count"], "code": "G_Count := 7;"}
  ],
  "serial": {"COM1": {"station": 12}}
}
```

1. 核对 `objects`、`tasks`、`settings`、`unbound_new_programs` 和 `plan_sha256`。需要纯空白工程时传 `spec={}`。
2. 在 `create_pro7_project` 中传相同的 `spec`、计划摘要和 `name="CounterDemo"`。输出为 `CounterDemo/CounterDemo.pro` 和 `review.json`。不会把当前打开的工程、未保存的改动或配套库带入新工程，也不会自动切换工程。
3. 对返回的 `path` 调用 `verify_saved_project`，检查二进制、对象、元数据、配置和库。若当前会话有未保存修改，先保存或撤销，再用 `open_project` 打开新文件。
4. 调用 `inspect_pro7_build` 检查 `issues`、`targets`、`ready_for_local_build`。`direct` 表示格式一致，`upgrade_copy` 表示用新版处理副本，`downgrade_copy` 需要先保存兼容副本，`blocked` 应查看原因。工具不启动 IDE。只有对应版本 Pro7 重新编译并核对结果，才能确认该版本通过。

## 参数范围

新建时，`spec.model` 接受下表中的别名或完整机型名，默认为 `ET`。`version` 可选 `7.7.5.0`（默认）和 `7.7.4.0`。这是输出文件的版本，编译结果需要在对应版本的 Pro7 中另行确认。

| 新建别名 | 完整机型名 | 可配置的 PLC 侧串口 |
| --- | --- | --- |
| `ET` | `FP-XH 32k C40ET,C60ET` | COM0 至 COM3 |
| `T` | `FP-XH 32k C30T/P,C40T,C60T/P` | COM0 至 COM3 |
| `FP0R16` | `FP0R 16k C10,C14,C16` | TOOL、COM1 |
| `FP0R_C32`、`FP0R_T32`、`FP0R_F32` | `FP0R 32k C32`、`FP0R 32k T32`、`FP0R 32k F32` | TOOL、COM1 |
| `FP0H_T`、`FP0H_ET` | `FP0H 32k C32T/P`、`FP0H 32k C32ET/EP` | COM0 至 COM2 |

| 参数 | 作用 |
| --- | --- |
| `definitions` | 按依赖顺序定义 DUT、FUN、FB、PRG。正文默认为 ST。LD 和 FBD 需要完整的 `BODY … END_BODY` 文本 |
| `global_variables`、`externals` | 在 GVL 定义全局变量。在使用它的程序中列出名称，生成外部引用 |
| `bindings` | 省略时按定义顺序将 PRG 和图绑定到 Programs。`[]` 保留未绑定状态。显式列表如 `[{"task":"Programs","program":"MainCycle"}]` |
| `serial`、`settings` | 按机型和端口传入 `station`、`baud_rate`、`protocol`、`data_bits`、`parity`、`stop_bits`，详见[串口选项](plc-configuration.md#plc-侧串口)。已开放的配置字段按 `system:编号`、`connection:名称`、`pmx:…` 指定。同一串口字段只填一次 |
| `channels`、`interpolation` | 仅 FP-XH 支持。通道 0 至 5，插补组 0+1、2+3、4+5。CH4、CH5 需要支持六轴的 CPU。`{"channels":{"0":true,"1":true},"interpolation":{"0+1":true}}` 同时分配两轴和插补组 |
| `charts` | 最多 20 张 SFC，每张图最多 128 个阶段、500 个元素。变量、动作及转移名称需可解析 |

普通声明、定义、图和任务绑定合计每批最多 100 项，自动绑定也占用条目。可按需继续对常规工程使用 `inspect_pro7_additions`。含 SFC 的工程后续请用 `inspect_pro7_sfc` 和 `save_pro7_sfc` 编辑图。

## 新建 FP0R16 工程

下面的 `spec` 将 TOOL 站号设为 1、COM1 站号设为 12，并在 DT100 至 DT115 声明一个 16 字的全局数组。可直接沿用上面的预检、创建和复核流程。

```json
{
  "model": "FP0R16",
  "version": "7.7.5.0",
  "serial": {"TOOL": {"station": 1}, "COM1": {"station": 12}},
  "global_variables": [
    {"name": "G_Buffer", "type": "ARRAY [0..15] OF WORD", "address": "%MW5.100"}
  ]
}
```

- 根据[松下 FP0R 规格表](https://industry.panasonic.eu/products/automation-devices-solutions/programmable-logic-controllers-plc/fp-series-plcs/plc-fp0r)，这三种 CPU 的 DT 区有 12,315 字，地址范围为 DT0 至 DT12314。计算末字时要计入整个数组或双字变量。例如，上面的 16 字数组最晚可从 DT12299 开始。从 DT12300 开始会占到 DT12315，新建和换型预检都会拒绝。程序中的直接地址和实际 I/O 仍需另行核对。
- 站号用 1 至 99 的整数。打开工程后，调用 `get_plc_serial_ports` 查看 `station.writable_ranges` 和 `config_sha256`，用 `set_plc_serial_port` 暂存修改。波特率与协议只读，保留工程原始编码。实际可用接口取决于 CPU。
- FP0R16 不提供 FP-XH 的 PMX、插补组或以太网配置。创建时省略 `channels` 和 `interpolation`。

## 顺序、选择和并行

下例可直接作为 `spec`。初始步按两个入口条件选路，各支路结束后汇合。接下来的两步并行执行，满足统一条件后结束。变量没有外部输入，仅供离线检查拓扑。

```json
{
  "charts": [{
    "name": "Sequence",
    "variables": [
      {"name": "LeftBranch", "type": "BOOL"},
      {"name": "RightBranch", "type": "BOOL"},
      {"name": "Done", "type": "BOOL"},
      {"name": "AllReady", "type": "BOOL"}
    ],
    "steps": [
      {"name": "Idle", "choices": [
        {"when": "LeftBranch", "name": "LoadLeft", "condition": "Done"},
        {"when": "RightBranch", "name": "LoadRight", "condition": "Done"}
      ]},
      {"name": "WaitReady", "condition": "AllReady"},
      {"parallel": [{"name": "StepA", "actions": ["SetDone"]}, {"name": "StepB"}], "condition": "Done"},
      {"name": "FinishStep", "condition": "AllReady"}
    ],
    "actions": {"SetDone": "Done := TRUE;"}
  }]
}
```

`get_sfc_chart(name="Sequence")` 应显示 7 条转移，均能关联步与条件。每个 `choices` 或 `parallel` 支持 2 至 12 路。普通步可用 `condition` 引用 BOOL 或 `transitions` 中的命名正文，例如 `{"Finish":"Finish := Done;"}`。动作和转移可用 ST 字符串，或用含 `language` 和 `code` 的对象。降版仅接受已识别的本地图、完整连线和可核对的 ST 子正文。

多步支路用 `steps`，条件回跳用 `label`、`jump` 和 `continue`。嵌套选择与并行、回跳限制及图元复核方法见[新建多步和嵌套 SFC](sfc-creation.md)。

## FP-XH 与 FP0R16 跨系列换型

跨系列换型时，**副本中的 PLC 侧硬件设置和保持区起点采用目标机型的默认值**，串口站号也会重置。工具保留源工程的程序、声明、SFC、任务、地址注释、库引用、电脑侧连接参数和文件版本，重建内存分配并清除旧编译缓存。切回原机型也无法恢复之前自定义的系统参数。

1. 打开已保存、没有草稿的工程。用 `inspect_plc_migration` 的 `target_model` 指定上表中的**完整机型名**，例如 `{"target_model":"FP0R 16k C10,C14,C16"}`。免模板换型时省略 `target_path`。
2. 若 `can_save=false`，先查看 `blockers`。跨系列换型只接受已核对的 730 字节机型记录和内存布局。源工程含自定义 PMX 或 EtherNet/IP 数据时会阻止转换。预检通过后，确认 `field_action` 为 `reset_controller_defaults`。查看 `non_default_fields` 中偏离源机型默认值的字段编号，再按 `affected_fields` 对照前后值。`retention_impact_counts` 统计已识别固定地址声明中进入和退出保持区的数量。副本的 `review.json` 仅记录受影响的字段编号，预检响应可核对字段值。
3. 核对通过后调用 `save_plc_migration`，传入新副本名 `name`、计划的 `plan_sha256`，并将 `to_plc` 原样用作 `target_model`。重新打开副本，按目标 CPU 核对固定地址、专用指令、端子分配、保持区与通信参数，再用目标版本 Pro7 全编译。

FP-XH 的 ET 与 T 之间换型沿用原规则。ET 转 T 会移除 ET 专属配置，T 转 ET 会补入默认值。需要把另一份 FP-XH 工程的设置一并带入时，使用下节的硬件配置移植。

## 从另一工程移植硬件配置

打开需要保留程序的目标工程，向 `inspect_pro7_hardware` 传入 `source_path` 和非空 `groups`。两份文件须为同版本、同机型记录长度的常规 FP-XH 工程，或同型号的 FP0H ET 工程。FP0H ET 仅支持下述以太网子组。机型不同时显式传 `change_model=true`。预检列出字段变化、整块摘要和移除的专属字段。核对后将原参数、计划摘要及新副本名交给 `save_pro7_hardware`。来源或目标变更时需要重新预检。

| 组 | 导入内容 |
| --- | --- |
| `inputs` | 高速计数、中断、捕捉与滤波字段 |
| `motion` | 脉冲输出和完整 PMX 定位块，包括定位表 |
| `serial` | PLC 侧串口与 PC-link 配置 |
| `ethernet` | ET 专属系统字段和已识别的 EtherNet/IP 整块。含未知子对象时拒绝导入 |
| `operation` | 已列入规则的运行参数 |

两种 ET 机型都能单独选择 `ethernet.address`、`ethernet.clock`、`ethernet.connection_count`、`ethernet.system1`、`ethernet.user1` 至 `ethernet.user9`。在 FP0H ET 上仅复制已验证可写的字段，保留目标工程的 FTP 设置。选 `ethernet.connection_count` 和 `ethernet.user9` 可一次移植连接数量和第九组连接。FP-XH 另外支持 `ethernet.tcp`、`serial.COM0` 至 `serial.COM3`。整组与其子组不能混选。

保留目标程序、声明、任务及电脑侧连接参数。换型可能添加或移除专属配置，不能靠切回机型恢复旧值。EtherNet/IP 只做已识别布局的整块移植。端子、地址、运动参数和程序行为仍须独立确认。

## 复现示例

### FP0R16、嵌套 SFC 与降版

选择尚未包含 `FP0R775` 和 `FP0R774` 的输出目录，运行 `examples/verify_v018.py`。源码目录使用第一条命令，Windows 免安装包解压目录使用第二条。

```powershell
.\.venv\Scripts\python.exe -B -X utf8 .\examples\verify_v018.py --output .\trial-v018
.\runtime\python.exe -I -B -X utf8 .\examples\verify_v018.py --output .\trial-v018
```

脚本通过本地 stdio 创建 `FP0R775/FP0R775.pro`，再降版另存为 `FP0R774/FP0R774.pro`。两份文件均重新打开，核对机型、版本、清单、COM1 站号 12、Programs 任务和 `InspectCycle` 的 7 条转移，其中 `Retry` 经标签 `Again` 回到 `InspectPart`。成功时返回 `verified=true`、`compiled=false`。示例脚本仅做文件回读和编译条件预检。另用 Pro7 7.7.5.0 实测，7.7.4 格式的副本、将 7.7.5 工程 COM1 站号改为 23 的副本均为 187 步、0 错误、0 警告。未使用 7.7.4 IDE 复编，也未连接 PLC。

### FP-XH 新建与硬件配置移植

从源码安装后用已安装本版的 Python 运行。Windows 免安装包则在解压目录使用第二条命令，任选其一。

```powershell
.\.venv\Scripts\python.exe -I -X utf8 .\examples\new_project.py --output .\trial-new
.\runtime\python.exe -I -X utf8 .\examples\new_project.py --output .\trial-new
```

脚本以空目录启动 stdio，生成并复读 Counter、Sequence、Sequence774、Settings、CounterT 和 Migrated 六份测试工程。最后一份把配置从 Settings 导入 CounterT，同时切换为 ET。成功返回 `verified=true` 和 `compiled=false`。示例不会下装、联机或执行编译。

预检和创建应使用同一套运行环境。Python 3.12 与便携包内置的 Python 3.14 使用不同的压缩库，生成的二进制及由源摘要派生的对象 GUID 可能不同。跨环境请重新预检。本次六份样本的正文、声明、任务、图结构和硬件配置均已交叉核对。
