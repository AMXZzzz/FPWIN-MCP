# FPWIN-MCP 0.21.0.dev0 离线验收

本页保留 `0.21.0.dev0` 的验收结果。后续改动见 [0.21.0.dev1 使用与验证](v021-dev1.md)。稳定版 v0.20.0 的下载和验收记录见[功能支持表](status.md)。

工程服务在只读模式提供 65 个工具，在副本模式提供 109 个工具。两种模式都通过了独立 Python 3.12 环境下的安装与 MCP 握手检查。自动测试共 474 项通过。所有 IDE 操作使用隔离副本，未连接 PLC。

## 19 项结果

6 项已验证，8 项部分支持，1 项待实测，2 项缺少环境，2 项未实现。“已验证”限定在表内的机型、操作和样本。“待实测”表示已实现但缺少端到端证据。

| 编号 | 优先级 | 项目 | 状态 | 证据与限制 |
| --- | --- | --- | --- | --- |
| 1 | P0 | GR7 完整工程独立编解码 | 部分 | 默认配置可导出可重建的 `spec`。读写完整 `.fpx` 仍需要兼容文件后端，独立 PB 编解码和新建预检无需 DLL |
| 2 | P0 | GR7 全指令语义与写回 | 部分 | 19 个 PB 样本中 340 个带程序步的网络全部逐字重建。另有 140 个网络没有程序步。覆盖 2,878 条指令、6,524 步，其中网格对应 5,959 步，栈推断 565 步。只对已核对的操作数开放写回，未证明全指令语义 |
| 3 | P0 | 特殊绘图与跨网控制 | 部分 | MC/MCE、CALL/SUB 全组改号及零步保留绘图 R 位替换通过文件回读。未开放任意控制流创建或特殊图形重绘 |
| 4 | P0 | 更多 GR7 新建机型 | 已验证 | 6 组均通过 MCP 创建完整文件、编辑 PB、另存和回读。新增 4 组 FP0R 的默认配置与 GR7 2.21 新建样本比对，4 份自建工程都能导出并重建计划。GR7 打开 C32，Pro7 导入 16k 组 |
| 5 | P0 | 纯配置 ASC | 已验证 | 识别 `BEGIN_OBJECT PROJECT` 配置树、仅配置头的文件和单一配置 ASC 的 ZIP。Pro7 7.7.5 导出的空工程读到 12 个配置节点、1 个空 GVL、10 条任务声明和 0 个绑定任务 |
| 6 | P0 | Pro7 7.5.2 原版读写 | 缺环境 | 缺原版 IDE 和原始样本，保留 7.5.x 只读结构检查 |
| 7 | P1 | Pro7 窗口管理 | 部分 | 可查看本次任务进程的窗口数量、归属、模态及最小化状态。没有通用窗口操作或强制关闭功能 |
| 8 | P1 | 本次授权任务自动确认 | 待实测 | 已实现一次性授权。真实 IDE 的弹窗归属、路径、脚本及输入摘要匹配成功。实际执行由操作员流程确认，内部自动点击路径通过模拟测试 |
| 9 | P1 | PxMEWNET 加载诊断 | 已验证 | `get_pro7_status(probe_components=true)` 返回 `pxmewnet`。本机 `PxMewUserIF.dll` 2.8.1.1 在 x86 子进程加载和卸载成功，未调用设备接口 |
| 10 | P1 | 原生 `.pro` 底层容器报告 | 已验证 | `inspect_project_structure(view="container")` 检查文件长度、页对齐、目录和索引范围。Mixed.pro 识别 10 个表项，核对对象、声明、正文 3 组核心索引。未实现损坏修复 |
| 11 | P1 | IDE 原生变量 CSV | 已验证 | 七列 GVL 文件可由 MCP 直接保存和导入。Pro7 7.7.5 实际导入、编译、再导出并回读一致。IDE 菜单步骤由操作员流程完成，未实现 GUI 全自动导入全部变量种类 |
| 12 | P1 | SFC 前跳、跨选择支路跳转 | 已验证 | 在新建图中生成 9 条转移，两版 IDE 均全编译通过。禁止跨并行支路跳转，已有图的重定向仍有限制 |
| 13 | P1 | 复杂内嵌 ST 降版 | 部分 | 新增带括号运算、正负号和固定数组下标成员。混合网络副本在 7.7.4 与 7.7.5 均编译通过。动态下标、函数调用及不能可靠转成 LD 的语句会阻断 |
| 14 | P1 | 导入后的 LD_GR 编辑 | 部分 | 可改同类 X/Y/R/L 触点或线圈的直接地址，保留布线与注释。原始转换和改址副本均通过编译。未开放整网改写 |
| 15 | P1 | 系统寄存器及以太网配置 | 部分 | 增加 4 个 TCP/IP 字段的已验证值。`get_plc_ethernet(group="all")` 列出已识别字段与只读项。具体可写性看 `editable` |
| 16 | P2 | PLC 实机通讯 | 缺环境 | 无测试 PLC，本轮未连接任何设备 |
| 17 | P2 | C-NET 原生通讯 | 未实现 | 支持核对已有的 MEWTOCOL-COM 记录。没有原生 C-NET 编程会话 |
| 18 | P2 | 更多存储区受控写入 | 部分 | R 继电器仅在单独启动的内存模拟服务中开放，带预览、时效和回读。真实设备写入范围保持原状 |
| 19 | P2 | 在线程序上传、下载和调试 | 未实现 | 增加离线 PB 单扫描跟踪。未接入在线程序传输或运行控制 |

