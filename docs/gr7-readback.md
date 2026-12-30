# 核对两份 GR7 工程

`compare_gr7_readback` 比较两份已经保存在本地的 `.fpx`。适合核对基准件和从 IDE 另存的副本，也可用于检查手工取得的读回件。两个路径都要在工作区允许的目录下，并配置能打开这两份文件的 GR7 文件后端。只读会话可用，当前打开的工程和未保存草稿保持原样。

## 给 AI 的任务示例

> 用 compare_gr7_readback 核对基准件和读回件。先报告机型、程序块顺序和启用标志。若程序字有差异，给出首个变化的 PB、网络、网内偏移和前后字值。单列布线、注释、时间和剩余分区变化。不要连接设备。

```json
{
  "reference_path": "baseline.fpx",
  "readback_path": "readback.fpx",
  "offset": 0,
  "limit": 50
}
```

文件名仅作示例。两侧的 `sha256` 对应整份文件。翻页时把 `next_offset` 作为下一次的 `offset`，直至它为 `null`。每次都会重新读取磁盘，若摘要发生变化，应从头核对。单页可取 1 到 500 行。

## 如何判断差异

从 [v0.22.0](v022.md) 起先看 `same_binary`，再看 `program_review.matching_pb_words_and_drawings`。后者按原位置核对机型、PB、启用标志、已有网络的程序字和网格，只接受读回件在块尾追加标准的单行零步空网。它不会把删网、插入中间空网、调整块顺序或未知启用状态算作通过。`extra_trailing_blank_count` 是总数，`extra_trailing_blanks` 最多列出 32 个位置。另查 `other_changed_sections` 与原有各项严格结果。程序匹配不能证明系统配置一致，也无法证明文件来自哪台 PLC。

| 结果字段 | 比较范围 |
| --- | --- |
| `same_profile` | 原生机型编码。型号文字仅为已知样本提示 |
| `same_pb_order` | 按位置比较 PB 主名称序列。改名、增删或换序均可改变结果 |
| `same_enable_flags` | 逐个比较 PB 原始的两字节启用标志。`[1,0]` 的 `enabled` 为 `null`，不能推断启用或停用 |
| `same_word_stream` | 只按文件顺序拼接所有程序字，忽略 PB 和网络边界 |
| `same_network_boundaries` | 比较 PB 数、每个 PB 的网络数、每网步数，含零步网络 |
| `same_program_words` | 按 PB 编号和网络编号比较程序字及以上边界。插入空网也会产生差异 |
| `same_grids` | 比较类型、标志、行数和图元。忽略网格头中重复的程序起始步和步数 |
| `same_program_sections` | 复用原生比较器对分区 2、3、40 的综合判断，包含 PB 记录和绘图 |
| `same_address_comments` | I/O 地址及特殊标记下的三组注释文本。单纯调整存储顺序不会改变此项 |
| `same_network_comments` | 按 PB 和网络号比较三组网络注释。遇到变动但无法解析的注释表且没有已知文本差异时返回 `null` |
| `changed_sections` | 比较各分区的内容和已识别指针的相对位移。分区整体搬移不计入变化，分区内 PB 起点或边界改变会单独报告 |
| `same_except_timestamps` | 排除文件头的三个时间槽后，比较其余文件头字节和完整存储正文的摘要。即使时间与未解释的字节同时变化，也不会判成仅时间不同 |
| `same_timestamps`、`same_timestamp_bytes` | 前者比较解析的日期时间，后者比较原始时间槽。空时间可能由连续短横线或零字节表示，两者的解析结果均为 `null` |

**先看程序字和网格各自的结果。** 只改布线时，`same_program_sections` 可能为 `false`，而 `same_program_words` 仍为 `true`。只改文件头时间时，`same_binary` 为 `false`，程序字和网格仍可完全相同。两个文件的机型或启用标志不同，即使程序字相同也应单独核查。

`first_difference` 是第一条差异记录，`first_program_difference` 专门指向首个程序字或网络边界变化。两者均独立于分页。PB、网络及图元行列从 1 编号，`word_offset` 从 0 计数，单位为 16 位程序字。加上相应一侧的 `step_start` 可得到 PB 内偏移。缺失网络或缺失字用 `null` 表示。

`counts` 统计全量差异。网络行里程序字、边界和网格变化可同时成立。`section` 行列出分区摘要，可能与前面的详细行对应。`total` 是全部差异行的总数。比较按原位置对齐，插入 PB 或网络可能引起后续多处差异。

## 定位插入、删除和重排

在原参数中增加 `"alignment_offset": 0`，即可保留按位置比较的全部结果，并获得独立的 `alignment` 报告。省略此参数时跳过额外计算。两个报告共用 `limit`，分页位置分别用 `offset` 和 `alignment_offset` 控制。要继续看对齐提示，将 `alignment.next_offset` 传回 `alignment_offset`。

