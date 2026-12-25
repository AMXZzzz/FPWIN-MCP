# PLC 配置操作指南

适用于 FPWIN-MCP 0.14.0 和 FPWIN Pro 7.7.4 / 7.7.5 已识别布局的离线 `.pro` 工程。首次使用建议先用 `--read-only` 检查文件。`.asc` 和导入 ZIP 缺少完整的原生硬件配置，配置工具会拒绝这些输入。

本机已建 Pro7 索引时，用 `get_system_register(field_id="330")` 将工程字段与检索结果一起查阅。用 `check_plc_compatibility(plc="FP-XH C60ET")` 检查程序中的引用和地址变动。详见[知识库指南](offline-manual.md)。

## 先确定要改哪一端

| 目的 | 读取工具 | 暂存工具 |
| --- | --- | --- |
| 更改 Pro7 使用的电脑端串口号、波特率、自动选择开关、连接目标 | `get_communication_parameters(side="connection")` | `set_communication_parameters` |
| 更改 PLC 侧串口速率、站号或通信协议 | `get_plc_serial_ports` | `set_plc_serial_port` |
| 检查 PLC 端口的原始字段、IP 或用户连接 | `get_communication_parameters(side="system")` | `set_system_registers` |
| 查看保持区、扫描时间、高速计数、脉冲输出等已保存的字段 | `get_system_registers` | 只写返回 `editable=true` 的字段 |
| 核对 PMX 与 F385 写入，调整单轴定位初值 | `get_pmx_configuration`、`get_pmx_table`、`get_pmx_runtime_writes` | `set_pmx_axis`、`set_pmx_table` |
| 调整任务内已有程序的调用顺序 | `get_plc_configuration` | `set_task_order` |
| 将同一应用适配到另一机型 | `inspect_plc_migration` | `stage_plc_migration` |

