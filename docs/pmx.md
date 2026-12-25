# FP-XH 的 PMX 定位参数与 F385 写入复核

FPWIN-MCP 0.14.0 支持在 Pro7 7.7.4 / 7.7.5 已识别的 [FP-XH 工程布局](plc-configuration.md#支持的记录布局) 中读取 PMX 定位初值、比较差异并修改副本。即使工程里的初值已经改变，程序也可能通过 [F385_Positioning_WriteData](https://infohub.industry.panasonic.eu/data/fpwin/en/topics/t-0000018942.html) 再次写入同一位置。

## 先查程序会写哪些字段

1. 在 `open_project` 中打开离线工程。执行 `get_pmx_runtime_writes` 查看 F385 调用。此项支持 `.pro`、`.asc` 和标准库 ZIP。
2. 对 ST 调用，按 `pou` 和 `line` 回到程序本体，核对 `channel_expression`、`area`、`source_expression`、`count_expression`、`offset_expression`。字数和偏移均按 16 位字计算。
3. 若参数使用 `Adr_Of_Var`、`Size_Of_Var` 和可识别的 DUT，查看 `source_fields` 中的成员名、字偏移和 PMX 字段。只有起始字和宽度都符合时才列出映射。无法推断的字数、通道或偏移为 `null`。
4. 对 LD 调用，按 `network` 调用 `get_ladder_network` 检查连接。工具只报告指令所在的网络，不推断连线值。

例如，某个 ST 调用将 9 个字写到 `TABLE_DATA`，偏移为 `(idx - 1) * 10`。每张表占 10 个字，前 9 个字是参数，最后 1 个字预留。工具会保留 `table_expression=idx`。只有结合调用条件和实际表号才能判断本次运行会改哪张表。写入 `AXIS_INFORMATION` 的调用单独列出，不计入轴设定或定位表的覆盖提示。

静态扫描只识别直接调用和 LD 功能块标记。没有匹配项时仍应核对外部库、其他写入来源和实际执行条件。此功能不读取 PLC 内存。

## 读取工程初值

| 工具 | 参数示例 | 核对内容 |
| --- | --- | --- |
| `get_plc_configuration` | `{}` | 机型、`pmx`、`pmx_issue` 和 `problems` |
| `get_pmx_configuration` | `{"channel":0}` | 通道、重复次数、插补组、脉冲输出方式、轴设定和相关系统字段。省略通道时读取 CH0 至 CH5 |
| `get_pmx_table` | `{"channel":0,"table":1}` | 位置指定方式、控制模式和表参数。省略表号时读取第 1 至 20 张表 |

`enabled` 表示 PMX 公共区中的通道启用位。请另外核对 `pulse_system_fields` 中脉冲输出模式和通道分配的原始值。`editable` 反映当前会话和通道是否允许编辑。`schema` 列出各字段的单位、相对字偏移、宽度、支持的写入范围。未启用的通道、插补轴组及含未知设置位的布局只允许读取。

## 修改副本

下表的范围来自[松下 FP-XH 定位手册第 11.3 节](https://industry.panasonic.eu/storage/custom-upload/Factory%20%26%20Automation/PLC/Manuals/mn_fpxh_user_positioning_pwm_hsc_pid_en.pdf#page=188)。实际参数应根据设备规格和工艺选取。示例仅供离线测试。

| 位置 | 可暂存字段 | 整数范围 |
| --- | --- | --- |
| 轴 | `startup_speed`、`home_target_speed`、`home_creep_speed`、`jog_speed`、`j_point_speed` | 1 至 100000 pps |
| 轴 | `home_accel_ms`、`home_decel_ms` | 1 至 10000 ms |
| 轴 | `jog_accel_ms`、`jog_decel_ms` | 0 至 10000 ms |
| 轴 | `home_coordinate` | −1073741824 至 1073741823 脉冲 |
| 表 | `accel_ms`、`decel_ms` | 1 至 10000 ms |
| 表 | `target_speed` | 1 至 100000 pps |
| 表 | `movement` | −1073741824 至 1073741823 脉冲。增量模式为移动量，绝对模式为目标位置 |
| 表 | `dwell_ms` | 0 至 32767 ms |

脉冲控制代码、回原方向和方式、偏差计数器清除时间、急停和限位减速、位置模式及控制模式保持只读。

向 `set_pmx_axis` 传入一组轴参数。

```json
{"channel":0,"changes":{"jog_speed":1234},"expected_sha256":"<读取配置得到的 config_sha256>"}
```

继续使用上一步返回的最新 `config_sha256` 调用 `set_pmx_table`。请使用 JSON 整数。

```json
{"channel":0,"table":1,"changes":{"movement":-200,"dwell_ms":50},"expected_sha256":"<暂存后返回的 config_sha256>"}
```

1. 调用 `compare_plc_configuration` 核实前后值和单位。调用 `preview_changes` 查看 `pmx_runtime.possible_overrides`，重点核对可能覆盖本次改动的程序和成员。预览最多列出 20 处，全部调用可用 `get_pmx_runtime_writes` 分页查看。
2. 用 `save_project` 传入新名称和预览中的 `diff_sha256`。需要放弃整份草稿时调用 `discard_changes`。工具不会向 PLC 写入。
3. 用 [Configurator PMX](https://infohub.industry.panasonic.eu/data/fpwin/en/topics/t-0000018931.html) 打开副本，核对机型、通道、目标表和单位，并在 Pro7 编译全部。关闭副本后用 `verify_saved_project` 核对 `changed_pmx_fields`、`changed_blocks` 和 `same_configuration`。旧清单缺少 PMX 快照时，字段列表为 `null`。

## 验证范围

松下手册说明了定位内存的组织。工程文件中的压缩记录和分区是从本地样本核对得到的。解析器检查机型、PMX 名称、记录类型、3486 字节长度、文件头和三个分区。每通道只解释前 20 张定位表，剩余空间保持原样。更新后的压缩数据必须能放回原记录。容量不足时保留之前的草稿。

四份实际工程共读取 480 张表。每份副本分别改动 5 个字段，覆盖有符号坐标、跨字速度与第 20 张表。独立计算偏移和预期字节，确认解压后只有指定字段变化，记录外字节及五份输入文件摘要保持一致。另在四份工程的内存副本上逐项核对 15 个可写字段的上限和下限，共 120 组。统一标准库 ZIP 仅参加 F385 静态检查。

Pro7 7.7.5.0 的 `Mixed.pro` 在首次打开 Configurator PMX 时预选 CH0，文件中的通道掩码仍为 0。用配置器在独立副本中保存 CH0 后，掩码变为 1，系统字段 454 从 `#0` 变为 `#1`。工具依据磁盘记录判定是否启用，未启用时不会自动修改通道分配。

在该副本中用 MCP 修改轴启动速度以及第 1 张表的加速、减速、目标速度和移动量。离线全编译 35 步、0 错误、3 条原有直接地址警告，重读的 3486 字节 PMX 区与提交给编译器的内容逐字节相同。未向 PLC 传输配置或测试轴动作。

v0.7.0 另用一份修改 ST 注释和两项 PMX 初值的临时副本完成了[本机 Pro7 离线重建](pro7-automation.md)，0 错误、0 警告，回读配置一致。不能据此推断其他机型、其他参数组合或设备运行结果。转换稿中的 `F385_POS_WRITE_DATA` 仅按网络列出调用点。
