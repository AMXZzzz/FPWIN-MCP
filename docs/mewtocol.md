# 独立的 MEWTOCOL-COM 监视与读写

[0.23.0.dev3 开发版](v023-dev3.md)支持多网络共享采样、按表和坐标定位触发、带方向的串口分片离线分析。FP-XH 32k 隔离台架在远程 PROG 下验证 4 个连续 DT 字、2 个普通内部 R 点，分别备份、写入、回读和还原。不同存储区需单独授权和建立会话。跨区组合赋值只在模拟器内执行。

[0.23.0.dev2](v023-dev2.md)引入了分区写入预览、类型化回读、SV/EV 和索引字采样、按梯形图条件停止采样。

[v0.22.0 台架验证与仿真](v022.md)介绍 `--watch` 变量及梯形图监视、`--mode-control` 模式切换和整项目模拟器。默认均不开启。工程服务不持有通讯连接。

## DT 快照与恢复

从 `0.21.0.dev8` 起支持模拟器和已指定的 PIDSX USB 直连。先用下列 PowerShell 命令建立纯内存练习环境。将最后一行作为客户端的启动命令，目录须已存在，且使用位于本机的绝对路径。

```powershell
$dir = New-Item -ItemType Directory -Path (Join-Path $env:TEMP ([guid]::NewGuid().ToString()))
python -m fpwin_mcp.mewtocol --simulate --cpu --read-dt 100:131 --write-dt 100:101 --backup-dir $dir.FullName
```

| 步骤 | MCP 调用 | 核对依据 |
| --- | --- | --- |
| 采集 | `backup_mewtocol_dt(start=100, count=32)` | 两次整段读取及前后 CPU 状态一致后保存，返回 `backup_id`。跨帧结果非原子 |
| 演练 | `rehearse_mewtocol_restore(backup_id=…)` | 只用内存替身，初值逐位取反，每批至多 8 字，最终整段复查。此步不打开串口 |
| 模拟变化 | `preview_mewtocol_write(start=100, values=[1])` | 确认 `target.mode=simulation`。把一次性 `plan_id` 和相同起点、数值传给 `apply_mewtocol_write` |
| 找差异 | `compare_mewtocol_dt_backup(backup_id=…)` | 列出同址变化，分页会重新读取。演练示例应只有 DT100 从 0 变为 1 |
| 两份文件离线对比 | [`inspect_mewtocol_recovery(backup_id=…, observed_id=…)`](dt-recovery.md) | dev9 新增。再次采集同范围取得第二份摘要。比较时仅读文件，报告变化分组及当前授权写区，不访问设备 |
| 恢复预览 | `preview_mewtocol_restore(backup_id=…, start=100, count=1)` | 只允许快照原地址和已授权写区的交集，核对 `before`、`values`、目标及范围 |
| 执行与复核 | `apply_mewtocol_write(plan_id=…, start=100, values=[0])` | `restored_range` 只指本次回读相符的子段，再用 compare 核对整份快照 |

**数据保管**　快照是含原值的明文 JSON。文件名为内容 SHA-256，摘要只用于发现内容变动。请选择本机私有目录，避免同步到公共仓库。快照不包含程序、PLC 系统设置、触点或其他存储区。区间限 DT0～32764 和启动时声明的 `--read-dt`，不能跨入声明的特殊 DT。调用者须按机型、项目及现场用途进一步缩小范围。两次读取一致也无法排除采样之间变化。

**USB 台架**　在下文的 CPU 直连配置上追加 `--read-dt` 和 `--backup-dir` 可开放采集、差异核对与演练。写入需另加 `--usb-write-dt`，仅限经核对的 FP-XH 32k 独立台架和 1～8 个连续的已授权用户字。不能与 `--usb-test-dt` 或 `--write-dt` 合用。快照记录端口、站号、机型代码、版本及驱动提供的 USB 标识摘要。若 `binding_source=port_only`，只能核对物理端口位置。USB 适配器标识也不能唯一识别 CPU 或其中的程序。缺少绑定信息的早期快照只能演练。

预览 USB 写入会读取原值两次，先保存并重读原值快照，返回 `rollback_id`。执行前再次核对设备、CPU 状态、原值及快照完整性。计划 60 秒内单次有效。失败、超时或 `verified=false` 时禁止自动重试，先只读复核。回滚同样需要重新预览。不要用模型自动循环执行大范围恢复。