对齐先按不区分大小写的 PB 主名称寻找两侧都唯一的块。仅在已配对的块内，用完整的 16 位程序字序列匹配唯一网络。程序字一致但布线不同会单独显示 `network_grid_changed`。零步注释网按三组注释文本匹配，其他空网按网格匹配。若某侧的注释表无法识别，两侧相关注释网都保留为未确认。

| `alignment.items` 中的 `kind` | 怎样读 |
| --- | --- |
| `pb_reference_only`、`network_reference_only` | 仅在基准侧找到。可能被删除、改名或修改 |
| `pb_readback_only`、`network_readback_only` | 仅在读回侧找到。可能为新增、改名或修改后的内容 |
| `pb_shifted`、`network_shifted` | 编号发生位移，已匹配记录的相对顺序保持不变 |
| `pb_reordered`、`network_reordered` | 与其他匹配记录的先后关系改变。交换的两端都会标记，不能推断操作者移动了哪一端 |
| `pb_metadata` | 同一主名称下的标签或启用标志有变化 |
| `pb_ambiguous`、`network_ambiguous` | 名称或内容重复，或缺少可靠标识。列出双方数量和各自前 6 个候选位置，跳过自动配对 |
| `skipped` | 对应 PB 超出额外计算预算，原位置报告仍可用 |

连续位移或换序按区间显示。`reference_position`、`readback_position` 是两侧从 1 开始的首个位置，`length` 为区间长度。网络行另列 `reference_pb` 和 `readback_pb`。例如在 4,096 个唯一网络前插入一个空网，按位置会看到 4,097 个网络差异。对齐提示仅有两行，分别标明读回侧第 1 网独有，原第 1 至 4,096 网整体移到第 2 至 4,097 网。

`alignment.total` 统计提示行。`alignment.counts` 中的位移和换序按涉及的记录数累计，歧义按组统计。`alignment.complete` 为 `false` 时检查 `ambiguous` 与 `budget_exhausted`。预算按两侧合计，每对 PB 最多 65,536 网，本次对齐最多 131,072 网，程序字、网格和网络注释表合计最多 64 MiB。超限时跳过整对 PB，避免只取其中一部分造成误配。对齐结果只用于辅助定位，不改变顶层的程序字、启用状态、机型等比较结论。

工具不会访问 PLC。它无法确认文件来源、是否对应当前在线程序、下载后能否恢复，或两份程序的运行行为是否相同。测试使用[独立合成样本](../tests/test_gr7_readback.py)。

## 一条命令复核两份文件

在仓库根目录使用已安装项目依赖的 Python 运行[只读复核脚本](../examples/verify_gr7_readback.py)。将示例路径替换为两份本地文件。需要指定本地 FPX 文件后端档案时，加上 `--fpx-profile <档案路径>`。

```powershell
python -m examples.verify_gr7_readback A.fpx B.fpx --ide-steps 8169
```

Windows 免安装包可在含有 `runtime` 的目录中运行 `.\runtime\python.exe -I -B -X utf8 .\examples\verify_gr7_readback.py A.fpx B.fpx`。

脚本启动只读 MCP 会话，调用 `compare_gr7_readback` 并启用 `alignment_offset=0`。随后分别读取两份工程的 `get_gr7_program`，按 PB 编号调用 `inspect_gr7_program_body`，将导出的程序段和绘图段在内存中重新解析、重建并核对摘要。结束时再次核对文件摘要。输出的 JSON 不含文件路径、PB 名称、注释、程序字值或网格明文。

| 退出码 | `status` | 含义 |
|---|---|---|
| 0 | `match` | 各 PB 两段均可逐字节重建，比较器未报告时间戳以外的差异 |
| 1 | `different` | 报告了程序、机型、配置、网格、注释、其他分区或文件结构差异 |
| 2 | `unverified` | 复核未完成，例如文件后端不可用、读取期间内容变化或某个 PB 无法逐字节重建 |

`timestamps` 单独列出两份文件的时间。`timestamps.same_bytes` 可识别空时间的不同存储形式。查看 `same_binary` 可判断整份文件是否逐字节相同。脚本只有在 `same_except_timestamps` 为真且各 PB 通过复核时才可能返回 `match`。`other_changed_sections` 列出程序与注释分区之外发生变化的分区号，不推测未知分区的用途。`alignment` 的歧义或超预算提示只影响辅助对齐，按位置比较仍单独保留。

`raw_instructions` 是缺少识别结果的原始指令数。`structural_instructions` 表示只能核对结构的指令数，即使原始未知数为零也不能据此确认运行行为。`zero_step_networks` 统计所有零步网络，`zero_start_networks` 是其中实际偏移非零、存储起始步为零的条目。

`--ide-steps` 可省略。`ide_minus_pb_steps` 只计算手工提供的 IDE 报数减去对应文件的 PB 程序字总数，不影响退出码。`ed_instructions` 统计已解码的 ED 数量，`ends_with_ed` 检查每个 PB 最后一个有程序字的网络是否以 ED 结束。不会因差值自动补入 ED。工具不启动 IDE，也不推断差值来源或实机等价性。
