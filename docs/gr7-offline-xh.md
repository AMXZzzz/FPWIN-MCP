# FP-XH 离线扫描与串口事件

适用于 FPWIN-MCP v0.26.0。先用客户端的工具列表确认参数。默认 `strict` 保留对未知时序、外部通讯和未确定操作数的检查。全部操作都在内存里进行，不连接 PLC 或串口。

## 检查当前工程

打开本地 FP-XH 工程副本后，先用 `trace_gr7_program` 传入 `{"view":"blockers"}`。然后用同一工具比较启用模型后的缺口。

```json
{
  "view": "blockers",
  "offline_model": "fp_xh",
  "zero_timer_mode": "immediate"
}
```

`total` 是静态检查发现的指令和操作数缺口。`modeled` 统计采用模型的位置，`assumptions` 列出当前模型的约定。即使缺口为零，整机仍可能缺少输入、外部设备、定时器或跨块控制条件。用 `view="coverage"` 找程序入口，再用 `view="requirements"` 查初值、边沿键、串口缓冲区和初始状态。

- 传 `programs=["#1"]` 与 `network_range=[2,4]` 隔离运行同一程序块的第 2 至 4 网。网号从 1 起，两端均包含。此模式只执行区间内的普通网络，调用者需提供外部输入。区间内禁止步进、跳转、调用、MC 等结构。保留原网号和边沿键。
- 整段子程序请改用 `subroutine`，不能和 `network_range` 同传。启用 FP-XH 模型后，隔离子程序循环内的 DF 和边沿触点按每次访问更新历史。同一定时器在一次扫描内只在第一次访问时消耗时间，后续访问仍响应复位。重复访问的事件标明 `repeated_visit`。这是离线时序假设。
- `zero_timer_mode` 单独选择。`immediate` 假设 TMX K0 使能当扫接通，`next_scan` 假设下一扫仍使能才接通。用 `view="compare_k0"` 加 `points` 同时比较两种假设，此时省略 `zero_timer_mode`。结果只针对给定的扫描输入和初值。

## 对比多个时序假设

[v0.26.0](v026.md#离线仿真) 的 `analyze_gr7_timing` 可将 `timing_profiles` 与 `starts` 组合，一次最多 16 例。每个方案单独设置 `elapsed_ms` 或 `zero_timer_mode`。`observed` 每扫给出实际观察到的点，漏采的扫描传 `{}`。输出 `matching_cases` 列出与所有已知观测一致的组合。`profile_sensitive_points` 只比较相同起点的不同方案，`pulse_sensitive_points` 只比较同一方案的不同起点。若存在多个匹配项，当前观测不足以区分它们。

## 串口与收发完成位

| 端口 | 接收完成 | 发送就绪 | 接收起始地址与容量的系统寄存器 |
| --- | --- | --- | --- |
| COM0 | R9132、R903E | R9133、R903F | 420、421 |
| COM1 | R913A、R9038 | R913B、R9039 | 416、417 |
| COM2 | R9142、R9048 | R9143、R9049 | 418、419 |
| COM3 | R914A | R914B | 422、423 |

同一格的两个地址共用状态。它们是只读触点。通过 `serial_state` 指定各端口的 `rx_done` 和 `tx_ready`，省略时假设接收未完成、发送就绪。读取工程里的接收缓冲区配置，容量单位为字，含首字的字节数。模型假设端口用于通用通信，不验证实际串口接线和物理帧格式。

`serial_inputs` 的每一项对应一次扫描，在执行程序前生效。

- `rx_hex` 是外部送来的完整净荷，不含起始码与结束码。按低字节在前的顺序写入接收区，从第二个字开始。若最后只有一个字节，需提供该字原值以保留高字节。接收完成后，在 F159 重新开放接收之前拒绝新帧。
- 对已识别的 F159 COM0 至 COM3 指令，发送表首字记录字节数，数据从下一字开始。正长度记录请求加结束码，负长度记录不加，单次最多 2048 字节。`serial_events` 返回净荷和标志，不生成物理串口报文。长度为零只重新开放接收。执行后清空接收计数和接收完成标志，保留接收数据。H8000 切换用途不在此模型内。
- 开发版在 `serial_warnings` 提示实际参与模拟的端口与通用通信假设之间的差异。同一扫描两帧覆盖同一 DT 字会中止模拟，避免按输入顺序推断收包先后。
- 有发送请求后，发送就绪位关闭。只有外部传入 `tx_complete=true` 才会重新就绪。没有自动应答。连续发送、接收区溢出和缺少数据会明确报错。

以下请求可直接交给 `trace_gr7_program`，无需原生工程。本例模拟 COM1 上一笔发送仍在进行，第二扫发送完成并收到两个字节。预期第二扫的 DT0 为 2，DT1 为 16961，两个接收完成位同时接通。

```json
{
  "spec": {
    "model": "FP_XH_T",
    "programs": [{
      "name": "Demo",
      "networks": [{"stages": ["X0"], "outputs": [{"coil": "R1"}]}]
    }]
  },
  "view": "watch",
  "offline_model": "fp_xh",
  "serial_state": {"1": {"tx_ready": false}},
  "serial_inputs": [{}, {"1": {"tx_complete": true, "rx_hex": "4142"}}],
  "scans": [{}, {}],
  "bit_values": {"X0": true},
  "dt_values": {"DT0": 0, "DT1": 0},
  "points": ["DT0", "DT1", "R9038", "R913A", "R913B"]
}
```

## 数据指令与续跑

- F11 直接 DT 区间超过 256 字时，使用紧凑的 `dt_ranges`，例如 `[{"start":"DT100","end":"DT500","value":0}]`。端点都包含。后续单字写入保存在 `final_dt`，续跑同时传回 `dt_ranges` 并把 `final_dt` 作为 `dt_values`。按点初值覆盖区间。未使能的长区间保留原值，未提供且没有写入的字仍为未知。变址 F11 和 F10 仍有 256 字限制。
- F30 目标为 IC 时，低字进入 IC，高字进入 ID。以末尾 ID 为目标时，仅在显式模型下写入 ID，完整乘积和未映射的高字分别见 `product`、`unmapped_high_word`。模型不会写入其他地址。
- F6 H22 在显式模型下假设从同一个 16 位源字取第 2、3、0 数位，保留目的字最高数位。该形式与 F30 ID 的硬件边界行为均未实测。
- 多次扫描可使用 `simulate_gr7_controller`。在 `load` 传入模型和初值，在 `step`、`run` 或 `debug` 传入事件。`debug` 预演不会提交状态。检查点仍要求工程支持完整导出与独立重建。直接续跑还需保留位、字、边沿、定时器、时钟、串口及相关步进和定位状态。
- 批量修改预检 `inspect_gr7_batch` 可传入同一组刺激对比点位。`inspect_gr7_program_body` 需要用 `name` 选择已打开工程的 PB 才有 FP-XH 的系统寄存器配置。

## 核对依据

[松下 FP-XH 编程手册](https://ramcoi.s3.us-east-2.amazonaws.com/Panasonic/FP-XH_programming_manual_a.pdf)的第 3.1、10.7、10.11、11.9、21.8、33.5 节说明定时器、数位传送、填充、乘法、通用通信和变址寄存器。串口标志可对照[松下 FP-XH 基本手册](https://industry.panasonic.eu/storage/download-files/import/mn_fpxh_user_basic_pid_en.pdf#page=223)。手册未确认的行为按文中假设处理。参见[合成测试](../tests/test_gr7_offline_model.py)。
