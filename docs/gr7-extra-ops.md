# GR7 离线验证 FP0R 脉冲指令与 FP-XH 定时、浮点运算和输出字

用 `simulate_gr7_controller` 可以先在内存里检查通道、方向、目标值和点动释放。运行示例不需要连接 PLC、安装 IDE 或准备工程文件。

从 v0.24.0 起，可按原网络号隔离执行、注入串口帧和比较 K0 时序。参见 [FP-XH 离线扫描与串口事件](gr7-offline-xh.md)。

## 核对跨 PB 重号与定时器触点

用 `open_project` 打开原生 `.fpx` 后，向 `get_gr7_program` 传入以下参数。读取完整文件仍需要已配置的文件后端。

```json
{
  "include_audit": true,
  "audit_timers": ["T0", "T300"],
  "audit_offset": 0,
  "audit_limit": 20
}
```

`definition_audit` 扫描所有明确启用的 PB。`audit_timers` 可省略，指定时另列最多 16 个直接地址的定义、触点及未执行图形。PB、网络和行列从 1 起，`step` 是从零起算的块内程序字偏移。问题列表和各地址的三类明细分别提供 `total` 和 `next_offset`，共用请求的分页参数，每页 1 至 100 条。

| 返回内容 | 核对方法 |
| --- | --- |
| `duplicate_groups` | TMX、TMY、TMR 共用定时器编号，OT 与 ALT 合查，SUB、LBL、SSTP 分别查重。重复组附最多 8 处位置。 |
| `timer_encoding_mismatch` | 对照图形、实际程序字和预期程序字。高编号 TMY 缺页时，仅在整条低编号指令可核对时返回 `unpaged_candidate`。 |
| `no_active_definition` | 有直接触点，但已识别的启用代码里找不到定义。复查停用 PB、零步图形、未识别区域和外部来源。 |
| `check_adjacent_timer` | 上一网只有一个末端定时器，工程中未找到它的直接触点，当前网却读了另一个编号。此项仅供人工复核。 |

新工程预览 `inspect_new_gr7_project`、暂存修改预览 `preview_changes` 和传输准备 `prepare_gr7_transfer` 也返回检查摘要。仅归档模式下检查结果为 `null`。`hold_for_review` 提示存在待复核项、启用状态不明的 PB 或未识别的程序段。即使没有提示，调用条件、间接寻址、运行时序和目标机型仍需单独核对。合成用例见 [跨块检查测试](../tests/test_gr7_audit.py)。

## 复现反向点动

先将下面的 JSON 作为 `simulate_gr7_controller` 的参数。示例使用 `FP0R16`，在第一个程序块的第一网用 X0 驱动 `F172 PLSH DT300, K0`。

```json
{
  "action": "load",
  "spec": {
    "model": "FP0R16",
    "programs": [{
      "name": "Lab",
      "networks": [{
        "stages": ["X0"],
        "outputs": [{"function": "F172", "operands": ["DT300", "K0"]}]
      }]
    }]
  },
  "bit_values": {"X0": true},
  "dt_values": {
    "DT300": 16, "DT301": 4096,
    "DT302": 1000, "DT303": 0,
    "DT304": 7000, "DT305": 0,
    "DT306": 100, "DT307": 0,
    "DT308": 100, "DT309": 0
  }
}
```

把 `load` 返回的 `state_sha256` 填到下面，再调用同一个工具。

```json
{
  "action": "run",
  "state_sha256": "<替换为 load 返回值>",
  "scans": [{}, {}, {"X0": false}]
}
```

用 `{"action":"trace"}` 回放。筛选 `mnemonic=F172` 后，三次扫描应依次显示 `jog`、`held`、`jog_stop`。第一次记录的 `control_code` 为 `16#10000010`，`mode=reverse`，通道 0，初速 1000 Hz，目标速度 7000 Hz。点动保持期间不会重复发起请求。

## 跨会话保留断点

以下操作都用 `simulate_gr7_controller`。控制器只接收和返回 JSON，文件由客户端保管。检查点含程序和数据表，建议保存在项目本地。

1. 运行至断点后传 `{"action":"checkpoint"}`。保存返回的整个 `checkpoint` 对象，包括其中的 `checkpoint_sha256`。
2. 新会话用 `action="validate"`，把保存的对象作为 `checkpoint` 传入。检查 `validated`、`checkpoint_cycles`、`checkpoint_elapsed_ms` 和 `breakpoint_hit`。此操作不改变当前控制器。
3. 传 `action="restore"` 和同一份 `checkpoint`。如果会话已经装载程序，再传当前会话的 `state_sha256`。调用成功后续跑使用本次返回的新状态摘要。
4. `trace` 可回放最后一批已执行扫描。`run` 从暂停后的下一扫描开始，传入剩余帧和所需的新断点条件。若要重测，`reset` 回到原始装载初值。

