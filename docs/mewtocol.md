# 独立的 MEWTOCOL-COM 监视与读写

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

常规 `fpwin_mcp` 服务只处理文件和本机 IDE。可选的 `fpwin_mcp.mewtocol` 使用单独的 stdio 会话，不读取工程文件、不从工程提取连接地址。0.20.0 提供 8 个基本查询、3 个按需开启的监视工具和 2 个可选 DT 写工具。v0.14.0 仅提供 3 个基本查询和 2 个 DT 写工具。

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
| `high` | USB 标识 `0986:0320` 和 `PIDSX PLC USB-COM` 或 `PIDSX_PLC_USB` 专用标签同时匹配 |
| `medium` | 仅匹配上述 USB 标识或专用标签其中一项 |
| `low` | 仅有 Panasonic、松下、PIDSX 等通用厂商标记 |
| `none` | 未找到上述证据，普通转换器也可能落入此类 |

这些标识来自[一份公开的 FP-XH 对照记录](https://github.com/a1554154492-dev/fpwin-pro-mcp/blob/584829f8fd8ba3feed1cecc1441f80d30b78d1b1/PLC-ONLINE.md)。该记录中 FPWIN 的 C-NET 编程连接成功，但同一串口未返回有效的 MEWTOCOL-COM 应答。匹配等级无法确认 PLC 型号或协议，也不能据此推断其他设备一定只支持 C-NET。本服务只使用 MEWTOCOL-COM。

在内存模拟会话中调用 `probe_mewtocol_target`，正常结果包含 `simulated=true`、`responded=true`、`protocol_reply=true` 和 `reason="ok"`。在固定串口或网络会话中，这个操作会向授权目标尝试一次读取。启用 `--cpu` 时使用 RT，失败后不会再读 DT。未启用时仅读 `--read-dt` 范围的首字。

| 失败时的 `reason` | 需要核对的内容 |
| --- | --- |
| `station_error` | 目标返回了校验通过的错误帧。此时 `responded=false` 表示读取失败，`protocol_reply=true` 表示已收到有效的协议应答。按机型手册核对 `station_error_code` |
| `port_missing`、`port_access`、`serial_io` | 核对端口号、驱动、占用和访问权限。不会返回驱动异常原文 |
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

同一回环测试对端支持 UDP 时可加 `--udp`。串口模式使用 pySerial 3.5，必须显式选择本地端口、站号、DT 区间、波特率、数据位、校验和停止位。以下只展示参数，COM4 是占位示例。串口与 UDP 始终只读，指定 `--write-dt` 会拒绝启动。

```text
-m fpwin_mcp.mewtocol --host 127.0.0.1 --port 12001 --udp --station 1 --read-dt 100:115 --cpu
-m fpwin_mcp.mewtocol --serial COM4 --station 1 --read-dt 100:115 --baudrate 9600 --data-bits 7 --parity E --stop-bits 2
```

默认不注册写工具。只有模拟器及 TCP 明确指定可读区间内的 `--write-dt` 时，才会出现预检和写入。任何客户端调用都不能修改连接目标或授权区间。只连接经授权的隔离测试环境，勿将现场动作、联锁、控制命令或安全相关地址开放给模型。未实现原始报文透传、批量下载、运行模式切换或强制 I/O。

报文编码依据松下 [MEWTOCOL Communication User’s Manual，WUME-MEWCP-03](https://industry.panasonic.eu/storage/custom-upload/Factory%20%26%20Automation/PLC/Manuals/mn_all_plcs_mewtocol_user_pid_en.pdf#page=16) 第 1 章。采用 `%` 单帧，支持 [RCS/RCP](https://industry.panasonic.eu/storage/custom-upload/Factory%20%26%20Automation/PLC/Manuals/mn_all_plcs_mewtocol_user_pid_en.pdf#page=13)、RD/WD 及 [RT](https://industry.panasonic.eu/storage/custom-upload/Factory%20%26%20Automation/PLC/Manuals/mn_all_plcs_mewtocol_user_pid_en.pdf#page=26)。校验帧头、站号、响应类型、BCC、字数和结束符。TCP 模式每次交换单独建立连接。

## 验证

`tests/test_mewtocol.py` 使用内存模拟、独立的本机回环对端和 stdio 客户端，覆盖读写、分段接收、错误码、错站、错误 BCC、越界、过期、重复执行、丢失应答和回读差异。`tests/test_monitor.py` 增加了 CPU、触点、特殊 DT、UDP 回环和模拟串口测试。`tests/test_discovery18.py` 只用模拟串口信息、模拟应答和异常，核对匹配分级、配置端口缺失、隐私字段过滤及单次读取诊断。未连接实体串口或 PLC，也未验证具体 CPU、通信插件、TCP 连接策略或现场网络时序。