两端的参数单独存储。更改电脑连接参数不会自动改变 PLC 的串口或以太网配置。所有页面展示工程文件中的值，无法据此判断当前物理连接、设备实际参数或选项是否生效。关于电脑连接参数可参阅[松下 Pro7 入门指南](https://mediap.industry.panasonic.eu/assets/download-files/import/mn_fpwinpro7_guide_pid_en.pdf#page=28)。

### 支持的记录布局

当前配置写入范围限于以下两种实测类型，并且工程内部的类型记录必须与文件头对应。

| Pro7 目标型号 | 内部机型代码 |
| --- | ---: |
| `FP-XH 32k C30T/P,C40T,C60T/P` | 2102（726 字节）或 3092（730 字节） |
| `FP-XH 32k C40ET,C60ET` | 2100（726 字节）或 3092（730 字节） |

730 字节布局在两组机型中都可能读到 3092。工具同时核对文件头、记录内的两处能力标志、尾标记及 EtherNet/IP 区段，任意不符均不开放编辑。

`get_plc_configuration` 返回 `known_layout`、`problems`、`config_sha256`、任务、保持区和原生记录摘要。遇到未核实的型号或异常布局时不开放配置编辑。已识别的定位块会返回 `pmx` 摘要。若 `pmx_issue` 有值，请查阅 [PMX 操作与复核](pmx.md)。EtherNet/IP 专有数据仅做摘要比较。

## 读取与修改

下面的参数使用 JSON。尖括号代表上一次调用返回的实际字段。示例数值仅解释调用方法，现场数值应来自工程师确认的配置表。

1. 用 `open_project` 打开离线工程。用 `get_plc_configuration` 确认型号、任务、保持区和待查问题。
2. 调用下列读取工具查看目标项目中实际存在的字段。读取参数可按 `offset` 和 `next_offset` 分页。`group` 按前缀筛选。
3. 只传要修改的字段。连接参数和系统寄存器的 `changes` 用字符串 ID 和字符串值。PMX 使用字段名和整数值。同一调用中的字段一起暂存，任一项失败时保留原草稿。
4. 每次写入使用最新的 `config_sha256`。后续以返回的新值继续，不要将程序正文摘要、工程文件摘要或差异摘要混用。

### 电脑端串口

调用 `get_communication_parameters` 时传入

```json
{"side":"connection","group":"serial"}
```

确认串口编号、自动选择开关和速率后，向 `set_communication_parameters` 传入

```json
{
  "changes": {
    "SerialComPortNumber": "2",
    "SerialBaudRate": "9600",
    "SerialAutoBaudRate": "0"
  },
  "expected_sha256": "<最新 config_sha256>"
}
```

仅改速率不会自动关闭自动选择。`automatic_settings` 列出仍为 1 的自动选项。连接类型、网络路由和其他未核实项保持原值。`SerialParity` 表示存储代码，含义应在 Pro7 中核对。

### PLC 侧串口

先调用 `get_plc_serial_ports`，读取每个端口的 `value`、`raw`、`editable` 和配置摘要。核对 `baud_rate.choices`、`protocol.choices`、`station.writable_ranges`。站号范围按当前文件试算，每个区间都包含两个端点。只读会话的可写区间为空。

例如，向 `set_plc_serial_port` 传入以下参数，可将三项更改一起暂存。省略的项保持原值。

```json
{
  "port": "COM1",
  "station": 2,
  "baud_rate": 9600,
  "protocol": "Modbus RTU",
  "expected_sha256": "<get_plc_serial_ports 返回的 config_sha256>"
}
```

| PLC 端口 | 站号字段 | 波特率字段 | 协议字段 | MEWTOCOL-COM | Modbus RTU |
| --- | ---: | ---: | ---: | --- | --- |
| COM0 | 521 | 532 | 522 | `#0` | `#3` |
| COM1 | 330 | 338 | 331 | `#0` | `#3` |
| COM2 | 350 | 359 | 351 | `#0` | `#2` |
| COM3 | 603 | 611 | 604 | `#0` | `#2` |

已核对布局的波特率选项按 `#0` 至 `#7` 排列，依次为 230400、115200、57600、38400、19200、9600、4800、2400。COM3 对应 Pro7 的 COM3/COM4 页，COM4 的通信模式固定。通用通信和 PLC 链接涉及额外的缓冲区及链接设置，本版仅识别其枚举值。切换前请核对设备使用的通信插件、数据格式及程序内的串口设置。

使用 `compare_plc_configuration` 检查原始值及 `before_decoded`、`after_decoded`，再用 `preview_changes` 查看速率、协议、标记和迁移记录。每次调用后都应重新读取最新摘要。仅保存到新副本，电脑端连接参数保持不变。

### PLC 侧配置

使用 `get_system_registers` 可查所有已支持的系统记录，也可仅查看可编辑项。

```json
{"group":"COM1","editable_only":true}
```

`id` 是 Pro7 文件中的字段标识符。`row_id` 是当前文件的内部记录编号。这两个编号都不能作为 PLC 硬件手册中的系统寄存器号直接使用。`#数字` 表示原始枚举值。已核对的通信字段还返回 `decoded` 和 `value_map`，仅在当前机型及端口范围内使用。

确认返回的 `330` 对应待改站号后，可向 `set_system_registers` 传入

```json
{
  "changes": {"330":"2"},
  "expected_sha256": "<最新 config_sha256>"
}
```

| 分组 | 本版开放的内容 |
| --- | --- |
| `COM0`、`COM1`、`COM2`、`COM3` | 站号、八档速率和上述两种协议。其他未核对的枚举值只读 |
| `ethernet` | 工程中已有的 IPv4 地址、连续子网掩码、网关和 DNS 地址 |
| `ethernet.system1`、`ethernet.user1` 等 | 已识别的源端口、目标端口、目标 IPv4。连接是否启用、自动获取地址及配置保留策略需另外核对 |
| `memory` | `106` 为内部继电器保持起始字，`107` 为数据寄存器保持起始地址。仅处理已经确认容量代码且存在一致镜像的记录 |

`rule` 是本工具允许的输入范围，仍需核对具体 CPU、端口、协议和硬件限制。修改速率或协议时，工具按 Pro7 保存对照组将对应记录标记更新为 8。站号等其他字段沿用原标记。工具不会自动改变未选中的关联开关。

**保持区变更**会同步更新系统字段和 PLC 类型记录中的对应起点，并在回读时核对两处。`retention_impact` 报告穿过变化边界的已识别固定地址声明。`becomes_hold` 表示进入保持区，`becomes_non_hold` 表示退出保持区。列表不能覆盖全部直接寻址、编译器动态分配、未知长度或外部库运行状态。可结合[松下 FP-XH 产品规格](https://device.panasonic.cn/ac/c/fasys/plc/plc/fp-xh/spec/index.jsp)与 Pro7 的内存分配结果复核。

### 任务顺序

`set_task_order` 只接受一个既有任务内完整、非重复的程序排列。空行和其他任务保持原样。读取 `get_plc_configuration.tasks` 并沿用真实名称。以下示例假设该任务仅有这两个程序。

```json
{
  "task":"Programs",
  "programs":["Main","Next"],
  "expected_sha256":"<最新 config_sha256>"
}
```

## 机型迁移

已在 Pro7 为同一应用准备另一机型的原生工程时，工具可以使用该工程作为模板，将当前应用最新的 ST、LD 程序本体移入其中。模板提供 PLC 型号、系统配置、电脑连接、硬件及编译设置。源工程和模板均保持原样。

1. 打开源 `.pro`，先处理当前草稿。可用 `find_plc_templates(model="C30T")` 分页检查根目录和输出目录内的候选文件。`next_offset` 非空时还有文件未检查，读取失败项独立返回。选定目标后调用 `inspect_plc_migration`，传入 `{"target_path":"目标模板.pro"}`。
2. 阅读两边的 `current`、`target`、物理 I/O、字段差异、任务与保持区影响。用 `compare_plc_configuration` 加同一路径可逐项查看差异。目标中缺少字段不代表硬件一定不支持该功能。
3. 只有 `template_plan.template_compatible=true` 时才能迁移。程序对象集合、声明、语言、返回类型、LD 网络数量、任务顺序、配套库和库缓存均需匹配。检查还会试算压缩空间。`blockers` 说明哪里不兼容。
4. 使用目标路径和本次 `template_plan.migration_sha256` 调用 `stage_plc_migration`。

```json
{
  "target_path":"目标模板.pro",
  "expected_sha256":"<template_plan.migration_sha256>"
}
```

5. 核对 `preview_changes`。机型和配置部分列出原应用到目标模板的差异，程序差异以目标模板为基准。暂存后可继续调整目标配置，`compare_plc_configuration` 留空时比较原应用和最终草稿。
6. 按下节另存。`discard_changes` 放弃整次迁移并回到源工程。保存前后均校验源应用、模板和配套库。清单中 `migration.application_sha256` 和 `migration.template_sha256` 分别记录两个输入，`source_sha256` 指向实际写入所依据的模板。

没有兼容模板时，请在 Pro7 离线模式下完成 PLC 类型转换和编译选项适配。直接替换文件头型号会遗漏机型相关的系统配置。不同整机仅可比较，不能当作彼此的通用迁移模板。

## 保存与验证

- 先用 `compare_plc_configuration` 核对变更，再运行 `validate_project` 和 `preview_changes`。预览较长时按 `next_offset` 继续阅读。
- 调用 `save_project` 时传入新副本名及最新的 `diff_sha256`。服务在新目录回读副本、确认程序对象和配置变更，并生成 `review.json`。
- 串口记录变长时，可在已验证的表 4 空闲索引页中复用现有空间，并更新表 5 的行指针。预览和保存结果的 `moved_system_rows` 列出涉及的字段、行号与前后记录容量。复用空闲槽时文件长度和物理记录边界不变。730 字节布局还可将变长的系统记录移至文件内的预留区，验证前一物理槽、回链和索引指针。无可用空间时尝试紧凑压缩，仍放不下就拒绝整批修改。
- 读取时可查看 `compressed_bytes` 和 `capacity_bytes`。`shared_record=true` 表示这些参数存放在同一条记录中，不能将它们的剩余空间加总。即使文本长度相同，压缩后也可能多占字节。
- 先对保存路径执行 `verify_saved_project`，再在 Pro7 打开副本，逐项核对连接参数、系统寄存器、保持范围、任务和硬件型号，执行“编译全部”。保存关闭后可再次复核。`changed_settings` 为发生变化的字段键，`changed_blocks` 为原生块编号。块变化可能包含 Pro7 维护的其他元数据。
- Pro7 清单版本号为 2。旧版清单仍可读取，缺少配置快照时 `same_configuration` 等字段返回 `null`。当 PLC 类型块只有时间字段变化，`type_block_time_only` 为真，严格比对仍报告该块发生了变化。此标志只说明类型块，其他字段和块需单独检查。

## 本版的验证范围

自动化测试使用合成数据，覆盖配置解析、两端隔离、过期摘要、索引异常、空间不足、保持区镜像、模板迁移、撤销、保存和复核。除合成工程回归外，已在 Pro7 7.7.5.0 中用 `Mixed.pro` 的副本创建 C30T/P、C40T、C60T/P 模板，换型时选择保持当前设置。MCP 将带 ST 改动的 C40ET/C60ET 应用迁入该模板，复编为 35 步、0 错误、3 条原有直接地址警告。复读保留目标的 148 个系统字段和源程序改动。

在 `Mixed.pro` 的 730 字节类型记录上，已同时修改 COM1 站号为 12、模式为 Modbus RTU、波特率为 57600、IPv4 地址为 `192.168.1.19`，以及 WR 和 DT 保持起点为 503 和 32400。系统记录原槽不足时可在已核验的连续记录和预留空间内迁移。Pro7 7.7.5.0 离线全编译为 0 错误、3 条原工程直接地址警告，保存后六个值和保持区镜像一致。以上均为测试值，未连接 PLC。

早期四份实际工程覆盖两种 726 字节 FP-XH 布局。离线回读测试遍历四个串口和八档速率，共 128 组，分组搭配两种协议和一位、两位站号。另在 Pro7 的 C30T 系列副本中手工修改三处速率、两处协议，与 MCP 从相同起点生成的副本对照。148 条系统记录、对应行指针及首个空闲索引页一致。该对照仅覆盖这五处改动。站号和 ET 型号经过文件级测试。该批早期样本未在 IDE 中编译修改后的工程，未连接 PLC。