## 原版 IDE 结果

| 合成工程 | 运行的 IDE | 编译步数 | 错误 | 警告 |
| --- | --- | ---: | ---: | --- |
| SFC 前跳与互斥选择支路 | 7.7.4.0、7.7.5.0 | 各 206 | 各 0 | 各 0 |
| 7.7.5 混合网络降至 7.7.4 的副本 | 7.7.4.0、7.7.5.0 | 各 66 | 各 0 | 各 4 条直接地址提示 |
| GR7 导入后原样、改址后 | 7.7.5.0 | 各 6 | 各 0 | 各 2 条 TOOL、COM1 接收缓冲区声明提示 |
| FP-XH ET、FP0H ET 网络参数 | 7.7.5.0 | 各 73 | 各 0 | 各 0 |
| GVL 导入并解决表名冲突 | 7.7.5.0 | 82 | 0 | 0 |

7.7.4 测试在独立的 7.7.4.0 环境执行，核对了安装文件清单。两份副本编译保存后仍为 7.7.4.0，源码和任务与输入一致。7.7.5 打开旧版文件后保存会升级该副本。编译结果不包含设备运行、机械动作或实际通讯验证。

## 快速复验

在项目根目录使用已安装依赖的 Python 运行。示例只需要公开的 [Mixed.pro](../demo/Mixed.pro)，生成的临时目录会在结束后清理。

```powershell
python -B -X utf8 examples/verify_v021.py
python -B -X utf8 -m unittest discover -s tests -t .
```

[示例](../examples/verify_v021.py)通过 stdio 启动工程服务和模拟服务，核对 6 个机型的预检、ASC 配置树、容器、以太网字段、变量预览、单扫描和模拟 R 位回读。`trace_dt.DT11` 应为 42，`trace_output` 应为 `true`。运行示例无需安装 IDE。

## GR7 工程与程序块

`inspect_new_gr7_project(spec=…)` 支持 `FP0R16`（C10/C14/C16）、`FP0R_C32`、`FP0R_T32`、`FP0R_F32`、`FP0R_C32CTT23` 和 `FP_XH_T`。先看 `get_gr7_native_status()` 的 `creation_backend_available`。完整文件生成流程见[GR7 工程与网络编辑](gr7-020.md)。

本轮用[整机测试脚本](../examples/verify_v020.py)对每组机型执行 PB 增删、克隆、改名、重排、启停、跨块移动和嵌套支路编辑。每份副本回读得到 3 个 PB、8 个网络、45 步，原始文件保持不变。此项检查验证的是文件内容。IDE 打开和导入的证据见表中第 4 项。

- `get_gr7_program(include_spec=true)` 只在整份工程除三个时间字段外均能重建时返回 `spec`、`plan_sha256`。额外设置、局部表或不可重建设计会令导出停止。
- `get_gr7_program(include_control=true)` 列出控制引用组。使用 `can_renumber=true` 的引用，向 `set_gr7_operand` 传入 PB 名称、网络号、字偏移、`index=1`、`linked_control=true`、新编号字符串以及当前文件摘要。编号范围为 0 至 255。已有编号、引用不完整和未核实的网络会阻断操作。
- 对 `get_gr7_network` 中 `drawing_editable=true` 的零步保留绘图元件，可用 `set_gr7_device(drawing_only=true)` 替换普通 R 地址。用 `transfer_gr7_networks` 移动支持的保留绘图需要显式指定 `allow_relocation=true`。
- 对已经导入 Pro7 的 `.pro`，用 `get_gr7_network` 返回的 `row`、`column` 和 `network_sha256` 修改 `device_editable=true` 的元件。`expected_sha256` 使用网络摘要。每次编辑后刷新摘要，最后 `preview_changes` 和 `save_project` 另存副本。

### 单个 PB 的离线跟踪

调用 `inspect_gr7_program_body` 并传入以下 JSON。输入也可以选用已打开文件的 PB 名称或独立的 `body`。

```json
{
  "view": "trace",
  "bit_values": {"X0": true},
  "dt_values": {"DT10": 41},
  "networks": [
    {"stages": ["X0"], "outputs": [{"function": "F22", "operands": ["DT10", "K1", "DT11"]}]},
    {"stages": [{"compare": ">", "bits": 16, "left": "DT11", "right": "DT10"}], "outputs": [{"coil": "Y1"}]}
  ]
}
```

按网络和程序步顺序跟踪常开、常闭、串并联、OT、SET 和 RST。显式提供 `dt_values` 时，还可在有符号 16 位范围内跟踪直接 DT 字、K/H 常量、比较及 F0、F20、F22、F25、F27、F35。遇到数据缺失、溢出或未实现语义即停止。未模拟特殊标志、定时器、运动指令或跨 PB 的执行时序。`final_bits` 和 `final_dt` 仅表示本次内存结果。

