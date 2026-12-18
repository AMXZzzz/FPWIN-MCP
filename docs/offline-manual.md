# FPWIN-MCP 0.11.1 本机知识库

将松下安装目录里的 Pro7 HTML 帮助和 GR7 PDF 操作指南索引到本机 SQLite 数据库。两类资料可单独使用。设备支持判断只读取 **Pro7 的两张官方机型表**。GR7 指南用于检索和定位原文。

## 安装和更新

Windows x64、Python 3.12 的离线安装包包含建库程序和依赖。每位工程师在自己的电脑运行安装程序，使用自己安装的产品资料。安装目录可含空格和中文。

```powershell
py -3.12 .\install.py --root "D:\PLC\工程" --read-only
```

安装程序在常用 Panasonic 安装目录查找手册，完成后显示产品、语言和数量。本机缺少资料时保留工程服务。`--skip-index` 可保留已有索引并跳过自动建库。命令行独立建库无需打开工程。

```powershell
$python = ".\.venv\Scripts\python.exe"
& $python -I -X utf8 -m fpwin_mcp --build-index
& $python -I -X utf8 -m fpwin_mcp --index-status
```

在非默认位置安装时，可明确指定一个或两个来源。`install.py` 和 `--build-index` 都接受下面的目录参数。每次完整重建只保留本次选择的来源。不指定目录时自动查找两种产品。

```powershell
& $python -I -X utf8 -m fpwin_mcp --build-index --help-dir "D:\Panasonic\Control FPWIN Pro 7\OfflineHelp" --gr7-dir "D:\Panasonic\FPWIN GR7"
```

| 参数 | 可选来源 | 文件范围 |
| --- | --- | --- |
| `--help-dir` | Pro7 安装目录、`OfflineHelp`、`src/data/fpwin`、语言目录或其 `topics` | `zh/topics/t-*.html`、`en/topics/t-*.html`，从 `toc.html` 识别版本 |
| `--gr7-dir` | FPWIN GR7 安装目录 | `GR7CHS.pdf`、`GR7ENU.pdf`，记录封面手册编号及原 PDF 页号 |
| `--manual-index` | 文件名以 `.sqlite3`、`.sqlite` 或 `.db` 结尾的本地路径 | 安装、建库、查询状态及启动 MCP 时指向同一文件。交给安装器后会写入两种本地配置 |

默认虚拟环境路径为 `.venv/share/fpwin-mcp/manual.sqlite3`。建库时先在同一磁盘生成新文件，校验表格、数据库完整性和元数据后再替换旧库。重建失败不覆盖旧库。请保留磁盘空间供新旧两个文件同时存在。使用中遇到 Windows 文件占用错误时，待查询结束再重建。

服务只读打开索引。客户端无法通过工具指定任意手册路径、建立索引、下载文件或执行手册示例。安装包和 Git 中均不包含用户工程、索引或厂商资料。检索结果含路径、正文片段和必要时的程序名称，使用外部客户端前请确认可发送的内容。

## 从结果回到原文

先调用 `get_manual_status`。`ready` 表示本机索引可打开。`languages` 为 Pro7 各语言的版本、主题数、表覆盖和缺页，`gr7` 为 GR7 手册编号、总页数、可检索页数和文件指纹。若当前只安装 GR7，Pro7 机型工具会说明缺少表格。升级、移动或替换手册后应重建，`rebuild_recommended` 仅按文件存在性、Pro7 目录版本或 GR7 修改时间提示。

| 操作 | 工具 | JSON 参数 |
| --- | --- | --- |
| 查找 GR7 项目保存格式 | `search_manual` | `{"product":"gr7","language":"zh","query":".fpx"}` |
| 读中文 GR7 操作指南第 20 页 | `get_manual_topic` | `{"topic_id":"gr7-zh-p0020"}` |
| 查 Pro7 的 GR7 导入限制 | `get_manual_topic` | `{"topic_id":"t-0000036458","language":"zh"}` |
| 检索串口设置 | `search_manual` | `{"product":"pro7","query":"COM1 站号"}` |
| 查完整机型名 | `list_plc_types` | `{"query":"FP-XH"}` |
| 查指令及参数 | `get_instruction` | `{"name":"F385_Positioning_WriteData","plc":"FP-XH C60T"}` |
| 读上一步返回的示例 | `get_manual_topic` | `{"topic_id":"t-0000018942","section":"st","language":"zh"}` |
| 核对一条指令 | `check_instruction_support` | `{"name":"F385_Positioning_WriteData_Backup","plc":"FP-XH C60ET"}` |
| 查系统变量或常量 | `get_system_variable` | `{"name":"sys_bIsFirstScan","plc":"FP-XH C60T"}` |
| 按原地址反查并核对目标 | `get_system_variable` | `{"name":"R9013","plc":"FP7 CPS31E"}` |
| 查系统寄存器说明 | `get_system_register` | `{"query":"通信模式"}` |
| 查当前工程字段并检索相关资料 | `get_system_register` | `{"field_id":"330"}` |
| 对当前快照检查目标机型 | `check_plc_compatibility` | `{"plc":"FP-XH C60ET","issues_only":true}` |

