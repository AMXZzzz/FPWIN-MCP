# GR7 原生 .fpx 读写与复核

当前版本见 [v0.21.0 工程复核与仿真](v021.md)。另见 [v0.20.0 从零创建完整工程、PB 增删改和复杂支路编辑](gr7-020.md)。使用步进和子程序时，参阅 [dev5 步进、子程序与局部仿真](v021-dev5.md)，了解已核实的 `NSTL`、空 PB 保护、定点改址和仿真边界。

## 0.21.0.dev4 的 GR7 读取兼容性（历史版本）

先用 `open_project` 打开普通 `.fpx` 副本，再用 `get_gr7_program` 读正文。若服务由虚拟环境启动，请核对 MCP 握手返回的版本。更新源码后，已安装的服务需要同步更新并重新连接。

| 读到的内容 | AI 应怎样处理 |
| --- | --- |
| `padding_bytes=0` 或 `16` | 正文正好对齐时，两种文件都能读取。仍核对实际长度、补零内容、分区指针和回编码结果。 |
| `enabled=null` 和 `enable_flags=[1,0]` | 该块的启用状态待核实。按 `#序号` 或名称查网络、指令和注释。整份工程只读，`read_only_reason` 会说明原因。不能将该块默认为停用并继续整机仿真。 |
| `comment_records` | 总数包含普通地址注释 `address_comments` 和特殊注释 `special_comments`。用 `search_gr7_devices` 省略 `usage`，按文字或 `#类别/65535/编号` 查特殊注释。不同类别允许同号，记录键不代表物理地址。 |
| `structural_networks` | 至少有一条指令仅核对了编码结构。查 `get_gr7_instructions` 中的 `structural_only`。这些网络不提供执行条件图或操作数编辑。 |
| `unknown_instruction_networks` | 至少有一条指令仍保留为 `raw`。检索原始程序字时用 `get_gr7_steps`。 |

