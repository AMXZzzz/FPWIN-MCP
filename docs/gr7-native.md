# GR7 原生 .fpx 读写与复核

适用于 FPWIN-MCP 0.14.0。保留关闭的源工程，所有编辑在内存暂存，经预览后另存到新的目录。服务不连接 PLC。

## 先确定这台工作站能做什么

| 环境 | 可用功能 |
| --- | --- |
| 通用安装 | 检查 448 字节文件头、时间、文件与正文摘要，生成原样复核副本 |
| Windows，匹配的松下组件和 .NET Framework 4.x | 直接解码、检索及编辑下表范围内的普通 `.fpx`，全程无需打开 GR7、Pro7 或生成 `.pro` |
| 使用 `--fpx-profile` 的工作站 | 仅在[档案覆盖范围](gr7-portable.md)内读写，无需松下 DLL 或 C# 编译器。普通新文件通常需要参考机 |
| 需要生成 Pro7 工程 | 另行使用[导入和编译流程](pro7-automation.md)。转换稿使用 `LD_GR`，编号与原生视图可能不同，不能反向写回 |

原生 PB、程序字、网格、地址注释与分区偏移由 Python 解析和重建。未指定档案时，外层文件编解码依赖已安装的 Control FPWIN Pro 7.7.4.0 或 7.7.5.0 在标准目录下提供的 `Mak\mew_lib.dll`。两版分别核对已验证的文件哈希。GR7 单独安装、手册索引就绪或另一版同名 DLL 都不能保证可读正文。分发包不包含松下的 DLL、工程或手册。

运行 `get_gr7_native_status` 或检查 `--doctor` 输出的 `gr7_native`。在 `backend=panasonic` 模式下，`available=true` 表示已发现匹配的文件及 x86 C# 编译器。第一次读取正文时才会将随包提供的 `ProjectFileCodec.cs` 编译到临时目录，通过标准输入输出传递字节。桥接器不接受自定义 DLL 路径、密码或工程文件路径。缺少组件时可继续读文件头，也能查阅已有的 Pro7 转换稿。

按照[安装说明](../README.md)安装后，可直接在项目目录用随包的 `Parallel.fpx` 执行以下只读检查。该样本已有两个网络，后文需要空白工程的写入示例须另备空白测试文件。

```powershell
$python = ".\.venv\Scripts\python.exe"
& $python -I -X utf8 -m fpwin_mcp --root ".\demo" --read-only --doctor
& $python -I -X utf8 .\examples\pro7.py ".\demo\Parallel.fpx"
```

第二条命令通过本地 MCP 会话读取程序概要。不要附加 `--action import`，该选项会改用 Pro7 的转换流程。

## 查询原生程序

1. 用 `open_project` 打开 `{"path":"Parallel.fpx"}`。此时仅检查文件头和长度。`sample_plc_hint` 是样本匹配提示。
2. 调用 `get_gr7_program`，确认 `language="FPX"` 和 `program_decoded=true`。结果包含原生 PB 的名称、启用状态、步数、网络数、图元与 F 指令统计。无程序步的网络仍可能含有图元。
3. 用 `list_ladder_networks` 传 `{"name":"#1"}` 查看第一个 PB。也可使用唯一的 PB 名称。`#1` 表示原生目录的第一项，其名称可以是 `PB2`。
4. 用 `get_gr7_network` 传 `{"name":"#1","number":1,"include_wires":false}` 读取图元、行列、地址、三套注释及读写标志。设为 `true` 可同时查看空格和导线。`series` 用于简单串联。`topology` 返回能精确重建的条件段和分支。两者都为空时不允许整网替换。
5. 用 `get_gr7_steps` 传 `{"name":"#1","number":1,"offset":0,"limit":100}`。`step` 从 PB 的第 0 步起计，`word` 是 16 位程序字。`cells` 只列网格明确关联的图元，`word_in_cell` 是当前字在该图元中的偏移。保留未知程序字，未识别的指令仍需用 GR7 核对。
6. 用 `get_gr7_instructions` 传 `{"name":"#1","number":1,"include_flow":true}` 查看指令、边界和各输出依赖的条件。见[条件关系和操作数](gr7-portable.md)。
7. 用 `search_gr7_devices` 传 `{"query":"R1","usage":"contact"}` 查询显式引用。可按地址、操作数、注释检索。用途还包括 `coil`、`argument` 和 `unreferenced`。最后一项表示未找到显式引用，不能据此判断地址可删除。

PB 序号、网络号、行号和列号从 1 开始。`offset` 从 0 开始，分页列表按 `next_offset` 继续。工程文本与注释均作为数据处理。