- `language` 支持 `auto`、`zh` 和 `en`。默认优先使用中文机型表，全文检索同时查可用语言并按主题去重。`product` 适用于全文检索，可选 `pro7`、`gr7` 或 `all`。多关键词之间用空格，所有词均要命中。检索同时兼容部分通信术语，`query` 和 `original_query` 显示所用查询和原始输入。
- `search_manual` 每页最多 50 条，`get_instruction`、`get_system_variable`、`get_system_register` 每页最多 30 条。正文 `get_manual_topic` 按字符分页，最大 30000。用返回的 `next_offset` 继续。采用检索结果的 `topic_id`、`language` 定位详情。`uri` 指向来源，PDF 包含物理页码片段。页码、指令标识及示例段名均以各自安装版本为准。
- Pro7 的 `examples` 标出可读的代码段，例如 `st`、`ld`、`pou`。表格、公式、图片与 PDF 图形的完整排版需查看原件。GR7 不做 OCR。无可提取文本的页保留其物理页码间隔。全文检索使用 SQLite FTS5 trigram，缺少模块时退回子串检索。
- `get_system_registers` 读取工程的实际字段。单数 `get_system_register` 检索 Pro7 帮助，传 `field_id` 时附带当前工程字段。纯数字查询只返回正文明确标注的硬件寄存器编号。工程内部 ID 与硬件编号分开处理，不从关键词命中推断二者相等。
- `get_instruction("F385")` 可能命中多条，传全名才可准确核对。按地址反查时，`address_matches_target` 表示原地址是否也适用于目标机型。`addresses` 为明确的地址，`values` 为常量数值，`matches` 保留原始标记及例外。

## 解读机型检查

原生工程默认使用工程内的 PLC 名称。ASC 或 ZIP 缺少目标机型，调用者需给出 `plc`。名称不唯一时，使用 `list_plc_types` 返回的完整名称。普通模式和兼容模式可能有不同结果。

| 状态 | 含义 |
| --- | --- |
| `available` | 官方表标注可用，或指令组的已确认例外未排除该型号 |
| `excluded` | 例外说明明确排除该子型号 |
| `compile_only` | 官方表为 Δ，不能从指令窗格选择，允许编译 |
| `conditional_address` | 系统变量的空心圆有地址范围条件，需核对 DT9000 或 DDT9000 开始的地址区 |
| `review` | 限定条件不明确，或存在多个可选地址或值 |
| `not_listed` | 表格对应栏为空，需结合目标 CPU 手册复核 |
| `unknown`、`ambiguous` | 无准确条目或编号有多个候选。不要推断可用性 |

`check_plc_compatibility` 使用当前暂存快照，按名称去重并提供引用次数和前 12 个位置。可用 `name` 限定对象，`include_libraries=false` 跳过库内对象的正文。`issues_only=true` 保留需核对的状态与跨机型地址或数值变化，`counts` 仍统计全量。`unrated_operators` 列出表外的常见 IEC 运算符。结果只覆盖可辨识的 ST 直接调用、LD 函数和功能块、系统变量及初值中的引用。动态调用、间接寻址、原始设备地址、硬件资源、配置和执行时序需另行核实。

**实测基线**　Pro7 7.7.4.0 中英文共 6907 个主题文件。每种语言的机型表各含 22 组、44 个机型条目、1188 条指令、2180 个系统变量或常量。两种语言均缺少 `sys_wSDCardRecognitionErrorCode` 的详情页 `t-0000026785`，工具保留表格结果并返回 `detail_available=false`。`CTU` 的表格只给出空心圆，缺少例外说明，保留为 `review`。GR7 指南 WUMC-FPWINGR7-01 和 WUME-FPWINGR7-01 各 164 页，分别有 161、160 页可检索文字。手册编号与 GR7 可执行程序版本分别记录，旧版指南的适用范围需结合安装版本判断。