运算顺序参考松下的 [F0 移动](https://infohub.industry.panasonic.eu/data/fpwin/en/topics/t-0000018437.html)、[F20](https://ac-blog.panasonic.co.jp/hubfs/PLC/FPWINPro_Programming_FPSigma_FPX_ACGM0132V20END.pdf#page=381)、[F22](https://ac-blog.panasonic.co.jp/hubfs/PLC/FPWINPro_Programming_FPSigma_FPX_ACGM0132V20END.pdf#page=385)、[F35](https://ac-blog.panasonic.co.jp/hubfs/PLC/FPWINPro_Programming_FPSigma_FPX_ACGM0132V20END.pdf#page=397)、[F25](https://ac-blog.panasonic.co.jp/hubfs/PLC/FPWINPro_Programming_FPSigma_FPX_ACGM0132V20END.pdf#page=406) 和 [F27](https://ac-blog.panasonic.co.jp/hubfs/PLC/FPWINPro_Programming_FPSigma_FPX_ACGM0132V20END.pdf#page=409)。[独立的 R 位模拟服务](mewtocol.md)使用另一套内存，两者不会自动交换状态。

## Pro7 变量交换

1. 打开已保存的测试工程。用 `export_variable_csv(name="GVL", dialect="pro7")` 预览一页，核对 `count`、`total` 和 `ide_import`。原生输出使用带 BOM 的 UTF-16LE、分号和七列无表头格式。`delimiter=","` 可切换分隔符。
2. 在副本模式中用 `save_variable_csv(name="Variables", owner="GVL", dialect="pro7", csv_sha256=…)` 写入新目录 `Variables/Variables.csv`。分页和分隔符参数沿用预览值。只保存当前页，不覆盖已有目录。
3. 将 IDE 导出的 CSV 放在授权目录中。用 `inspect_pro7_variables(owner="GVL", csv_path="Variables.csv", add_missing=true)` 预检，核对差异后用同样的参数和 `plan_sha256` 调用 `save_pro7_variables`。仅追加也可以使用 `inspect_pro7_additions` 与 `save_pro7_additions`。传入 `csv_path` 时省略 `variables_csv`。文件改动后需重新预检。

Pro7 中文版默认导出表头为“区段 1”至“区段 7”。按类别、名称、IEC 地址、FP 地址、类型、初值、注释的顺序读取。只支持 `VAR_GLOBAL`。IDE 导入会新建 `GVL`，如已有同名表，请给导入表改名后再编译。用 MCP 直接更新指定表可避免重复建表。

Pro7 可能导出编译器分配的地址。七列文件更新已有自动分配的变量时保留自动分配，并在 `preserved_auto_addresses` 提示。确需固定时用 `changes` 单独指定。新增变量会使用文件中的地址，应先核对预检结果。

## SFC、配置和降版

- 新建图的 `jump_scope` 默认为 `backward`，允许同一序列回跳。`sequence` 允许同一序列前跳，`choice` 还允许互斥选择分支间的标签跳转。并行分支的激活范围必须一致。见[测试图定义](../tests/test_sfc21.py)。
- `inspect_project_structure(view="configuration")` 只返回识别的配置节点与允许展示的元数据。`view="tasks"` 显示声明、周期、优先级和绑定。纯配置文件为只读。容器诊断可直接传入 `path`，无需先打开工程。
- FP-XH ET 和 FP0H ET 的 `network` 组增加字段 562、564、566、567。已验证的值分别为 `6.5 / 7.0`、`2.0 / 2.5`、`0.3 / 0.4`、`0.020 / 0.030`。`group="all"` 只用于查询。
- 降版前调用 `inspect_pro7_downgrade`，核对转换后的网络和阻断项。`save_pro7_downgrade` 单独保存，仍需在交付使用的 IDE 上重新全编译。

## 一次性启动授权

默认由操作员检查并确认每个启动提示。仅当用户已核对输入、用途和固定批处理任务时，可在启动**临时副本服务**时传入 `--approve-pro7-once OPERATION:SHA256`。不要存入客户端常驻配置。MCP 调用参数不能自行授予权限。

- 操作限 `compile`、`import_gr7`、`snapshot`、`export`，摘要使用输入文件的完整小写 SHA-256。授权只在该进程启动后的 5 分钟内有效，首个启动任务消耗授权。首个任务不匹配、包含外部库或已过期时回到人工确认。
- 最多等待启动阶段 15 秒。独占并核对固定脚本、输入副本、进程、路径、弹窗正文与按钮。发现多个弹窗、窗口变化或已有日志时不执行自动确认。
- `get_pro7_status(job_id=…)` 可查看 `startup_confirmation`。`manual` 表示交给操作员，`attempted` 或 `sent` 仅表示尝试或发出操作，最终状态、编译结果和回读证据见[离线 IDE 任务](pro7-automation.md)。
