# 独立的 MEWTOCOL-COM 监视与读写

常规 `fpwin_mcp` 服务只处理文件和本机 IDE。可选的 `fpwin_mcp.mewtocol` 使用单独的 stdio 会话，不读取工程文件、不从工程提取连接地址。仅使用模拟器即可验证全部五个接口。

## 用模拟器试用

安装 [FPWIN-MCP v0.14.0](../README.md#快速安装) 后，给 AI 客户端新增单独的配置，使用实际的 Python 绝对路径。

```toml
[mcp_servers.fpwin_sim]
command = "C:/Tools/FPWIN-MCP/.venv/Scripts/python.exe"
args = ["-I", "-X", "utf8", "-m", "fpwin_mcp.mewtocol", "--simulate", "--write-dt", "100:101"]
```

> 在 fpwin_sim 调用 get_mewtocol_status，确认 mode 为 simulation。读取 DT100 和 DT101，再预检写入 4660 和 65534，列出原值与目标值。等我确认后执行一次，核对回读值和有符号解释。最后每 200 毫秒采样一次，共 3 次。

模拟器仅在内存中处理报文，不会打开网络连接。初始数据为零，重启会话清空。默认可读 DT100 至 DT115。删去 `--write-dt` 及其参数即可只提供三个查询工具。

| 工具 | 用途 |
| --- | --- |
| `get_mewtocol_status` | 查询会话模式、站号和授权范围，不测试连通性 |
| `read_mewtocol_dt` | 从整数编号 `start` 起读连续 1 至 16 字，返回无符号、有符号、十六进制值 |
| `monitor_mewtocol_dt` | 采样 2 至 20 次，返回实际经过的毫秒数和变化的 DT 编号。间隔 100 至 5000 ms，累计间隔最多 10 秒，通讯耗时另计 |
| `preview_mewtocol_write` | 查询原值，返回 60 秒内一次有效的 `plan_id`。只允许连续 1 至 8 个无符号字，每字 0 至 65535 |
| `apply_mewtocol_write` | 使用计划号、同一起点和同一值列表。复读原值，无变化才发送一次，随后读取结果。以 `verified` 判断回读是否一致 |

每次预检会替换本会话上一份计划。执行时即使参数不匹配、原值变化或通信失败，计划也会失效。写入后丢失应答可能已经生效，先独立核对现值。工具不会重发写命令。读前比较和写后核对不能提供原子性，不能阻止设备程序或其他主站同时写入。计划号仅用于绑定参数，不能证明人工已经批准。

## TCP 模式的边界

TCP 需要在客户端启动参数中明确指定 `--host`、`--port`、`--station` 和 `--read-dt`。只接受单个私有或本机回环 IPv4，站号 1 至 32，区间采用包含两端的十进制编号。启动和查询状态均不发报。以下参数仅适用于自行启动的本机测试对端，端口号须与该对端一致。

```text
-m fpwin_mcp.mewtocol --host 127.0.0.1 --port 12001 --station 1 --read-dt 100:115
```

默认不注册写工具。只有明确指定可读区间内的 `--write-dt` 时，才会出现预检和写入。任何客户端调用都不能修改连接目标或授权区间。只连接经授权的隔离测试环境，勿将现场动作、联锁、控制命令或安全相关地址开放给模型。未实现串口直连、原始报文透传、批量下载、运行模式切换或强制 I/O。

报文编码依据松下 [MEWTOCOL Communication User’s Manual，WUME-MEWCP-03](https://industry.panasonic.eu/storage/custom-upload/Factory%20%26%20Automation/PLC/Manuals/mn_all_plcs_mewtocol_user_pid_en.pdf#page=16) 第 1.1、1.2、1.3.7 与 1.3.8 节，限 `%` 单帧及 DT 的 RD/WD 命令。校验帧头、站号、响应类型、BCC、字数和结束符。每次交换单独建立 TCP 连接。

## 验证

`tests/test_mewtocol.py` 使用内存模拟、独立的本机回环对端和 stdio 客户端，覆盖读写、分段接收、错误码、错站、错误 BCC、越界、过期、重复执行、丢失应答和回读差异。未连接实体 PLC，也未验证具体 CPU、通信插件、TCP 连接策略或现场网络时序。