检查点保存首扫及累计时钟、边沿、定时器、步进和定位状态。恢复会在独立的虚拟控制器里重建程序、检查初值并重放最后一批扫描。只在结果吻合时替换当前状态。摘要能发现数据损坏，不能证明来源。仅支持能无损还原为 `spec` 的工程。规范化 JSON 正文上限为 2 MiB，检查点不含完整历史或实机程序备份。

## 相同的控制字可能有不同含义

| 指令及类型 | 控制字 | 请求含义 | 目标值 |
| --- | --- | --- | --- |
| F172 点动 0 型 | `16#10000000` | 正向 | 忽略 |
| F172 点动 0 型 | `16#10000010` | 反向 | 忽略 |
| F172 点动 1 型 | `16#10010010` | 绝对位置 | 必填 |
| F171 梯形 0 型 | `16#10000010` | 绝对位置 | 必填 |
| F171 梯形 1 型 | `16#10010000` | 相对位移 | 必填 |
| F171 JOG 定位 0 型 | `16#10100000` | 收到定位启动输入后按相对位移定位 | 必填 |
| F171 JOG 定位 1 型 | `16#10110000` | 定位启动后切换到第二目标速度 | 必填 |

标准表的六个双字按控制字、初速、目标速度、加速时间、减速时间、目标值排列。每个双字由低地址的低字和高地址的高字组成。`dt_values` 的每个值都是有符号 16 位整数。例如要把上例改为 F172 点动 1 型绝对位置，保留 DT300 为 16，将 DT301 改为 4097，增加 `DT310=19936` 和 `DT311=-1`，即目标值 −45600。选择绝对位置时，判断实际转向还需要起始坐标。

F171 JOG 定位 1 型在加速时间后插入第二目标速度和切换时间两个双字。表从 DT300 开始时，DT308、DT310、DT312、DT314 分别为第二目标速度、切换时间、减速时间和目标值的低字。请求事件 `jog_position` 的 `requires_start_input=true` 提醒调用方还需要定位启动输入。

## 检查 F173 PWM 请求

把第一网的输出改为 `{"function":"F173","operands":["DT100","K0"]}`，将 `dt_values` 替换为 `{"DT100":13,"DT101":500}`，仍使用同样的三次扫描。F173 PWMH 只读取两个单字，分别是频率码和千分制占空比。上述请求对应 1000 Hz、50%，回放依次出现 `pwm`、`held` 和 `pwm_stop`。

使能期间会逐次记录表内参数。离线模型只接受频率码 3 至 18 和占空比 0 至 999。遇到越界值会停止本批仿真，不模拟硬件的越界修正。通道对应的输出及忙标志仅作地址参考，不会在虚拟扫描中写入。

## 工程编辑和验证范围

- 合成和编辑支持直接 DT 表起址及 K0 至 K3 的常量通道。创建时用 `inspect_new_gr7_project` 预览。已有可编辑网络可用 `set_gr7_operand`，操作数 1 是表地址，操作数 2 是通道。写出完整文件仍遵循项目现有的 FPX 后端要求。
- `trace_gr7_program` 的 `position_sites` 视图列出网络、通道、DT 字段和可选的局部逻辑条件。`requirements` 静态列出 F171 最多 16 个、F172 最多 12 个候选字。运行时只有 F171 JOG 定位 1 型需要 16 字，F172 0 型只读前 10 字。前一网络已写入的参数会按本次扫描的实际值读取。
- `requests` 在上升沿解读主程序 F171 梯形、F171 JOG 定位和 F172 点动的 0、1 型。`calculate` 表示仅计算请求，松开时不会产生点动停止请求。再次装载快照请完整传回 `readback.image`，保留 `position_state.pulse_jogs`。
- 仅接受输出类型 0、1、2。暂未模拟定位启动输入、中断程序、途中变速、硬件互锁、脉冲输出或完成标志。静态表名描述当前支持的布局，扫描时会按实际控制字检查。FP0R 不使用 FP-XH 的 PM 区或 `linear` 模型。
- 本次验证覆盖合成 PB 的五步指令、程序字和图元回读、同类操作数修改、快照续跑及错误输入。尚未用原厂 IDE 验证这三条指令的合成文件，也未做实机动作验证。机型后缀、晶体管输出、通道和系统寄存器 402 需另外核对。