## 条件采样

用 `monitor_mewtocol_points` 观察若干点，例如在已授权 DT100、X0 的会话中传入以下参数。

```json
{"points":["DT100","X0"],"samples":15,"interval_ms":200,"stop_when":{"X0":true},"stop_on_change":["DT100"],"post_samples":2,"include_csv":true}
```

当 X0 为真且 DT100 相对上一轮变化时，继续采两次，最多共 15 次。相等条件全部成立、变化点任一变化。两组可单独使用。查看 `trigger.sample`、`post_captured` 及 CSV 实际时间。只结束本次读取，不暂停 PLC。轮询可能错过扫描间的瞬时变化。轴经过值另见[轴状态采样](axis-control.md#独立-mewtocol-服务的轴状态采样)。

## FP-XH USB 直连

开发版 `0.21.0.dev7` 在一台 FP-XH 32k 上实测通过。先在 Pro7 查看“在线 → 通信设置”和“在线 → 网络参数”，记录 COM(USB) 对应的设备、通信条件和是否直连主站，再让 Pro7 离线释放端口。电脑的 COM 号、Pro7 的主站 0、PLC 各物理通信口的站号分别表示不同的设置。

按[松下 FP-XH 通信手册第 11.2 节](https://industry.panasonic.eu/storage/download-files/import/mn_fpxh_communication_user_pid_en.pdf)，`EE` 让一对一连接的设备响应，不能用来推断其数字站号。本次 USB 连接用 `01` 超时、用 `EE` 成功，Pro7 上载的 PLC 串口配置仍为站号 1。请勿将这一结果套用到其他机型或总线。

只读 CPU 的 MCP 客户端配置示例，先用自己的 Python 路径、端口与通信参数替换示例值。

```toml
[mcp_servers.fpwin_usb_status]
command = "C:/Tools/FPWIN-MCP/.venv/Scripts/python.exe"
args = ["-I", "-X", "utf8", "-m", "fpwin_mcp.mewtocol", "--serial", "COM4", "--station", "EE", "--baudrate", "9600", "--data-bits", "8", "--parity", "O", "--stop-bits", "1", "--serial-timeout", "5", "--cpu"]
```

> 核对 get_mewtocol_status 和 list_mewtocol_ports，确认目标端口匹配且没有授权读写 DT。仅调用一次 read_mewtocol_cpu，分别报告运行模式、版本码、错误位和自诊断码。超时就停止，不更换站号。

此配置仅注册 5 个工具。启动、查询配置和枚举端口均不发报。`--serial-timeout` 是整帧应答期限，可选 1 至 10 秒，默认 2 秒。数字站号不会自动改用 `EE`。只有指定串口同时匹配 PIDSX 专用驱动标签和 USB 标识时才允许 `EE` 实机访问。应答必须回显同一地址并通过 BCC 校验。驱动、型号代码和 USB 位置都不能唯一识别一台 PLC，操作前仍需核对物理连接。

### 隔离台架的单字测试

只在已授权的隔离台架使用。先在 Pro7 上载配置并检查程序引用、索引访问、批量指令、接收缓冲区、保持区和系统区，排除其他设备使用该字的可能。确认某个非保持用户 DT 字空闲且值为 0 后，在上面的启动参数中追加 `--read-dt N:N --usb-test-dt N`，三处 N 换成同一个编号。没有通用的空闲地址。服务不会自动选择或分析工程地址。

1. `preview_usb_dt_test` 读取 CPU 和原值，返回 60 秒有效的单次计划。向操作人展示目标、诊断、地址和 0 → 1 → 0 测试过程，确认已获授权。
2. `apply_usb_dt_test(plan_id=...)` 复核 USB 设备信息、CPU 状态及原值。同一次打开串口期间写 1、回读、再次核对、恢复为 0 并回读。仅当 `verified` 和 `restored` 均为真时才算成功。另用 `read_mewtocol_dt` 独立核实最终值。
3. 通讯中断、应答异常或其他写入可能使测试字停在中间值。先只读核对原地址，禁止自动重试。多帧操作不具备原子性。

该测试仅开放一个固定字和固定值，要求 CPU 代码 `20`、容量代码 `32`、无测试模式或自诊断错误。电池标志会原样报告。它独立于 `--write-dt`，不提供任意串口写入、切换模式、下载程序或强制 I/O。程序上载与配置核对由 Pro7 完成。

## 模拟继电器

从开发版 `0.21.0.dev0` 起，可在内存内演练内部继电器写入。用 `python -m fpwin_mcp.mewtocol --simulate --contacts R0 R1 --simulate-write-r R0 R1` 启动独立服务。先调 `preview_simulated_relays(changes={"R0":false,"R1":true})`，60 秒内用相同的 `changes` 和一次性 `plan_id` 调 `apply_simulated_relays`，再用 `monitor_mewtocol_contacts` 查看结果。一次可指定 1 至 8 个 R 位，原值变化、计划过期或重复使用会中止。

模拟帧采用 [松下 MEWTOCOL 手册第 1.3.5 节](https://mediap.industry.panasonic.eu/assets/custom-upload/Factory%20%26%20Automation/PLC/Manuals/mn_all_plcs_mewtocol_user_pidsx_en.pdf#page=15) 的 WCP 格式。上述两项写入工具只在显式配置的模拟会话中注册。串口和网络连接不接受 `--simulate-write-r`。

## 离线判断通讯协议

基础查询增至 8 个。在模拟模式下调用 `identify_panasonic_protocol`，输入已记录的读请求及应答。JSON 中的 `\r` 表示一个 CR。

```json
{"connection_label":"C-NET (RS232C,USB)","request":"%01#RDD001000010154\r","reply":"%01$RD1234BEEF16\r"}
```

以上合成帧使用站号 1，应返回 `connection_label="C-NET"`、`protocol="MEWTOCOL-COM"`、`read_succeeded=true`。分析器核对启动站号、BCC、命令、数据长度和格式，不回传寄存器值。`opened` 和 `live_verified` 均为 `false`。从站错误码可确认应答格式，但读取未成功。没有配对帧时只保留连接标签，协议返回 `unknown`。

[松下 FP-X 手册第 7 章](https://mediap.industry.panasonic.eu/assets/download-files/import/mn_fpx_hardware_pidsx_en.pdf#page=105)分别说明 C-NET 连接与 MEWTOCOL-COM 通讯。这个工具只核对已记录的读请求与应答，不执行捕获内容、不打开串口、不探测网络，也不解码 FPWIN 专用编程会话。

| `operation` | `unit` | 应答校验 |
| --- | --- | --- |
| RT | status | CPU 状态格式 |
| RCS、RCP | bits | 单点或 1 至 8 点，每点一位 0 或 1。T、C 触点按四位十进制校验 |
| RCC | words | 触点区按字读取。应答仍为 RC，按首末字和每字四位十六进制核对 |
| RDD、RDL、RDF | words | DT、LD 或 FL，按请求的字数核对 RD 应答 |

按 [MEWTOCOL 通讯手册第 1.2 至 1.3 节](https://industry.panasonic.eu/storage/custom-upload/Factory%20%26%20Automation/PLC/Manuals/mn_all_plcs_mewtocol_user_pid_en.pdf#page=10)区分 `%` 和 `<`，帧长上限分别为 118 和 2048 个字符。此离线核对要求请求与应答使用相同的帧头、相同站号及可验证的 BCC。省略 BCC、广播及写命令不作为读取成功证据。扩展帧和额外命令只用于离线判别，未改变模拟器及设备通讯的可用命令或授权范围。

### 多帧应答

对 RDD、RDL、RDF、RCC，`reply` 放首帧。再按采集顺序把每次主机续传请求及下一帧应答放入 `continuations`，总计最多 64 帧应答。以下是为说明字段而拆分的两字测试数据。

```json
{
  "request": "%01#RDD001000010154\r",
  "reply": "%01$RD123412&\r",
  "continuations": [
    {"request": "%0124&\r", "reply": "%01BEEF20\r"}
  ]
}
```

结果应有 `response_frames=2`、`count=2` 和 `read_succeeded=true`。按[松下分帧时序](https://industry.panasonic.eu/storage/custom-upload/Factory%20%26%20Automation/PLC/Manuals/mn_all_plcs_mewtocol_user_pid_en.pdf#page=11)核对每帧 BCC、`&`、站号、请求和总字数。末帧只以 CR 结尾。缺失主机请求、分隔符不符或总长度不符时拒绝判定成功。若两个等长中间片段被调换且各自校验仍通过，仅靠这些报文不能发现，输入顺序应与采集记录一致。该功能不发送续传请求。

## 版本范围

常规 `fpwin_mcp` 服务只处理文件和本机 IDE。可选的 `fpwin_mcp.mewtocol` 使用单独的 stdio 会话，不读取工程文件、不从工程提取连接地址。v0.21.0 新增 DT 快照、离线核对、恢复演练、轴监视和指定 USB 台架的单字或小范围 DT 写入。工具数量取决于启动参数。0.20.0 提供 8 个基本查询、3 个按需开启的监视工具和 2 个可选 DT 写工具。v0.14.0 仅提供 3 个基本查询和 2 个 DT 写工具。

## 用模拟器试用

安装 [FPWIN-MCP](../README.md#快速安装) 后，给 AI 客户端新增单独的配置，使用实际的 Python 绝对路径。

```toml
[mcp_servers.fpwin_sim]
command = "C:/Tools/FPWIN-MCP/.venv/Scripts/python.exe"
args = ["-I", "-X", "utf8", "-m", "fpwin_mcp.mewtocol", "--simulate", "--write-dt", "100:101"]
```

> 在 fpwin_sim 调用 get_mewtocol_status，确认 mode 为 simulation。读取 DT100 和 DT101，再预检写入 4660 和 65534，列出原值与目标值。等我确认后执行一次，核对回读值和有符号解释。最后每 200 毫秒采样一次，共 3 次。

模拟器仅在内存中处理报文，不会打开网络连接。初始数据为零，重启会话清空。默认可读 DT100 至 DT115。删去 `--write-dt` 及其参数即可只提供八个查询工具。

| 工具 | 用途 |
| --- | --- |
| `identify_panasonic_protocol` | 核对已记录的读帧对，报告连接标签、请求类型、单位和匹配结果，不回传数据值 |
| `get_mewtocol_status` | 查询会话模式、站号和授权范围，不测试连通性 |
| `list_mewtocol_ports` | 枚举支持的本机串口，核对已配置的端口，按 USB 标识和文字标注候选。不会打开端口 |
| `probe_mewtocol_target` | 仅对启动时指定的目标执行一次授权读取。允许读 CPU 时读状态，否则读可读区首个 DT。返回结果、耗时和失败处置，不返回读数、不扫描或重试 |
| `read_mewtocol_range` | 在已授权的 DT 或 SD 绝对地址区间读取 1 至 1024 字，顺序分帧 |
| `monitor_mewtocol_points` | 按名称采样 1 至 128 个普通 DT、特殊 DT 和触点，返回每轮起止毫秒数、变化、最小值、最大值和可选 CSV |
| `read_mewtocol_dt` | 从整数编号 `start` 起读连续 1 至 16 字，返回无符号、有符号、十六进制值 |
| `monitor_mewtocol_dt` | 采样 2 至 20 次，返回实际经过的毫秒数和变化的 DT 编号。间隔 100 至 5000 ms，累计间隔最多 10 秒，通讯耗时另计 |
| `read_mewtocol_cpu` | 启动参数 `--cpu`。读取 RT 运行状态、错误位和自诊断码，保留 CPU、容量和版本原始代码 |
| `monitor_mewtocol_contacts` | `--contacts` 指定允许的 R/X/Y 点。每次 `points` 选 1 至 8 个点，使用 RCS 或 RCP |
| `monitor_mewtocol_sd` | `--read-sd` 指定特殊 DT 的绝对编号区间。传 `start`、`count`，使用 RD 读取 1 至 16 字 |
| `preview_mewtocol_write` | 查询原值，返回 60 秒内一次有效的 `plan_id`。只允许连续 1 至 8 个无符号字，每字 0 至 65535 |
| `apply_mewtocol_write` | 使用计划号、同一起点和同一值列表。复读原值，无变化才发送一次，随后读取结果。以 `verified` 判断回读是否一致 |

每次预检会替换本会话上一份计划。执行时即使参数不匹配、原值变化或通信失败，计划也会失效。写入后丢失应答可能已经生效，先独立核对现值。工具不会重发写命令。读前比较和写后核对不能提供原子性，不能阻止设备程序或其他主站同时写入。计划号仅用于绑定参数，不能证明人工已经批准。

## 确认端口与诊断单站读取

先用 `get_mewtocol_status` 核对本次会话的模式、目标和授权范围。若使用串口，`list_mewtocol_ports` 的 `configured_present=true` 表示本次枚举找到启动时指定的端口，`false` 表示未找到。未配置串口或系统枚举失败时为 `null`，可通过 `enumeration_ok` 区分。即使发现别的候选，工具也不会自动更改目标。

每个接口的 `adapter_match` 说明标识匹配程度，`evidence` 给出依据。`panasonic_label` 保留原有的文字匹配含义，仅匹配 USB 编号时仍为 `false`。结果中不包含原始设备描述、硬件路径或 USB 序列号字段。

| 匹配等级 | 依据 |
| --- | --- |
| `high` | USB 标识 `0986:0320` 和 `PIDSX PLC USB-COM`、`PIDSX_PLC_USB` 或 `PIDSX PLC - USB to serial port` 专用标签同时匹配 |
| `medium` | 仅匹配上述 USB 标识或专用标签其中一项 |
| `low` | 仅有 Panasonic、松下、PIDSX 等通用厂商标记 |
| `none` | 未找到上述证据，普通转换器也可能落入此类 |

这些标识来自[一份公开的 FP-XH 对照记录](https://github.com/a1554154492-dev/fpwin-pro-mcp/blob/584829f8fd8ba3feed1cecc1441f80d30b78d1b1/PLC-ONLINE.md)。该记录中 FPWIN 的 C-NET 编程连接成功，但同一串口未返回有效的 MEWTOCOL-COM 应答。匹配等级无法确认 PLC 型号或协议，也不能据此推断其他设备一定只支持 C-NET。本服务只使用 MEWTOCOL-COM。

在内存模拟会话中调用 `probe_mewtocol_target`，正常结果包含 `simulated=true`、`responded=true`、`protocol_reply=true` 和 `reason="ok"`。在固定串口或网络会话中，这个操作会向授权目标尝试一次读取。启用 `--cpu` 时使用 RT，失败后不会再读 DT。未启用时仅读 `--read-dt` 范围的首字。

| 失败时的 `reason` | 需要核对的内容 |
| --- | --- |
| `station_error` | 目标返回了校验通过的错误帧。此时 `responded=false` 表示读取失败，`protocol_reply=true` 表示已收到有效的协议应答。按机型手册核对 `station_error_code` |
| `port_missing`、`port_access`、`serial_io` | 核对端口号、驱动、占用和访问权限。不会返回驱动异常原文 |
| `adapter_mismatch` | 指定的 EE 端口缺失、重复或驱动与 USB 标识未同时匹配，尚未打开串口 |
| `timeout` | 核对站号、通信参数和接口协议。单次超时不能判定 PLC 离线或仅支持 C-NET |
| `wrong_station`、`bcc_mismatch`、`invalid_frame`、`invalid_reply` | 依次检查站号、校验、帧格式和应答内容。检查建议见 `action` |
| `connection_refused`、`connection_lost`、`io_error` | 核对目标服务、指定端口与传输模式 |

## 大范围读取与趋势

将上文配置的 `args` 换为下面的值，就能用内存模拟器试用。此配置只注册读工具。

```toml
args = ["-I", "-X", "utf8", "-m", "fpwin_mcp.mewtocol", "--simulate", "--read-dt", "100:1123", "--read-sd", "90000:90015", "--contacts", "X0", "Y10"]
```

* `read_mewtocol_range` 传 `{"area":"DT","start":100,"count":1024}`，应返回 64 帧，合计 1024 字。
* `monitor_mewtocol_points` 传 `{"points":["DT100","DT101","SD90000","X0","Y10"],"samples":3,"interval_ms":200,"include_csv":true}`。相邻字合帧，触点每帧最多 8 个。该例每轮 3 帧，列顺序按输入保留。`csv` 是返回文本，不在服务器写文件。

所有范围和触点先逐一核验。一次趋势请求至多 256 帧、20 轮，累计等待间隔不超过 10 秒。时间从本次请求开始计算，含通信耗时。`atomic=false` 表示多个数据点可能来自不同扫描周期。任一应答异常即停止，不能将部分帧当作完整快照。没有后台常驻采样。

## 试用 CPU、触点和特殊寄存器

把上面配置中的 `args` 换成下面一行，再重启该 MCP 连接。此例提供十个只读工具。

```toml
args = ["-I", "-X", "utf8", "-m", "fpwin_mcp.mewtocol", "--simulate", "--cpu", "--contacts", "X0", "Y10", "R12F", "--read-sd", "90000:90015"]
```

> 先确认连接为 simulation。读一次 CPU 模式与自诊断码。将 X0、Y10、R12F 放在同一次请求中，每 200 毫秒采样一次，共采 3 次。最后读取特殊 DT90000 和 DT90001，标明这些数值来自模拟器。

触点和特殊寄存器都接受 `samples`、`interval_ms`，默认读一次，多次采样与 DT 监视采用相同限制。启动时最多允许 256 个互不重复的触点，末位按十六进制解释。`--read-sd` 的数字是机型手册中的特殊 DT 绝对编号，示例编号仅供模拟使用。此功能不会发送写数据命令 `#SD`。仅在启动时允许的 DT 写区间内才能写入，写区间不能和指定的特殊 DT 区间相交。

## TCP、UDP 和串口

TCP 需要在客户端启动参数中明确指定 `--host`、`--port`、`--station` 和 `--read-dt`。只接受单个私有或本机回环 IPv4，站号 1 至 32，区间采用包含两端的十进制编号。启动和查询状态均不发报。以下参数仅适用于自行启动的本机测试对端，端口号须与该对端一致。

```text
-m fpwin_mcp.mewtocol --host 127.0.0.1 --port 12001 --station 1 --read-dt 100:115
```

同一回环测试对端支持 UDP 时可加 `--udp`。串口模式使用 pySerial 3.5，必须显式选择本地端口、站号、波特率、数据位、校验和停止位，并授权 DT 区间或 CPU 查询。以下只展示参数，COM4 是占位示例。UDP 与普通串口只读，指定 `--write-dt` 会拒绝启动。开发版另有[USB 单字测试](#隔离台架的单字测试)。

```text
-m fpwin_mcp.mewtocol --host 127.0.0.1 --port 12001 --udp --station 1 --read-dt 100:115 --cpu
-m fpwin_mcp.mewtocol --serial COM4 --station 1 --read-dt 100:115 --baudrate 9600 --data-bits 7 --parity E --stop-bits 2
```

默认不注册写工具。`--write-dt` 只适用于模拟器及 TCP。USB 台架使用上文的专用选项。任何客户端调用都不能修改连接目标或授权区间。只连接经授权的隔离测试环境，勿将现场动作、联锁、控制命令或安全相关地址开放给模型。通讯服务不提供原始报文透传、程序下载或强制 I/O。台架模式切换需单独启用，与数据写入互斥。

报文编码依据松下 [MEWTOCOL Communication User’s Manual，WUME-MEWCP-03](https://industry.panasonic.eu/storage/custom-upload/Factory%20%26%20Automation/PLC/Manuals/mn_all_plcs_mewtocol_user_pid_en.pdf#page=16) 第 1 章。采用 `%` 单帧，支持 [RCS/RCP](https://industry.panasonic.eu/storage/custom-upload/Factory%20%26%20Automation/PLC/Manuals/mn_all_plcs_mewtocol_user_pid_en.pdf#page=13)、RD/WD 及 [RT](https://industry.panasonic.eu/storage/custom-upload/Factory%20%26%20Automation/PLC/Manuals/mn_all_plcs_mewtocol_user_pid_en.pdf#page=26)。校验帧头、站号、响应类型、BCC、字数和结束符。TCP 模式每次交换单独建立连接。

## 验证

`tests/test_mewtocol.py` 使用内存模拟、独立的本机回环对端和 stdio 客户端，覆盖读写、分段接收、错误码、错站、错误 BCC、越界、过期、重复执行、丢失应答和回读差异。`tests/test_monitor.py` 增加了 CPU、触点、特殊 DT、UDP 回环和模拟串口测试。`tests/test_discovery18.py` 核对设备匹配和隐私字段过滤。`tests/test_mewtocol_usb.py` 使用模拟 USB 串口验证 EE、授权范围、计划失效、错站、通讯中断和恢复前的值变化。这些自动测试不访问 PLC。

v0.21.0 实机通讯验收在一台未接机构的 FP-XH 32k 上进行。Pro7 显示版本 1.6、RUN，RT 版本码为 `16`，两者电池标志一致。一个经核对的空闲非保持字通过 0 → 1 → 0 和独立复读。该项测试未覆盖其他型号、共享总线、程序下载或执行机构。
