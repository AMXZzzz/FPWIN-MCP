# PLC 配置操作指南

适用于 FPWIN-MCP 0.20.0 和 FPWIN Pro 7.7.4 / 7.7.5 已识别布局的离线 `.pro` 工程。首次使用建议先用 `--read-only` 检查文件。`.asc` 和导入 ZIP 缺少完整的原生硬件配置，配置工具会拒绝这些输入。

本机已建 Pro7 索引时，用 `get_system_register(field_id="330")` 将工程字段与检索结果一起查阅。用 `check_plc_compatibility(plc="FP-XH C60ET")` 检查程序中的引用和地址变动。详见[知识库指南](offline-manual.md)。

## 先确定要改哪一端

| 目的 | 读取工具 | 暂存工具 |
| --- | --- | --- |
| 更改 Pro7 使用的电脑端串口号、波特率、自动选择开关、连接目标 | `get_communication_parameters(side="connection")` | `set_communication_parameters` |
| 按名称修改 PLC 侧 IP、系统连接和用户连接 | `get_plc_ethernet` | `set_plc_ethernet` |
| 更改 PLC 侧串口速率、站号或通信协议 | `get_plc_serial_ports` | `set_plc_serial_port` |
| 检查 PLC 端口的原始字段、IP 或用户连接 | `get_communication_parameters(side="system")` | `set_system_registers` |
| 查看保持区、扫描时间、高速计数、脉冲输出等已保存的字段 | `get_system_registers` | 只写返回 `editable=true` 的字段 |
| 核对 PMX 与 F385 写入，调整单轴定位初值 | `get_pmx_configuration`、`get_pmx_table`、`get_pmx_runtime_writes` | `set_pmx_axis`、`set_pmx_table` |
| 调整任务内已有程序的调用顺序 | `get_plc_configuration` | `set_task_order` |
| 将同一应用适配到另一机型 | `inspect_plc_migration` | 免模板用 `save_plc_migration`，目标模板用 `stage_plc_migration` |