`step_coverage` 按程序字统计覆盖情况。非空样本的 6,524 个程序字中，5,959 个由网格直接引用，565 个没有图元引用。后者依据分支形状和位置标注为 `inferred_stack`。栈指令助记符见[松下 FP0R 指令手册第 2 章](https://industry.panasonic.eu/storage/custom-upload/Factory%20%26%20Automation/PLC/Manuals/mn_fp0r_cpu_programming_pid_en.pdf#page=18)。字码映射来自样本推断，保留 `word` 供核对。重建时从助记符生成栈指令并比对完整程序。未匹配的字标为 `raw`。`grid` 表示图元有明确引用，仍可能缺少具体指令语义。

## 在空白测试工程暂存一行

使用副本模式，指定独立的 `--output` 目录。先确认第一个 PB 已启用，第一行的 `series` 为 `{"contacts":[],"coil":""}`。以下示例只使用内部继电器。参数里的占位符替换为上一步实际返回值。

| 顺序 | 工具 | 参数 |
| --- | --- | --- |
| 1 | `set_gr7_parallel` | 生成串并联、嵌套条件、共用母线以及多组输出 | 空白或能精确重建的普通网络，最多 9 列条件、32 行 |
| `copy_gr7_network` | 从同一 PB 重组指令并复制网格到空网络 | 排除未识别指令和跨网络控制指令。保留原地址 |
| `set_gr7_operand` | 按首字偏移和操作数序号更改同类同宽 DT、K、H | 仅限 `editable_operands` 列出的字段 |
| `set_gr7_rung` | `{"name":"#1","number":1,"contacts":["R1","/R2"],"coil":"R3","expected_sha256":"<get_gr7_program 的 sha256>"}` |
| 2 | `set_gr7_device` | `{"name":"#1","number":1,"row":1,"column":10,"address":"R4","expected_sha256":"<步骤 1 的 sha256>"}` |
| 3 | `set_gr7_io_comment` | `{"address":"R1","comment":"MCP离线测试","expected_sha256":"<步骤 2 的 sha256>"}` |
| 4 | `preview_changes` | `{}` |
| 5 | `save_project` | `{"name":"GR7_review","diff_sha256":"<步骤 4 的 diff_sha256>"}` |
| 6 | `verify_saved_project` | `{"path":"<步骤 5 的 path>"}` |

编辑参数使用**当前整份文件**的摘要。查询网络返回的 `project_sha256` 可用，`sha256` 只标识该网络。每次暂存后摘要会改变。需放弃草稿时调用 `discard_changes`。源文件在外部被改动、已有同名目录、摘要过期或程序步与网格不符时，保存会被拒绝。

本例写出的三个程序字为 `A901 4902 C904`。重新查询时应得到常开 `R1`、常闭 `R2` 和普通线圈 `R4`。写回后请在支持该机型的 GR7 中打开另一份副本，离线核对、转换和保存，保留首次输出用于比较。

## 支持边界

| 操作 | 已支持 | 限制 |
| --- | --- | --- |
| `set_gr7_parallel` | 生成串并联、嵌套条件、共用母线以及多组输出 | 空白或能精确重建的普通网络，最多 9 列条件、32 行 |
| `copy_gr7_network` | 从同一 PB 重组指令并复制网格到空网络 | 排除未识别指令和跨网络控制指令。保留原地址 |
| `set_gr7_operand` | 按首字偏移和操作数序号更改同类同宽 DT、K、H | 仅限 `editable_operands` 列出的字段 |
| `set_gr7_rung` | 原生普通空行或完全匹配的单行 R 串联网络。1 至 9 个常开或常闭触点与一个普通 R 线圈 | 不增加、删除 PB 或网络，不覆盖分支、指令或非标准网格 |
| `set_gr7_device` | 已验证单步编码的 X/Y/R 触点或普通线圈。只改指定格及对应程序字 | 目标须同类，且 `editable=true`。拒绝禁用 PB、共用程序步、扩展操作数等 |
| `set_gr7_io_comment` | 新增或替换 X/Y/R 地址第一套非空注释，保留第二、三套 | 最多 32 个 UTF-16 单元，不含控制字符 |
| 检索 | 支持识别常开、常闭、边沿、普通及置复位线圈、部分 F 指令和操作数 | 不推测未知图元、隐式地址、间接寻址范围或设备执行结果 |

简单串联、单格替换和地址注释的写入范围为字编号 0 至 99，位编号 0 至 F，零字号省略。例 `R0`、`R1A`、`X2`。实际可用点位由目标机型决定。受保护文件、未知目录布局、FP7、任意助记符汇编、任意网格重排及硬件配置改写均未开放。

## 复核字段和实测结果

两种空白样本还通过了 27 步并联副本的 GR7 再保存测试。非空样本逐网复核结果和完整限制见[指令与分支验收](gr7-portable.md)。

原生编辑的 `review.json` 使用版本 4，记录摘要和操作类型，不保存梯形图或注释正文。`same_binary` 检查文件字节。`same_program` 比较 PB 记录、程序步和网格。`same_address_comments` 按地址比较三套文本。`changed_sections` 忽略已知绝对指针的重定位，保留分区内记录顺序。分区 2、3、40、61 分别对应 PB 信息、程序步、网格和注释相关数据。GR7 再保存后可能出现 `changed_sections=[61]` 且 `same_address_comments=true`，此时还需查看该分区是否有其他变化。用 `create_review_copy` 生成的原样副本仍使用版本 3，`same_program` 为 `null`。

| 文件头代码 | 样本 | 本次验证 |
| --- | --- | --- |
| `00c8004a` | FP0R C32CTT23 | 原生写入上例，GR7 2.21 显示 3 步和中文注释，再保存后程序一致，344 条注释内容一致 |
| `006400a5` | FP-XH C30T、40T、60T 组 | 相同流程通过，423 条注释内容一致 |
| `006400ae` | FP-XH C40ET、C60ET 组 | 非空副本解析出 19 个 PB、480 个网络、6,524 个程序步及 1,593 条注释记录。单点替换与更新注释通过文件回读。当前 GR7 2.21 对原样副本和改写副本均报不支持此机型，尚待兼容版本验收 |

上述结论仅覆盖实测样本。未进行 PLC 连接、下装或运行验证。表中的内容一致结论也不代表程序已经编译通过。