指令形式和步数依据 [FP0R Control Unit Command Manual 第 1.2、23.11 节和第 29 章](https://industry.panasonic.eu/storage/custom-upload/Factory%20%26%20Automation/PLC/Manuals/mn_fp0r_cpu_programming_pid_en.pdf#page=35)。参数及控制字参见 [FP0R User's Manual 第 8.4.7、8.4.9 至 8.4.13 和 8.5.2 节](https://industry.panasonic.eu/storage/download-files/import/mn_fp0r_hardware_pid_en.pdf)。回归示例见 [test_gr7_extra_ops.py](../tests/test_gr7_extra_ops.py)。

## 复现 FP-XH 跨网络串联定时器

用空闲的 `simulate_gr7_controller` 装载下面的合成程序。X0 使能 T300，T300 计满 3 秒才使能 T301。T301 再计 2 秒。

```json
{
  "action": "load",
  "spec": {
    "model": "FP_XH_T",
    "programs": [{
      "name": "Timing",
      "networks": [
        {"stages": ["X0"], "outputs": [{"mode": "TMY", "timer": "T300", "preset": "K3"}]},
        {"stages": ["T300"], "outputs": [{"mode": "TMY", "timer": "T301", "preset": "K2"}]}
      ]
    }]
  },
  "bit_values": {"X0": true}
}
```

填入本次装载返回的 `state_sha256` 后执行三次扫描。

```json
{
  "action": "run",
  "state_sha256": "<替换为 load 返回值>",
  "scans": [{}, {}, {}],
  "elapsed_ms": [3100, 1899, 1],
  "points": ["T300", "T301"]
}
```

| 累计虚拟时间 | T300 | T301 | T301 已计时 |
| --- | --- | --- | --- |
| 3100 ms | 通 | 断 | 100 ms |
| 4999 ms | 通 | 断 | 1999 ms |
| 5000 ms | 通 | 通 | 2000 ms |

用 `{"action":"trace"}` 查看第一扫描中 T301 的事件，`input_delay_ms` 为 3000，`delta_ms` 为 100。也可以把两级写在同一网，使用 `"stages": ["X0", {"mode": "TMY", "timer": "T300", "preset": "K3"}]`，并把 T301 放在该网的 `outputs`。末端并联输出共用左侧条件，某一支的定时器不会阻止其他输出接通。

### 如何解释时间与执行顺序

- 每个 `elapsed_ms` 值是本次扫描的虚拟时长。离线模型按程序顺序执行。若前面的定时器在本扫描中途完成，后面的常开触点、直接线圈和新激活的步进段只获得剩余时间。同一条件驱动多个并联支路，各支路可独立使用这段余量。
- 同一扫描里，后续 `SSTP` 可以接收 `NSTL` 的激活时间。已扫描过的目标段要到下一扫描才执行。排在定时器之前的触点读取上次的值。扫描结束仅保留累计计时和步进状态，下一扫描不会重复扣除前一级耗时。
- 该模型只计算每个条件在一帧内最终成立的时刻，不能推断帧内的多次翻转、任务中断、PLC 时钟相位或实际端子刷新时间。经过 DT 算术再比较的间接时序没有纳入延时传播。使用更小的扫描时间检查边界，并单独在目标 PLC 上确认时序。

### 指令与操作数范围

- `TMY` 每单位 1 秒。当前编解码器覆盖 T0 至 T1023，T256 起增加页选择字。现场读回件验证了第一个高编号页，其他页有合成程序回归。编号跨越 255 与 256 时指令长度变化，需重建网络。具体可用编号还需核对机型及定时器和计数器分配。普通计时预置使用 1 至 32767 的 K 值或直接 DT。仅 `TMX K0` 允许显式选择 `zero_timer_mode="immediate"` 假设同扫描接通，默认严格模式会停止。
- `F310 FADD` 支持三个直接 DT 地址的 14 步形式。每个操作数占用两个连续字，低字在前。例 `{"function":"F310","operands":["DT10","DT12","DT14"]}` 按单精度浮点数计算并回写 DT14、DT15。非有限值、非正规数和溢出会停止仿真。暂不生成浮点立即数或变址形式。
- `F0 MV` 支持从直接 DT 写入虚拟输出字 WY0 至 WY99。例如 `{"function":"F0","operands":["DT12","WY4"]}` 将第 0 位至第 15 位映射为 Y40 至 Y4F。未使能时需提供原值，可在 `dt_values` 给出有符号 16 位的 WY4，或在 `bit_values` 给全 16 个 Y 位，两种表示不能重复。首次扫描就整字写入时可以省略目标初值。后续 Y 线圈写入会同步反映在 WY 观察值中。此范围仅描述虚拟映像，实际 I/O 分配取决于硬件。

定时器与浮点运算参见 [FP-XH 编程手册第 3.1 节和第 28 章](https://industry.panasonic.eu/storage/custom-upload/Factory%20%26%20Automation/PLC/Manuals/mn_fpxh_cpu_programming_pid_en.pdf#page=31)，地址表示参见 [FP-XH 基本手册第 5.1.1 节](https://mediap.industry.panasonic.eu/assets/download-files/import/mn_fpxh_user_basic_pid_en.pdf#page=94)。合成测试见 [定时器、F310 和输出字](../tests/test_gr7_inline_timers.py)及 [跨网时序](../tests/test_gr7_scan_timing.py)。