两端的参数单独存储。更改电脑连接参数不会自动改变 PLC 的串口或以太网配置。所有页面展示工程文件中的值，无法据此判断当前物理连接、设备实际参数或选项是否生效。关于电脑连接参数可参阅[松下 Pro7 入门指南](https://mediap.industry.panasonic.eu/assets/download-files/import/mn_fpwinpro7_guide_pid_en.pdf#page=28)。

### 支持的记录布局

各机型的可写范围不同，并且工程内部的类型记录必须与文件头对应。

| Pro7 目标型号 | 内部机型代码 |
| --- | ---: |
| `FP-XH 32k C30T/P,C40T,C60T/P` | 2102（726 字节）或 3092（730 字节） |
| `FP-XH 32k C40ET,C60ET` | 2100（726 字节）或 3092（730 字节） |
| `FP0R 16k C10,C14,C16` | 3092（726 或 730 字节，能力字 4 和 0） |
| `FP0R 32k` 的 C32、T32、F32 | 3092（726 或 730 字节，分别检查能力字和字段集合） |
| `FP0H 32k` 的 C32T/P、C32ET/EP | 3092（726 或 730 字节，分别检查能力字和配置对象） |

v0.20.0 还接受两组 FP-XH 对应的 726 字节、代码 3092 的记录。详见[新建与换型](new-projects.md)。三系列均可按 `editable` 调整串口、中断和脉冲捕捉。下文的 IPv4、DNS、用户连接、接收区和时钟设置适用于 FP-XH ET 和 FP0H ET。

FP0R 16k 要求 79 个系统字段的编号集合与已核对的布局一致，且没有 FP-XH 的 PMX 和 EtherNet/IP 对象。`get_communication_parameters(group="TOOL")` 可以查看 TOOL 的 11 个原始字段。`get_plc_serial_ports` 提供本工程可写范围。含 SFC 的工程也可暂存配置、预览和另存，保存时复核图和子程序摘要。

三组机型的 730 字节布局都可能读到 3092。另有带 3092 的 726 字节旧布局，需核对其版本标志。726 字节记录中的 2100 和 2102 随 ET/T 换型联动，3092 保持原值。工具同时核对文件头、记录内的两处能力标志、尾标记及 EtherNet/IP 区段，任意不符均不开放编辑。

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

v0.20.0 支持 FP0R 的 TOOL 和 COM1、FP0H 的 COM0 至 COM2、FP-XH 的 COM0 至 COM3。向 `set_plc_serial_port` 传入以下参数，可将六项更改一起暂存。省略的项保持原值。站号、速度、数据位和停止位用 JSON 整数，校验方式可选 `none`、`odd` 或 `even`。

```json
{
  "port": "COM1",
  "station": 2,
  "baud_rate": 9600,
  "protocol": "Modbus RTU",
  "data_bits": 8,
  "parity": "even",
  "stop_bits": 1,
  "expected_sha256": "<get_plc_serial_ports 返回的 config_sha256>"
}
```

| PLC 端口 | 站号 | 波特率 | 协议 | 数据位 / 校验 / 停止位 | MEWTOCOL-COM | Modbus RTU |
| --- | ---: | ---: | ---: | --- | --- | --- |
| TOOL | 310 | 318 | 311 | 313 / 314 / 315 | `#0` | 不提供 |
| COM0 | 521 | 532 | 522 | 524 / 525 / 528 | `#0` | `#3` |
| COM1 | 330 | 338 | 331 | 333 / 334 / 335 | `#0` | `#3` |
| COM2 | 350 | 359 | 351 | 354 / 355 / 356 | `#0` | `#2` |
| COM3 | 603 | 611 | 604 | 606 / 607 / 608 | `#0` | `#2` |

FP-XH 与 FP0H 在已核对的 Pro7 布局中，`#0` 至 `#7` 依次为 230400、115200、57600、38400、19200、9600、4800、2400。FP0R 从 115200 起，`#0` 至 `#6` 依次为 115200、57600、38400、19200、9600、4800、2400。比较两个系列时，即使 COM1 的字段 338 原始码相同，也会列出解码后的速度差异。

数据长度 `#0`、`#1` 分别为 8、7 位。奇偶校验 `#0`、`#1`、`#2` 分别为无、奇、偶。停止位 `#0`、`#1` 分别为 1、2 位。切换为 Modbus RTU 时若当前为 7 位，请在同一批修改中指定 `data_bits=8`。直接修改原始系统字段也会检查最终组合。完整配置见[五份串口示例](../examples/serial.json)，[原版编译与重存结果](offline-validation.md#串口与通信格式)覆盖 691 条记录。

COM3 对应 Pro7 的 COM3/COM4 页，COM4 的通信模式固定。通用通信和 PLC 链接涉及额外的缓冲区及链接设置，本版仅识别其枚举值。核对实际端口和插件时可查[松下 FP0H 通信手册](https://industry.panasonic.eu/storage/download-files/import/mn_fp0h_com_communication_user_pid_en.pdf#page=30)和[松下 FP0R 用户手册](https://mediap.industry.panasonic.eu/assets/download-files/import/mn_63489_0010_en_fp0r_hardware_europe.pdf#page=139)。实际可写值以当前工程返回的选项为准。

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
| `TOOL`、`COM0`、`COM1`、`COM2`、`COM3` | 按机型开放站号、速率、协议、数据位、校验和停止位。其他未核对的枚举值只读 |
| `ethernet` | IPv4、掩码、网关、DNS、自动获取与保持选项、SNTP 服务器、同步开关和时刻 |
| `ethernet.system1`、`ethernet.user1` 等 | 源端口、目标端口、目标 IPv4。用户连接另支持部分启用、模式、打开方式、自动打开和接收缓冲区字段 |
| `memory` | `106` 为内部继电器保持起始字，`107` 为数据寄存器保持起始地址。仅处理已经确认容量代码且存在一致镜像的记录 |

`rule` 是本工具允许的输入范围，仍需核对具体 CPU、端口、协议和硬件限制。修改速率、协议、数据位、校验或停止位时，工具按 Pro7 保存对照组将对应记录标记更新为 8。站号等其他字段沿用原标记。工具不会自动改变未选中的关联开关。

**保持区变更**会同步更新系统字段和 PLC 类型记录中的对应起点，并在回读时核对两处。`retention_impact` 报告穿过变化边界的已识别固定地址声明。`becomes_hold` 表示进入保持区，`becomes_non_hold` 表示退出保持区。列表不能覆盖全部直接寻址、编译器动态分配、未知长度或外部库运行状态。可结合[松下 FP-XH 产品规格](https://device.panasonic.cn/ac/c/fasys/plc/plc/fp-xh/spec/index.jsp)与 Pro7 的内存分配结果复核。

### PLC 侧以太网

`get_plc_ethernet` 接受 `network`、`system1`、`user1` 至 `user9` 的 `group`。检查返回的 `settings`、`editable`、`rule` 和 `warnings`。向 `set_plc_ethernet` 传入同组的字段名及字符串值即可暂存。

```json
{
  "group":"network",
  "expected_sha256":"<本次 config_sha256>",
  "changes":{"address":"192.168.1.19","netmask":"255.255.255.0","gateway":"192.168.1.1"}
}
```

需要同时扩大连接数量并启用第九组连接时，可在空白 FP-XH ET 工程上调用 `set_plc_ethernet`。下例在合并后验证接收区 DT1000 至 DT1024。`expected_sha256` 使用当前工程的实际摘要。若有冲突，本次修改全部取消。

```json
{
  "group": "multi",
  "expected_sha256": "<本次 config_sha256>",
  "changes": {
    "network": {"user_connection_count": "9"},
    "user9": {"enabled": "#1", "mode": "#2", "source_port": "12109", "buffer_start": "1000", "buffer_capacity": "25"}
  }
}
```

自动获取 IP、DNS 和保留地址的开关分别对应 `554`、`568`、`633`。这些值使用 IDE 原始枚举，请在 Pro7 核对选项和启用状态。`542`、`543`、`545`、`548` 任一同步开关置为 `#1` 时，需指定 `572` 的服务器地址或主机名。时刻按 `HH:mm` 输入，月同步日开放 1 到 28。启用时间同步不会向任何服务器发送报文。

`set_system_registers` 也接受字段 `113`、`126`、`139` 的已知两值枚举，分别涉及 SFC 步保持、电池异常警告、上升下降沿检测。只有经过布局校验且当前值在已知范围内的字段可写。网络设置不会自动改变电脑侧连接配置。

#### 每周校时与超时

`network` 组的 `weekly_day` 接受 `"#0"` 至 `"#6"` 的工程原值。`time_zone` 使用带正负号的时区，例如 `"+08:00"`、`"+05:30"`。工具将编辑范围限定在 -12:00 至 +14:00，以 15 分钟为单位。启用任一校时开关需同时有可用的 `sntp_server` 地址或主机名。

`time_setting` 为 3.0 至 30.0 秒，保留一位小数。`sync_retries` 为 0 至 3 次。`sync_retry_interval` 为 0 至 86400 秒，按 10 秒递增。这里传 **Pro7 存储的秒数字符串**。换算单位可查[松下 FP0H 以太网手册的 SNTP 参数表](https://mediap.industry.panasonic.eu/assets/download-files/import/mn_fp0h_ethernet_communication_pid_en.pdf#page=49)。[完整示例](../examples/ethernet.json)在 FP0H ET 和 FP-XH ET 上均经 Pro7 7.7.5 全编译和重存。

#### 用户连接与接收缓冲区

`get_plc_ethernet(group="network")` 的 `user_connections` 列出各组是否位于已配置的连接数量之内、接收区起止 DT 和字数、匹配的全局变量 ID 以及检查结果。可按 `group="user1"` 至 `"user9"` 单独查看。网络组还可读出每周同步日、时区、同步重试和 TCP 定时器等保存值。未核对范围的定时器只读。

| 组 | 可暂存字段 | 已核对的输入 |
| --- | --- | --- |
| `network` | `user_connection_count` | 工程字段 596，仅开放 `"5"`、`"9"` 两个样本值。缩小数量之前先处理超出的已启用连接 |
| `user1` 至 `user9` | `enabled`、`auto_open` | `"#0"` 或 `"#1"` |
| 同上 | `mode` | `"#0"`、`"#2"`、`"#4"`。本次实测的程序控制接收区使用 `"#2"` |
| 同上 | `open_method` | `"#0"` 要求非零源端口。使用 `"#2"` 时要有目标 IPv4 和非零目标端口 |
| 同上 | `buffer_start`、`buffer_capacity` | 只填写十进制数字字符串，单位为字。DT 容量字段 539 为 `"#1"` 时，起点为 0 至 32764，容量为 0 至 2048。末字不能超过 DT32764 |

这些枚举是工程中的原值。切换前在 Pro7 核对其含义和配置的通信类型。用户连接的 `transport` 只接受 `"#0"`、`"#1"`。用户与系统连接的 `idle_timeout` 支持 `"30"`、`"60"`、`"120"` 三个已回读的值。系统连接的启用、通信方式和打开方式只读。用户连接数、目标参数和接收区按同一批次的最终值检查。可通过 `set_system_registers` 一次修改多组。工具检查已启用且模式为 `#2` 的非空接收区之间是否重叠，不检查设备端口当前能否连接。

示例将第一组用户连接的接收区设为 DT100 至 DT299。使用 `set_plc_ethernet` 传入以下参数。

```json
{
  "group": "user1",
  "expected_sha256": "<本次 config_sha256>",
  "changes": {
    "enabled": "#1", "mode": "#2", "open_method": "#2", "auto_open": "#1",
    "source_port": "0", "destination": "192.168.1.45", "destination_port": "12005",
    "buffer_start": "100", "buffer_capacity": "200"
  }
}
```

接收缓冲区应有地址、长度匹配的 GVL 变量。例如在新工程的 `global_variables` 中加入 `{"name":"G_Rx1","type":"ARRAY [0..199] OF WORD","address":"%MW5.100"}`。固定地址数组支持一维 WORD、非负有序下标和 `%MW5` 字地址，新增时同时检查末字和地址重叠。接收缓冲区的第一个字保存接收字节数。

读取时请同时看 `warnings` 和 `advisories`。前者列出静态网络与用户连接配置冲突。后者提示未找到对应的固定地址 GVL 声明。移植 `ethernet` 组时根据**目标工程**的 GVL 重新核对，不自动添加变量。`compiler_reservation_checked=false` 表示尚未核对编译器保留区。即使 GVL 正确，也需在 Pro7 的“编译选项 → 地址范围”中确认保持型和非保持型 DT 分配，并执行全编译。

可用本机帮助 `get_manual_topic` 复核 `t-0000017939` 的 C40ET/C60ET 程序控制通信参数、`t-0000035203` 的缓冲区布局示例和 `t-0000014542` 的编译器地址分配。帮助中的指令参数与工程内枚举分开核对。

### 任务顺序

跨任务移动、解绑、启用预置任务和补建缺失任务请用 [`inspect_pro7_refactor`](native-edits.md#重构和任务)。

`set_task_order` 只接受一个既有任务内完整、非重复的程序排列。空行和其他任务保持原样。读取 `get_plc_configuration.tasks` 并沿用真实名称。以下示例假设该任务仅有这两个程序。

```json
{
  "task":"Programs",
  "programs":["Main","Next"],
  "expected_sha256":"<最新 config_sha256>"
}
```

## 机型迁移

### 分组移植与高速计数

使用 [`inspect_pro7_hardware` 和 `save_pro7_hardware`](new-projects.md#从另一工程移植硬件配置) 从同版本、同布局的常规 FP-XH 工程移植参数，保留目标应用和本机连接配置。来源可以是另一套程序。配置组涵盖输入、运动、串口、以太网、运行参数。跨机型需要显式 `change_model=true`。EtherNet/IP 只支持已核对的无子对象布局整块替换。

`get_plc_configuration.input_assignments` 按 X0 至 X7 列出高速计数、脉冲捕捉、中断、输入时间常数对应的字段 ID 和原值。`complete` 标明四类记录是否齐全。`conflict` 提示计数、捕捉、中断中有两种或以上非默认分配。`210..217` 为脉冲捕捉，`240..247` 为输入中断，可按 `editable` 在 `#0` 和 `#1` 间修改。按批次最终值判定冲突，可以同时撤销捕捉并改为中断。FP0H 与 FP0R 的计数器可能复用多个输入，有非默认计数器分配时不能再通过此工具启用捕捉和中断。此检查同时用于 `inputs` 整组移植。FP-XH 的系统字段 `172` 至 `179` 只允许在已识别的原值 `#0` 和 `#1` 之间修改。启动专用计数模式、分配复位输入或复用原点信号时，应另查具体机型的端子分配。此检查没有覆盖所有复用冲突。

### 免模板另存

FP0R 16k 可与下列两组 FP-XH 在已核对的 730 字节布局间[双向换型](new-projects.md#fp-xh-与-fp0r16-跨系列换型)。指定完整机型名。跨系列副本的 PLC 硬件设置、站号与保持区采用目标默认值。查看 `retention_impact_counts`、非默认字段及阻断原因后再决定是否另存。

v0.20.0 支持 `FP-XH 32k C40ET,C60ET` 和 `FP-XH 32k C30T/P,C40T,C60T/P` 之间的双向转换。仅适用于已核对的 726 或 730 字节机型记录、148 个公共系统字段以及已识别的专属字段布局。ET 源工程的 EtherNet/IP 对象必须为空。其他布局可继续检查同一应用的模板。

1. 打开源 `.pro`，结束当前草稿。不传模板，调用 `inspect_plc_migration({})`。也可以传 `target_model` 指定目标机型全名。查看 `from_plc`、`to_plc`、`can_save` 与 `blockers`。
2. 核对 `affected_fields` 全部 136 个字段，重点看 `non_default_fields` 列出的非默认配置。ET 转 T 移除专属字段和空的 EtherNet/IP 对象。T 转 ET 新建空对象并填入默认值。**原有自定义 IP 等设置不会通过往返转换恢复。** 保留原始 ET 工程。
3. 确认后调用 `save_plc_migration`，传 `name`、预检返回的 `plan_sha256` 和 `target_model`（取 `to_plc`）。直接生成新副本，不使用模板流程的 `stage_plc_migration`。
4. 重新打开新副本，核对目标机型、系统字段和 I/O 分配，逐项复核机型相关指令并在 Pro7 全编译。原编译缓存不能证明目标机型可用。

### 使用同一应用的模板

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

免模板预检未通过且没有兼容模板时，请在 Pro7 离线模式下完成 PLC 类型转换和编译选项适配。直接替换文件头型号会遗漏机型相关的系统配置。不同整机仅可比较，不能当作彼此的通用迁移模板。

## 保存与验证

- 先用 `compare_plc_configuration` 核对变更，再运行 `validate_project` 和 `preview_changes`。预览较长时按 `next_offset` 继续阅读。
- 调用 `save_project` 时传入新副本名及最新的 `diff_sha256`。服务在新目录回读副本、确认程序对象和配置变更，并生成 `review.json`。
- 系统记录变长时先检查压缩空间。已验证的目录可以迁移记录、更新索引并按需扩容。预览和保存结果的 `moved_system_rows` 列出涉及的字段、行号与前后记录容量。索引不完整时不得依赖扩容。
- 读取时可查看 `compressed_bytes` 和 `capacity_bytes`。`shared_record=true` 表示这些参数存放在同一条记录中，不能将它们的剩余空间加总。即使文本长度相同，压缩后也可能多占字节。
- 先对保存路径执行 `verify_saved_project`，再在 Pro7 打开副本，逐项核对连接参数、系统寄存器、保持范围、任务和硬件型号，执行“编译全部”。保存关闭后可再次复核。`changed_settings` 为发生变化的字段键，`changed_blocks` 为原生块编号。块变化可能包含 Pro7 维护的其他元数据。
- Pro7 清单版本号为 2。旧版清单仍可读取，缺少配置快照时 `same_configuration` 等字段返回 `null`。当 PLC 类型块只有时间字段变化，`type_block_time_only` 为真，严格比对仍报告该块发生了变化。此标志只说明类型块，其他字段和块需单独检查。

## 本版的验证范围

0.18.0 在 Pro7 7.7.5.0 中验证了 ET 用户连接 1 和 9 的离线配置。未声明对应 GVL 的反例将接收区放在 DT21000 和 DT22000，容量分别为 200 和 30 字。全编译为 73 步、0 错误、4 条警告，分别涉及两处未匹配的全局变量和两处编译器保留区重叠。

第二份样本保留 200 字和 30 字容量，接收区改为 DT100 至 DT299 和 DT300 至 DT329，并在 GVL 声明两个相应长度的 WORD 数组。全编译为 73 步、0 错误、0 警告。复读时两个变量的名称、地址、类型和长度保持一致。两份工程保存后的 284 条系统记录均与各自输入一致。未经联机通信测试。

自动化测试使用合成数据，覆盖配置解析、两端隔离、过期摘要、索引异常、空间不足、保持区镜像、模板迁移、撤销、保存和复核。除合成工程回归外，已在 Pro7 7.7.5.0 中用 `Mixed.pro` 的副本创建 C30T/P、C40T、C60T/P 模板，换型时选择保持当前设置。MCP 将带 ST 改动的 C40ET/C60ET 应用迁入该模板，复编为 35 步、0 错误、3 条原有直接地址警告。复读保留目标的 148 个系统字段和源程序改动。

在 `Mixed.pro` 的 730 字节类型记录上，已同时修改 COM1 站号为 12、模式为 Modbus RTU、波特率为 57600、IPv4 地址为 `192.168.1.19`，以及 WR 和 DT 保持起点为 503 和 32400。系统记录原槽不足时可在已核验的连续记录和预留空间内迁移。Pro7 7.7.5.0 离线全编译为 0 错误、3 条原工程直接地址警告，保存后六个值和保持区镜像一致。以上均为测试值，未连接 PLC。

早期四份实际工程覆盖两种 726 字节 FP-XH 布局。离线回读测试遍历四个串口和八档速率，共 128 组，分组搭配两种协议和一位、两位站号。另在 Pro7 的 C30T 系列副本中手工修改三处速率、两处协议，与 MCP 从相同起点生成的副本对照。148 条系统记录、对应行指针及首个空闲索引页一致。该对照仅覆盖这五处改动。站号和 ET 型号经过文件级测试。该批早期样本未在 IDE 中编译修改后的工程，未连接 PLC。
