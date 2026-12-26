# FP-XH 的 PMX 定位参数与 F385 写入复核

FPWIN-MCP 0.18.0 支持在 Pro7 7.7.4 / 7.7.5 已识别的 [FP-XH 工程布局](plc-configuration.md#支持的记录布局) 中读取 PMX 定位初值、比较差异并修改副本。即使工程里的初值已经改变，程序也可能通过 [F385_Positioning_WriteData](https://infohub.industry.panasonic.eu/data/fpwin/en/topics/t-0000018942.html) 再次写入同一位置。

## 先查程序会写哪些字段

1. 在 `open_project` 中打开离线工程。执行 `get_pmx_runtime_writes` 查看 F385 调用。此项支持 `.pro`、`.asc` 和标准库 ZIP。
2. 对 ST 调用，按 `pou` 和 `line` 回到程序本体，核对 `channel_expression`、`area`、`source_expression`、`count_expression`、`offset_expression`。字数和偏移均按 16 位字计算。
3. 若参数使用 `Adr_Of_Var`、`Size_Of_Var` 和可识别的 DUT，查看 `source_fields` 中的成员名、字偏移和 PMX 字段。只有起始字和宽度都符合时才列出映射。无法推断的字数、通道或偏移为 `null`。
4. 对 LD 调用，按 `network` 调用 `get_ladder_network` 检查连接。工具只报告指令所在的网络，不推断连线值。

例如，某个 ST 调用将 9 个字写到 `TABLE_DATA`，偏移为 `(idx - 1) * 10`。每张表占 10 个字，前 9 个字是参数，最后 1 个字预留。工具会保留 `table_expression=idx`。只有结合调用条件和实际表号才能判断本次运行会改哪张表。写入 `AXIS_INFORMATION` 的调用单独列出，不计入轴设定或定位表的覆盖提示。

对于 `COMMON_DATA` 公共区，第 0 字为通道掩码，第 1 至 6 字依次为 CH0 至 CH5 的重复次数。复核重复次数时按公共区字偏移匹配，调用里的通道参数不参与筛选。例如写第 6 字时应检查 CH5。写 `AXIS_SETTING` 第 0 字的 F385 调用会覆盖整个控制字，即使此次草稿只修改了其中一个逻辑位。

扫描还识别 `F385_Positioning_WriteData_Backup`。第六个操作数 `backup_expression` 是持久化请求，`backup_requested` 对 TRUE、FALSE、1、0 返回布尔值，其他表达式返回 `null`。即使关闭备份，指令仍会写定位内存。请按本机帮助主题 `t-0000034693` 核对写入条件和持久化频率。

静态扫描只识别直接调用和 LD、FBD 功能块标记。没有匹配项时仍应核对外部库、其他写入来源和实际执行条件。此功能不读取 PLC 内存。

## 读取工程初值

| 工具 | 参数示例 | 核对内容 |
| --- | --- | --- |
| `get_plc_configuration` | `{}` | 机型、`pmx`、`pmx_issue` 和 `problems` |
| `get_pmx_configuration` | `{"channel":0}` | 通道、重复次数、插补组、脉冲输出方式、轴设定和相关系统字段。省略通道时读取 CH0 至 CH5 |
| `get_pmx_table` | `{"channel":0,"table":1}` | 位置指定方式、控制模式和表参数。省略表号时读取第 1 至 20 张表 |

`enabled` 表示 PMX 公共区中的通道启用位。请另外核对 `pulse_system_fields` 中脉冲输出模式和通道分配的原始值。`editable` 反映当前会话和通道是否允许编辑。`schema` 列出各字段的单位、相对字偏移、宽度、支持的写入范围。未启用的通道、插补轴组及含未知设置位的布局只允许读取。

## 通道分配

先用 `inspect_pmx_channels` 传 `{"changes":{"0":true}}`。核对 `before_mask`、`after_mask`、`changes` 中的通道号和系统字段。用 `save_pmx_channels` 传原参数、`plan_sha256` 和新副本名。重新打开副本，再核对 `pulse_system_fields` 和 `channels`。关闭通道用 `false`，轴和表参数保留。

支持 `{"changes":{"0":true,"1":true},"interpolation":{"0+1":true}}` 同时启用两轴并分配插补组。可选 `0+1`、`2+3` 和 `4+5`。只改插补时可传 `changes={}`。停用组内任一通道前应先解组，也可在同一计划里完成。要求脉冲输出模式 `622` 为 `#1`，六个通道分配与 PMX 掩码一致。

**CH4、CH5 和第三组插补要求支持六轴的 CPU。** `requires_six_axes` 为真时须核对实物铭牌和端子。松下 WUMC-FPXHPOS-02 第 1.1.2、11.2.1 节列出 C60T 的六轴分配，C30T 和 C40T 仅有四轴。工程组名同时包含多个型号。ET 型号应另查对应的 CPU 手册。

启用插补或移植带插补组的 `motion` 时，工具检查两轴原点坐标与各 20 张表的移动量均在 −8388608 至 8388607 脉冲以内。低编号轴决定控制模式，仅支持 E、P、C。读表时，`pattern` 保留本轴记录的模式，`pattern_channel` 和 `effective_pattern` 标明实际采用的轴与模式。插补速度方式 `interpolation_speed_mode` 的 `composite` 表示合成速度，`long_axis` 表示长轴速度。单项编辑仍限已启用的独立轴。配置前须核对实际端子、方向、限位和程序的运行时覆盖。

## 修改副本

下表的范围来自[松下 FP-XH 定位手册第 11.3 节](https://industry.panasonic.eu/storage/custom-upload/Factory%20%26%20Automation/PLC/Manuals/mn_fpxh_user_positioning_pwm_hsc_pid_en.pdf#page=188)。实际参数应根据设备规格和工艺选取。示例仅供离线测试。

| 位置 | 可暂存字段 | 整数范围 |
| --- | --- | --- |
| 轴 | `pulse_output_mode` | 0 为 Pulse/Sign，1 为 CW/CCW |
| 轴 | `positive_rotation` | 0 为正向 CW，1 为正向 CCW |
| 轴 | `home_nc`、`near_home_nc`、`limit_plus_nc`、`limit_minus_nc` | 依次表示原点、近原点、正限位、负限位。0 为常开 NO，1 为常闭 NC |
| 公共区，按通道编辑 | `repeat_count` | 0、1 不重复，2 至 254 重复指定次数，**255 无限重复，直至停止** |
| 轴 | `startup_speed`、`home_target_speed`、`home_creep_speed`、`jog_speed`、`j_point_speed` | 1 至 100000 pps |
| 轴 | `home_accel_ms`、`home_decel_ms` | 1 至 10000 ms |
| 轴 | `jog_accel_ms`、`jog_decel_ms` | 0 至 10000 ms |
| 轴 | `home_coordinate` | −1073741824 至 1073741823 脉冲 |
| 表 | `accel_ms`、`decel_ms` | 1 至 10000 ms |
| 表 | `target_speed` | 1 至 100000 pps |
| 表 | `movement` | −1073741824 至 1073741823 脉冲。增量模式为移动量，绝对模式为目标位置 |
| 表 | `dwell_ms` | 0 至 32767 ms |
| 轴 | `home_method`、`home_direction` | 回原方式允许 0、1、2、5、6、255。方向 0 为递减，1 为递增 |
| 轴 | `counter_clear_ms` | 0 至 100 ms，0 表示无清除信号 |
| 轴 | `emergency_decel_ms`、`limit_decel_ms` | 0 至 10000 ms |
| 表 | `position_mode`、`control_pattern` | 位置 0 增量或 1 绝对。模式 0、1、2、3 对应 E、P、C、J |

脉冲控制字 `control_code` 整字只读。前六个命名位可以通过 `set_pmx_axis` 独立编辑，未选位及保留位保持原值。`schema` 给出 `bit` 和 `value_map`。重复次数字段的 `area` 为 `COMMON_DATA`，实际字偏移为 `word + channel`。读取结果的 `repeat_mode` 为 `off`、`finite` 或 `infinite`，`infinite_repeat_channels` 列出已启用且设置为无限重复的通道。见松下 WUMC-FPXHPOS-02 第 4.2.2、4.2.3、11.3.2 至 11.3.5 节和[松下定位手册第 11.3 节](https://mediap.industry.panasonic.eu/assets/custom-upload/Factory%20%26%20Automation/PLC/Manuals/mn_fpxh_user_positioning_pwm_hsc_pidsx_en.pdf#page=187)。实际轴运动须另行验证。

向 `set_pmx_axis` 传入一组轴参数。

```json
{"channel":0,"changes":{"jog_speed":1234,"pulse_output_mode":1,"repeat_count":3},"expected_sha256":"<读取配置得到的 config_sha256>"}
```

继续使用上一步返回的最新 `config_sha256` 调用 `set_pmx_table`。请使用 JSON 整数。

```json
{"channel":0,"table":1,"changes":{"movement":-200,"dwell_ms":50},"expected_sha256":"<暂存后返回的 config_sha256>"}
```

1. 调用 `compare_plc_configuration` 核实前后值和单位。调用 `preview_changes` 查看 `pmx_runtime.possible_overrides`，重点核对可能覆盖本次改动的程序和成员。预览最多列出 20 处，全部调用可用 `get_pmx_runtime_writes` 分页查看。
2. 用 `save_project` 传入新名称和预览中的 `diff_sha256`。需要放弃整份草稿时调用 `discard_changes`。工具不会向 PLC 写入。
3. 用 [Configurator PMX](https://infohub.industry.panasonic.eu/data/fpwin/en/topics/t-0000018931.html) 打开副本，核对机型、通道、目标表和单位，并在 Pro7 编译全部。关闭副本后用 `verify_saved_project` 核对 `changed_pmx_fields`、`changed_blocks` 和 `same_configuration`。旧清单缺少 PMX 快照时，字段列表为 `null`。

## 验证范围

0.18.0 的两份合成工程均在 Pro7 7.7.5.0 离线全编译，分别为 73 步、0 错误、0 警告，保存后配置一致。T 组样本启用 CH0 和 CH4+5 插补，CH0 控制字为 63、重复次数为 3。ET 组样本启用 CH1 和 CH2+3 插补，CH1 控制字为 21、重复次数为 8。两例未执行轴动作。版本 2 的保存清单继续按 `CHn.axis.control_code` 和 `repeat_counts` 核对字值，草稿预览按编辑字段显示。

松下手册说明了定位内存的组织。工程文件中的压缩记录和分区是从本地样本核对得到的。解析器检查机型、PMX 名称、记录类型、3486 字节长度、文件头和三个分区。每通道只解释前 20 张定位表，剩余空间保持原样。已识别目录可将变长的 PMX 块写入预留空间或扩容，并回读整个定位块。索引或容量不足时保留之前的草稿。

四份实际工程共读取 480 张表。每份副本分别改动 5 个字段，覆盖有符号坐标、跨字速度与第 20 张表。独立计算偏移和预期字节，确认解压后只有指定字段变化，记录外字节及五份输入文件摘要保持一致。另在四份工程的内存副本上逐项核对 15 个可写字段的上限和下限，共 120 组。统一标准库 ZIP 仅参加 F385 静态检查。

Pro7 7.7.5.0 的 `Mixed.pro` 在首次打开 Configurator PMX 时预选 CH0，文件中的通道掩码仍为 0。用配置器在独立副本中保存 CH0 后，掩码变为 1，系统字段 454 从 `#0` 变为 `#1`。工具依据磁盘记录判定是否启用，未启用时不会自动修改通道分配。

在该副本中用 MCP 修改轴启动速度以及第 1 张表的加速、减速、目标速度和移动量。离线全编译 35 步、0 错误、3 条原有直接地址警告，重读的 3486 字节 PMX 区与提交给编译器的内容逐字节相同。未向 PLC 传输配置或测试轴动作。

v0.7.0 另用一份修改 ST 注释和两项 PMX 初值的临时副本完成了[本机 Pro7 离线重建](pro7-automation.md)，0 错误、0 警告，回读配置一致。不能据此推断其他机型、其他参数组合或设备运行结果。转换稿中的 `F385_POS_WRITE_DATA` 仅按网络列出调用点。
