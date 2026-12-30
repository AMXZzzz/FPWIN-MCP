# FP0R 轴控制字与离线估算

同一控制字 `16#10000010` 在 **F172 的 0 型 JOG 表** 中指定反转，在 **F171 的 0 型梯形定位表** 中指定绝对位置。两者都选双脉冲输出。先核对指令名和 DUT，再解释方向。下列五个工具均可在只读工程服务中使用，不会发送 PLC 报文。

## 控制字

```json
{"instruction":"F172","control_code":"16#10000010","channel":2}
```

把上面参数传给 `decode_motion_control`，即可查看完整控制字、二进制值、八个十六进制数字的位范围与含义。这个例子会得到 `mode=reverse` 和 `reverse_pulse=Y5`。`channel` 指定通道，默认 0。支持无符号 DWORD 数值或带 `16#`、`DWORD#16#`、`0x`、`H` 前缀的字符串。

| 从右起编号 | 二进制位 | 取值与含义 |
|---|---|---|
| 7、6、5 | 31..20 | 本工具支持的 F171 梯形定位和 F172 JOG 固定为 `100` |
| 4 | 19..16 | 0 或 1，选择运动类型 |
| 3 | 15..12 | F171 原生表的主程序 0、中断程序 1。F172 固定 0 |
| 2 | 11..8 | 0 输出脉冲，1 仅计算 |
| 1 | 7..4 | F172 0 型为 0 正转、1 反转。F171 两种类型和 F172 1 型为 0 相对、1 绝对 |
| 0 | 3..0 | 0 双脉冲 CW/CCW，1 脉冲加方向且正向 OFF，2 脉冲加方向且正向 ON |

`encode_motion_control` 可从选项生成控制字。`mode` 允许 `forward` / `reverse` 或 `relative` / `absolute`，取决于上表。`output` 依次为 `cw_ccw`、`forward_off`、`forward_on`。

```json
{"instruction":"F172","motion_type":0,"mode":"reverse","output":"forward_off","channel":0}
```

结果为 `16#10000011`。在 Pro7 的对应 DUT 中，编译器会补充控制方式的附加位。工具也给出 `pro7_low_digits=16#011`。只传低三位解码时需同时给出 `motion_type`。原生 F171 中断格式无法仅凭低三位复原，此时不提供简写。

F171 还有一种先点动、再由外部条件触发定位的表。为它显式指定 `variant="jog_positioning"` 并传入完整的 `H10100000` 或 `H10110000` 等控制字。这个变体仅支持主程序、相对位移、0/1/2 输出方式的编解码。目标为零的 4/5/6 特殊方向模式及触发切换时序不在当前离线估算范围内。

## 查看工程

- `inspect_axis_configuration` 在未打开文件时列出 CH0..3 的参考地址。打开已识别的 FP0R `.pro` 后，另附工程中脉冲通道的原始字段和值。字段编号 `system:454` 至 `system:457` 属于工程结构。硬件端另需核对系统寄存器 402、晶体管输出和端子复用。C16 的 Y6、Y7 还可用于偏差计数器清零。
- `analyze_axis_logic` 可传 `pou`、`offset` 和 `limit`。在 ST 与内嵌 ST 中定位指令调用、参数赋值和反馈变量。仅解码已识别的局部 DUT 字面量。LD 图形调用只标记所在网络。条件分支、别名、预处理和运行时表达式需要结合源码判断。
- `control_monitor` 是通道控制监视字。请将它与指令参数表里的 `dwControlCode` 区分开。通道反馈也不能单独证明机械轴的物理运动方向。

## 估算一次启动

将以下参数传给 `simulate_axis_motion`，时间以启动时刻为零点，坐标单位为脉冲。

```json
{"instruction":"F171","control_code":"16#10000010","times_ms":[0,100,200,300],"initial_hz":1000,"target_hz":3000,"acceleration_ms":100,"deceleration_ms":100,"start_position":0,"target_value":-700}
```

示例的理想坐标依次为 0、−200、−500、−700。F171 0 型按目标速度计算斜率。F171 1 型和 F172 按 FP0R 硬件手册第 8.4.17 节的 50 kHz 参考速度计算。距离不足会缩短加减速段。F172 0 型可用 `stop_ms` 指定松开时间，省略时持续点动。其他类型需指定 `target_value`。

这是连续线性估算。`planned_position` 为计划坐标，`position` 在仅计算模式下维持起始值。未模拟硬件 30 级速度表、起止速度修正、扫描延迟、外部停止和机械反馈。不得将估算用作制动距离或设备安全判据。

依据 [Panasonic FP0R 用户手册第 8 章](https://mediap.industry.panasonic.eu/assets/download-files/import/mn_fp0r_hardware_pid_en.pdf) 和 Control FPWIN Pro 7 离线帮助中的 [F171 梯形定位 DUT](https://infohub.industry.panasonic.eu/data/fpwin/en/topics/t-0000014778.html)、[F172 JOG DUT](https://infohub.industry.panasonic.eu/data/fpwin/ja/topics/t-0000014782.html) 及系统变量表。

## 独立 MEWTOCOL 服务的轴状态采样

`monitor_axis_status` 只在[独立通信服务](mewtocol.md)启动时指定 `--axis-family` 和 `--cpu` 后注册。机型由配置指定，CPU 应答仅核对前后一致性。以下为 FP-XH 内存仿真示例，不访问硬件。

```powershell
python -m fpwin_mcp.mewtocol --simulate --cpu --axis-family FP-XH --read-dt 100:101 --contacts R1 X1
```

```json
{"position_dt":100,"busy":"R1","fault":"X1","samples":3,"interval_ms":200}
```

- FP-XH 需先从工程确认 F384 把位置复制到哪一对普通 DT。传入低字编号 `position_dt`，两个字都必须在 `--read-dt` 范围内。示例地址只用于仿真。工具不会执行 F384 或自行寻找镜像。
- FP0R 传 `channel` 0..3，对应经过值为 DDT90400、DDT90410、DDT90420、DDT90430。例如 CH2 要求 `--read-sd 90420:90421`。若已授权 `--contacts R9122`，工具会同时读取该通道的脉冲输出标志。未授权时 `busy_sampled=false` 表示没有采样该点。
- `busy`、`fault`、`done` 均为可选的原始触点。所有显式指定的触点均须在 `--contacts` 中。FP0R 的 `busy` 只接受对应通道标志。读到的位值需结合接线极性和程序解释。
- `samples` 范围 1..20，`interval_ms` 范围 100..5000，总间隔不超过 10 秒。位置和触点分帧读取，时间戳为本轮采样的相对毫秒。位置按低字在前的 DINT 合并。相邻读数差的绝对值达到 2³¹ 时，`counter_change=ambiguous_jump` 且 `delta=null`。一般变化也可能来自清零或镜像更新，不能据此判定机械方向。
