# 离线核对两份 DT 快照

`inspect_mewtocol_recovery` 读取 [MEWTOCOL 服务](mewtocol.md) 已配置的 `--backup-dir`，比较两份同址同长的普通 DT 快照。它不打开串口、不查询设备、不改文件，也不会生成或重置写入计划。快照中的数值和差异均为明文，请按工程数据的保密要求处理。

## 调用方法

先选定基准快照和观测快照。前者表示希望恢复到的值，后者表示另一次采集结果。工具只接受本地快照的 64 位十六进制摘要，不能传入文件路径。两份文件的完整范围都须位于该服务的 `--read-dt` 内，且不得包含特殊寄存器。

```text
inspect_mewtocol_recovery(
    backup_id=<基准快照的 backup_id>,
    observed_id=<观测快照的 backup_id>,
    offset=0,
    limit=32
)
```

`offset` 从零开始，`limit` 为 1 至 128，单位是变化组。使用同一对摘要和返回的 `next_offset` 继续查询，直到其为 `null`。每页的变化量都按两份完整快照计算。

## 如何读结果

假设 DT100 至 DT111 共 12 个字都发生了变化，服务只授权 DT102 至 DT109 可写。工具会输出三组。

| 变化组 | 字数 | `in_write_range` | 原因 |
|---|---:|---|---|
| DT100–101 | 2 | false | 低于写区 |
| DT102–109 | 8 | true | 位于写区内，仍需核对来源 |
| DT110–111 | 2 | false | 高于写区 |

组内 `saved` 和 `observed` 都按地址递增排列。遇到未变字、授权边界或累计达到 8 字会开始新组。`differences` 为变化字数，`total_groups` 为变化组数。`in_write_range_words` 和 `outside_write_range_words` 仅反映当前服务的配置范围。

`preview_candidate_words` 是通过文件和静态配置检查的变化字数。`preview_candidate=true` 仍需独立核对现场当前值、设备身份、运行状态和写入授权。内存模拟服务的范围只对应模拟数据。工具不会把观测快照当作现场实时值。

| `blocked_reasons` | 含义 |
|---|---|
| `write_disabled` | 当前会话未配置写区 |
| `outside_write_range` | 该组在当前写区以外 |
| `missing_usb_binding` | 至少一份 USB 快照缺少绑定，只可离线核对 |
| `legacy_origin` | 早期模拟快照的来源记录与现行恢复格式不同 |
| `unsupported_usb_cpu` | 快照机型或容量代码不符合当前 USB 台架写入范围 |

## 身份与完整性

每次调用均复用快照读取校验，包括路径、文件摘要、格式、字值和授权读区。机型、容量、固件、会话类型、端口、站号或地址范围不一致会拒绝比较。两份快照都有 USB 绑定时，摘要和来源类型也必须一致。`origin.usb_binding_status=matched_records` 只表示两份记录相符。`port_only` 只能对比端口位置，适配器标识也不能确认 PLC 序列号或当前程序。早期未绑定的 USB 快照返回 `unbound`，保持只读。文件摘要校验不能证明快照来自可信设备。

如需了解**当前设备与一份快照的差异**，另有 `compare_mewtocol_dt_backup`。该工具会重新访问已配置的目标。离线报告不会自动触发该操作。
