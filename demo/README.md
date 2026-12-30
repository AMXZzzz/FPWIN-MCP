# FPWIN-MCP 测试 Demo

这里只包含离线测试文件。没有整机程序、生产标准库或客户工程。请保留原件，所有修改另存到单独目录。不要将测试程序下载到 PLC。

v0.22.0 随包提供 **9 份**合成文件。源码包和免安装包另附 `examples/verify_v022.py`（备份和模拟恢复）、`examples/verify_v021.py`、`examples/verify_v020.py`、`examples/verify_v019.py`，可生成 Pro7 副本并独立核对 GR7 程序块。单独的 Demo 压缩包仅含样本和本说明。

## 第一次使用

[Windows 免安装包、Python 离线包和源码包](https://github.com/AMXZzzz/FPWIN-MCP/releases/tag/v0.22.0) 已包含 `demo` 目录。使用免安装包时，在含有 `runtime` 的目录运行 `.\demo-check.cmd`，检查服务并打印只读 JSON 配置。Codex 用户可运行下方命令生成 TOML。

```powershell
.\runtime\python.exe -I -X utf8 -m fpwin_mcp --root .\demo --read-only --config toml
```

使用源码或 Python 离线包时，在含有 `install.py` 的目录运行以下命令，随后按[接入指南](https://github.com/AMXZzzz/FPWIN-MCP/blob/v0.22.0/README.md#连接客户端)加载生成的配置。已有 MCP 服务也可以直接将工程根目录指向解压后的 `demo` 文件夹。

```powershell
py -3.12 .\install.py --root ".\demo" --read-only --skip-index
```

把下面的话发给 AI。这个示例无需安装松下软件或连接 PLC。

> 请用 fpwin 比较 Line_B.asc 和 Reference.asc 的 FB_Count，列出改变的 ST 语句，再找到调用它的程序名、梯形图网络号和实例名。全程只读。

预期结果是计数增量由 1 变为 2，调用点在 `Main` 第 1 网，实例名为 `counter`。

## 文件与预期结果

| 文件 | 测试内容 |
| --- | --- |
| `Reference.asc` | 合成 ASC，`FB_Count` 每次使能加 1 |
| `Line_B.asc` | 仅把同一 FB 的增量改为 2，适合对比和追踪调用 |
| `Demo.sul` | 独立测试用户库，含 `FB_Count`、`F_Add`、`ST_McpState` 和 GVL。与 `Reference.asc` 的 FB 一致 |
| `Mixed.pro` | Pro7 7.7.5.0 新建的 FP-XH 测试工程。`Program_1` 共 4 网，第 2 网用 ST 给 DT100 赋值 1234，再计算 DT101。其余为空梯形图网络 |
| `Legacy.pro` | 上一份工程的 7.7.4.0 兼容副本，逻辑合并为独立 ST。在原版 Pro7 7.7.4.0 全编译为 35 步、0 错误、3 条直接地址警告 |
| `Parallel.fpx` | GR7 空白工程中写入的并联测试逻辑。PB1 第 1 网写 R10、R11、R12，第 2 网写 R24，全部是内部继电器 |
| `Sequence.pro` | 新增 FP0R T32，含 DUT、函数、FB、全局变量、ST、SFC 及条件回跳。`Programs` 依次执行 `TraceCycle` 和 `InspectCycle`，共 7 条转移。原版 7.7.4 全编译 252 步，无错误或警告 |
| `Branch20.fpx` | 从零生成的 FP-XH T。Inputs、Main、Signals 共 8 网、45 个程序字。Main 第 2 网含 TMX、F0、F22、SET 和 R21 输出。GR7 2.21 已打开另存，除时间字段外完全一致 |
| `Process.fpx` | 新增 FP0R，PB1 含混合并联、串联和空行。GR7 2.21 重存后共 47 步，R31、R32 分别写于第 1、2 网 |

- 通讯参数示例使用 `get_communication_parameters(side="system", group="COM1")` 查 PLC 的原始字段，再用 `side="connection"` 读电脑连接设置。此样本的设备侧协议和速率为枚举代码，请保留原值。
- GR7 正文需要[支持的本地组件或匹配的离线档案](https://github.com/AMXZzzz/FPWIN-MCP/blob/v0.22.0/docs/gr7-native.md)。缺少后端时可读取文件头。Demo 不含厂商组件、私有档案或手册。
- 想试编辑时，安装命令中用 `--output ".\work\demo-copies"` 替换 `--read-only`，然后重新加载配置。先查看差异再保存副本。离线编译另需 Windows 上的 Pro7。

## English

The v0.22.0 release contains nine synthetic files, including Branch20.fpx, Sequence.pro and Process.fpx. Do not download them to a PLC. The portable, offline and source packages include this folder. Run `.\demo-check.cmd` from the portable folder or use the matching command above to [connect your AI client](https://github.com/AMXZzzz/FPWIN-MCP/blob/v0.22.0/README.en.md#connect).

> Use fpwin to compare FB_Count in Line_B.asc with Reference.asc. Show the changed ST line and the caller, network number and instance. Keep this read-only.

The increment changes from 1 to 2. The caller is `Main`, network 1, instance `counter`. No Panasonic installation is required for this comparison. Inspect `Demo.sul` for the reference FB and `F_Add`. Compare network 2 of `Mixed.pro` with the standalone ST body in `Legacy.pro`. Pro7 7.7.4.0 rebuilt Legacy.pro with 35 steps, no errors and three direct-address warnings. To inspect internal coil R10 in PB1 network 1 of `Parallel.fpx`, use a supported local GR7 backend. No vendor components or private profiles are bundled.