dev4 补充步进起点、目标、区域结束、区间清除以及 ALT 和 NOT 的只读结构。旧标记 `NSTL/NSTP` 仅表示识别出目标编号。dev5 在原版 GR7 复核了样本中的 `NSTL`，尚未覆盖 `NSTP`。助记符含义可参照[松下指令手册第 5 章](https://mediap.industry.panasonic.eu/assets/custom-upload/Factory%20%26%20Automation/PLC/Manuals/mn_fp0r_cpu_programming_pid_en.pdf#page=124)。二进制布局依据样本逐字核对。dev4 新增 I1、I2、I3、I6、I7、I8 变址 DT 及符号扩展的 16 位负 K 常量识别。

可用 `python examples/verify_gr7_blocks.py "Example.fpx"` 进行只读复核。脚本将每块的图元与指令顺序重新组装，再对比程序字和网格摘要。`verified=true` 只证明各块的这两段数据可以复原，不保证完整工程可写、能编译或在 PLC 上运行。合成回归样本见 [test_fpx_variants.py](../tests/test_fpx_variants.py)。

## 独立 PB 和整段编写

v0.20.0 无需安装松下软件即可将 [process.json](../examples/process.json) 的整个数组作为 `inspect_gr7_program_body` 的 `networks` 参数。传 `include_bytes=true` 可得到 `body.code_hex` 和 `body.drawing_hex`。它们是单个 PB 的程序与网格记录，网格指针以本段起点为 0，未包含机型、注释和文件外层。把 `body` 传回同一工具即可独立复读。`reassembled=true` 表示从网络定义或图元和助记符重新生成的两段字节完全相同。返回的原始字节包含程序内容，仅在需要时请求。

`view` 默认为 `networks`。查看单网时沿用同一份 `body` 或 `networks`，设置 `number` 并选择下列视图。`offset` 按当前视图的记录从 0 计数，`steps` 始终为整个 PB 的步数，`network.steps` 为所选网络的步数。

| 传给 `inspect_gr7_program_body` 的附加参数 | 使用 `process.json` 的预期结果 |
| --- | --- |
| `view="instructions", number=1, include_flow=true` | 18 条记录，4 个输出。F0 和 F22 分别位于偏移 28 和 33，共用偏移 27 的条件 |
| `view="steps", number=2, offset=1, limit=1` | PB 第 45 步关联第 2 网的 R30 常闭触点 |
| `view="cells", number=2` | 显示 R31、R30、R32 所在行列和接线标志，省略空白和导线 |

指令视图中 `instructions_reassembled` 只核对当前网络的程序字。`include_flow` 附带完整网络的条件关系，输出中的 `condition` 指向条件节点在网络内的程序字偏移。遇到未识别指令时保留原始字，`flow` 为 `null`。即使当前会话可写，这三种视图也不授予修改原工程的权限。

已装适用后端时，打开 [Process.fpx](../demo/Process.fpx)，仅传 `name="PB1"` 调用同一工具。比较两次返回的 `code_sha256` 和 `drawing_sha256`。在 GR7 2.21.0.0 重存的副本上，两项也一致。该测试的第 1 网含比较、并联触点、TMX、F0、F22 和 SET，共 44 步。第 2 网为 R31 与常闭 R30 串联，输出 R32，共 3 步。第 3 网为空，起始步为 47。

第二份合成副本保留前两网，在空行前插入 14 个含 DF 或 DF/ 的数据运算网络。GR7 2.21.0.0 显示 PB1 共 208 步，重存后 17 个网络的程序字、网格和注释均未变，文件仅保存时间不同。源码中的 `tests/test_gr7_layout.py` 按该副本的两段摘要核对重建结果。这组输入仅用于格式测试，未验证寄存器初值和运行逻辑。

### 复原复杂图形

1. 在 `networks`、`layouts`、`body`、已打开工程的 `name` 中只传一项。先用默认视图检查 `simple_networks` 和 `layout_networks`。前者可用常规网络定义表达。后者需要保留元件位置、接线和指令执行顺序。
2. 遇到 `definition=null` 时改用 `view="layouts"`，省略 `number`。按 `next_offset` 取完全部页，按网号依次收集每一项的 `layout`。如果有一项为空，记录网号并停止重建，不要补空行。
3. 用该数组作为 `layouts` 再调用一次。比较 PB 的步数、网络数、`code_sha256` 和 `drawing_sha256`。单个数据段最多 2 MiB。活动网络按图元和有序助记符生成程序字、首步和跨度。零步特殊图保留原标记及已有的图形引用，禁止给它添加执行指令。

`reassembled` 核对字节，不能证明所有指令的运行语义或当前 CPU 可执行。整组 `layouts` 可用于独立 PB。普通网络能逐字重建时，单网可通过 `{"layout":...}` 写入工程。编辑工程时仍按下列范围操作。

在安装了适用文件后端的电脑上，可从项目根目录运行 [verify_gr7_blocks.py](../examples/verify_gr7_blocks.py)。脚本以只读模式访问文件，只打印数量、摘要核对结果与未支持的网络号。

```powershell
.\.venv\Scripts\python.exe -I -X utf8 .\examples\verify_gr7_blocks.py .\demo\Process.fpx
```

本地一份获授权的非空样本包含 19 个 PB、480 个网络和 6,524 步。全部 PB 用图元和 2,878 条指令记录重建后，两段摘要均相同。340 个有程序步的网络中 226 个可用常规网络定义表达，114 个需要完整布局。其余 140 个为 21 个普通空行和 119 个零步特殊图。该文件未随包分发。样本结果不能推算为 GR7 全指令覆盖率。

### 只复原结构的 F 指令

对名称表中的 97 个额外 F 编号，独立 PB 可从图元、助记符及 `padding_count` 还原指令与填充字。见到 `structural_only=true` 时，原样保留该标记及填充数量。`structural_networks` 统计依赖这种布局的网络数，已用每个编号的有填充与无填充合成记录核对。编号、操作数数量、字节或图元不符时不能复原。

PB 的 `reassembled=true` 可以与单网的 `instructions_reassembled=false` 同时出现。前者确认字节匹配，后者表示缺少指令语义证据。该网不提供执行条件图，不能用这种布局改写 `.fpx`。这组测试未经过 IDE 或 PLC。

### 在副本中插入或替换

先用 `get_gr7_program` 确认 PB 名称和旧网络数。`splice_gr7_networks` 的 `name` 选 PB，`number` 从 1 开始，`remove_count` 选从此处移除的网络数。`networks` 接受串联、并联和 `{}` 空行的混合列表。移除 0 网表示插入，移除整个 PB 的旧网络可重写程序，传空列表可只删除。单次最多新增 256 网，至少保留一网。摘要 `expected_sha256` 使用最新工程值。预览差异、另存后调用 `verify_saved_project`。

仅编辑已启用的 PB。混合 PB 默认采用 `fixed_positions=true`，原位替换需保留行数、步数和注释长度。可通过 `allow_relocation=true` 明确允许已验证的相邻图形记录原样移动，仍禁止覆盖停用绘图、仅能复原结构的指令或跨网络控制。

支持在条件段中使用 `{"edge":"DF"}` 或 `{"edge":"DF/"}`。输出可用 F0 把 K 常数送入 WR，或用 [F11_COPY](https://infohub.industry.panasonic.eu/data/fpwin/en/topics/t-0000018458.html) 将 K 常数复制到同类 DT 或 WR 的连续范围。F30、F31、F33 支持 DT 与 DT 或 K 运算并写入 DT，F39 支持 DT、K、DT。F311、F312、F313、F326、F328、F332 支持本版核对过的 DT 组合。具体 CPU 的指令集仍须核对。

## 编辑现有文件

适用于 FPWIN-MCP 0.20.0。保留关闭的源工程，所有编辑在内存暂存，经预览后另存到新的目录。服务不连接 PLC。

## 先确定这台工作站能做什么

| 环境 | 可用功能 |
| --- | --- |
| 通用安装 | 检查 448 字节文件头、时间、文件与正文摘要，生成原样复核副本 |
| Windows，匹配的松下组件和 .NET Framework 4.x | 直接解码、检索及编辑下表范围内的普通 `.fpx`，全程无需打开 GR7、Pro7 或生成 `.pro` |
| 使用 `--fpx-profile` 的工作站 | 仅在[档案覆盖范围](gr7-portable.md)内读写，无需松下 DLL 或 C# 编译器。普通新文件通常需要参考机 |
| 需要生成 Pro7 工程 | 另行使用[导入和编译流程](pro7-automation.md)。转换稿使用 `LD_GR`，编号与原生视图可能不同，不能反向写回 |

原生 PB、程序字、网格、地址注释与分区偏移由 Python 解析和重建。未指定档案时，外层文件编解码依赖已安装的 Control FPWIN Pro 7.7.4.0 或 7.7.5.0 在标准目录下提供的 `Mak\mew_lib.dll`。两版分别核对已验证的文件哈希。GR7 单独安装、手册索引就绪或另一版同名 DLL 都不能保证可读正文。分发包不包含松下的 DLL、工程或手册。

运行 `get_gr7_native_status` 或检查 `--doctor` 输出的 `gr7_native`。在 `backend=panasonic` 模式下，`available=true` 表示已发现匹配的文件及 x86 C# 编译器。第一次读取正文时才会将随包提供的 `ProjectFileCodec.cs` 编译到临时目录，通过标准输入输出传递字节。桥接器不接受自定义 DLL 路径、密码或工程文件路径。缺少组件时可继续读文件头，也能查阅已有的 Pro7 转换稿。

按照[安装说明](../README.md)安装后，可直接在项目目录用随包的 `Parallel.fpx` 执行以下只读检查。该样本已有两个带程序步的网络和一个空行。v0.20.0 支持[直接用该样本验证整段写回](offline-validation.md#可选的-gr7-文件写回)，后文需要空白工程的写入示例须另备空白测试文件。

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

`source=structural` 和 `structural_only=true` 表示网格、操作数与程序字一致，完整指令语义仍待验证。对 97 个 F 编号，解析器还会按[松下指令列表](https://infohub.industry.panasonic.eu/data/fpwin/en/topics/t-0000023258.html)及各条指令的参数表核对操作数数量并标注名称，覆盖数据交换、BCD 运算、字逻辑、移位和浮点运算等。例子包括 F17_SWAP、F60_CMP、F67_XOR、F100_SHR 和 F314_SIN。这些条目只读，不参与可编辑拓扑重建。编号不在名称表内时可只显示编号，程序字或已知参数数量不符时保留原始字。

对已转换的 `LD_GR`，`get_gr7_program` 的 `function_counts` 按图元名称中的 F 编号汇总，`instructions` 保留原名。用 `get_gr7_network` 查看可识别的 `pins`，每项保留转换器写出的标记 `code` 和引脚名 `name`，顺序与原始 `flags` 一致。用 `search_gr7_devices` 返回的 `reference.rect` 定位元件。引脚标记不能单独证明连线关系，原生和转换后的网络序号也可能不同。

`step_coverage` 按程序字统计覆盖情况。非空样本的 6,524 个程序字中，5,959 个由网格直接引用，565 个没有图元引用。后者依据分支形状和位置标注为 `inferred_stack`。栈指令助记符见[松下 FP0R 指令手册第 2 章](https://industry.panasonic.eu/storage/custom-upload/Factory%20%26%20Automation/PLC/Manuals/mn_fp0r_cpu_programming_pid_en.pdf#page=18)。字码映射来自样本推断，保留 `word` 供核对。重建时从助记符生成栈指令并比对完整程序。未匹配的字标为 `raw`。`grid` 表示图元有明确引用，仍可能缺少具体指令语义。

## 在空白测试工程暂存一行

使用副本模式，指定独立的 `--output` 目录。先确认第一个 PB 已启用，第一行的 `series` 为 `{"contacts":[],"coil":""}`。以下示例只使用内部继电器。参数里的占位符替换为上一步实际返回值。

| 顺序 | 工具 | 参数 |
| --- | --- | --- |
| 1 | `set_gr7_rung` | `{"name":"#1","number":1,"contacts":["R1","/R2"],"coil":"R3","expected_sha256":"<get_gr7_program 的 sha256>"}` |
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
| `set_gr7_parallel` | 生成串并联、嵌套条件、比较、共用母线及多组线圈、定时器和部分 F 指令输出 | 空白或能精确重建的普通网络，含输出共 10 列、最多 32 行。[参数与示例](gr7-portable.md#混合支路示例) |
| `copy_gr7_network` | 从同一 PB 重组指令并复制网格到空网络 | 排除未识别指令和跨网络控制指令。保留原地址 |
| `set_gr7_operand` | 按首字偏移和操作数序号更改同类同宽 DT、I0DT、I5DT、WY、WR、I、K、H、定时器编号 T 和 32 位 `float_bits:` | 仅限 `editable_operands` 列出的字段，整网须能重建程序字 |
| `set_gr7_rung` | 原生普通空行或完全匹配的单行 R 串联网络。1 至 9 个常开或常闭触点与一个普通 R 线圈 | 不增加、删除 PB 或网络，不覆盖分支、指令或非标准网格 |
| `set_gr7_device` | 更换已验证 X/Y/R/L/T 触点或 R/Y/L 线圈的同类地址，含 R 边沿及 R/Y 置复位 | 目标须 `editable=true`。拒绝禁用 PB、程序步重叠、地址与编码不符的图元。步数变化时还需完整重建网络 |
| `set_gr7_io_comment` | 新增或替换 X/Y/R 地址第一套非空注释，保留第二、三套 | 最多 32 个 UTF-16 单元，不含控制字符 |
| 检索 | 支持识别常开、常闭、边沿、普通及置复位线圈、部分 F 指令和操作数 | 不推测未知图元、隐式地址、间接寻址范围或设备执行结果 |

简单串联和地址注释的写入范围为字编号 0 至 99，位编号 0 至 F，零字号省略。例 `R0`、`R1A`、`X2`。单格替换沿用[并联网络的地址范围](gr7-portable.md)。更换地址时保留原触点或线圈模式。若程序步数不变，只改指定格及对应字，其他未知字原样保留。若程序步数改变，先核验 `topology`，再更新本网络后续图元的首字偏移及同一 PB 后续网络的起始步，并在回读时复核程序和网格。修改定时器编号不会联动修改其他 T 触点。

实际可用点位由目标机型决定。受保护文件、未知目录布局、FP7、任意助记符汇编、任意网格重排及硬件配置改写均未开放。

## 复核字段和实测结果

两种空白样本还通过了 27 步并联副本的 GR7 再保存测试。非空样本逐网复核结果和完整限制见[指令与分支验收](gr7-portable.md)。

原生编辑的 `review.json` 使用版本 4，记录摘要和操作类型，不保存梯形图或注释正文。`same_binary` 检查文件字节。`same_program` 比较 PB 记录、程序步和网格。`same_address_comments` 按地址比较三套文本。`changed_sections` 忽略已知绝对指针的重定位，保留分区内记录顺序。分区 2、3、40、61 分别对应 PB 信息、程序步、网格和注释相关数据。GR7 再保存后可能出现 `changed_sections=[61]` 且 `same_address_comments=true`，此时还需查看该分区是否有其他变化。用 `create_review_copy` 生成的原样副本仍使用版本 3，`same_program` 为 `null`。

| 文件头代码 | 样本 | 本次验证 |
| --- | --- | --- |
| `00c8004a` | FP0R C32CTT23 | 原生写入上例，GR7 2.21 显示 3 步和中文注释，再保存后程序一致，344 条注释内容一致 |
| `006400a5` | FP-XH C30T、40T、60T 组 | 相同流程通过，423 条注释内容一致 |
| `006400ae` | FP-XH C40ET、C60ET 组 | 非空副本解析出 19 个 PB、480 个网络、6,524 个程序步及 1,593 条注释记录。单点替换与更新注释通过文件回读。当前 GR7 2.21 对原样副本和改写副本均报不支持此机型，尚待兼容版本验收 |

上述结论仅覆盖实测样本。未进行 PLC 连接、下装或运行验证。表中的内容一致结论也不代表程序已经编译通过。
