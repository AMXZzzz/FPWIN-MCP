# 从工程树到新增程序

无需模板时请看[从空目录新建工程](new-projects.md)。已有工程的例子在仓库根目录使用 `demo/Mixed.pro`。这是一个可在 Pro7 7.7.5 中打开的测试工程。下面的操作不会连接 PLC。所有新增都写入副本，原件和已有编译缓存不会被当作新编译结果。

## 先看工程结构

只想查工程结构时，可使用 Python 3.11 及以上版本直接运行下列命令，无需安装 MCP 依赖。启动 MCP 服务仍需按 [README](../README.md#快速安装) 安装依赖。

```powershell
py -3.12 -X utf8 -S -m fpwin_mcp.structure demo/Mixed.pro --view tree
py -3.12 -X utf8 -S -m fpwin_mcp.structure demo/Mixed.pro --view tasks --limit 2
py -3.12 -X utf8 -S -m fpwin_mcp.structure demo/Reference.asc --view source --name FB_Count
```

| AI 可调用的工具 | 返回内容 |
| --- | --- |
| `inspect_project_structure` | 用 `view` 选择 `overview`、`tree`、`tasks`、`objects`、`variables` 或 `source`。任务包括未绑定项、优先级、触发条件和程序顺序 |
| `get_dut_structure` | 按字段路径展开嵌套结构体，保留数组边界。标记递归引用、名称冲突和深度限制 |
| `get_sfc_chart` | 返回步、动作、转移、分支、跳转及前后步。`transitions_only=true` 仅列转移，`linked` 表示前后步已关联，`body_resolved` 只指独立正文，判断条件来源应读 `condition.kind` |

传入 `path` 时直接检查磁盘文件，不改变当前会话。省略路径时读取已打开的工程。旧版 6.00.00 或含 IL 的原生工程可直接传路径查询。已识别的 7.x SFC 可用 `open_project` 打开，使用[专用图形预检与保存工具](native-edits.md#修改-sfc)。用 `name="#编号"` 消除同名歧义。对于有 `body_id` 的条件或动作，可通过 `view="source"` 和对应的 `#编号` 读取已识别的正文。`offset` 从 0 开始。

在本机安装的 27 份 6.00.00 示例中，读到 39 个 PRG、22 个 FB、23 个函数、12 个 DUT 和 28 份 GVL。4 张 SFC 有 89 个元素，29 条转移均能关联前后步，其中 22 条使用独立条件正文，7 条直接引用程序头里唯一同名的 `BOOL` 变量。后者符合[松下对 SFC 转移条件的说明](https://infohub.industry.panasonic.eu/data/fpwin/en/topics/t-0000014975.html)。

`body_resolved=false` 时仍要读 `condition.kind`。`variable`、`address`、`constant` 分别表示变量、直接地址和布尔常量。`unresolved` 表示无法确定，不能推定恒真。`unresolved_conditions` 统计整张图中未解析的条件数。

一份旧版 SFC 副本在 Pro7 7.7.5.0 升级保存后仍保留旧版正文格式，复核了全部 52 个元素与 16 条转移。新版正文格式仅有合成样本回归。上述示例未随项目分发。

v0.18.0 支持[原生 LD、FB、FUN、DUT 新增，跨工程复制及声明更新](native-edits.md)。下文的 `programs` 和 `variables_csv` 旧参数仍然有效。

## 预检新增计划

通过 `open_project` 打开 `Mixed.pro`，调用 `inspect_pro7_additions`，参数如下。

```json
{
  "programs": [
    {"name": "DemoStep", "code": "G_Demo := 7;\r\n", "externals": ["G_Demo"]}
  ],
  "global_variables": [
    {"name": "G_Demo", "type": "INT", "initial": "0", "comment": "测试"}
  ],
  "bindings": [
    {"task": "Programs", "program": "DemoStep"}
  ]
}
```

1. 检查返回的 `programs`、`global_variables`、`bindings` 与 `unbound_new_programs`。工具在内存中构建并复读候选工程，未写文件。
2. 确认后把同一组参数交给 `save_pro7_additions`，再添加副本名 `name="DemoAdded"` 和预检返回的 `plan_sha256`。副本模式需要 `--output`。计划或原件变化会阻止保存。
3. 用 `verify_saved_project` 检查返回的 `path`。当前会话仍指向原件。打开新副本，核对 `Programs` 中的次序为 `Program_1`、`DemoStep`，检查 `DemoStep` 程序头中有 `VAR_EXTERNAL G_Demo`。
4. 在 Pro7 执行“编译全部”，或按[离线编译指南](pro7-automation.md)调用 `compile_project`。编译结果以新日志为准。

`programs` 只收 ST 正文，不包含 `PROGRAM` 包装。`externals` 必须明确列出引用的工程全局变量，写入器据此创建程序头中的外部声明。单独添加程序不会自动执行，已有未绑定的工程程序也可单独追加至已有任务。不能重复绑定、移动到其他任务或创建任务。

### 已有程序引用新变量

在新增参数中传入 `"external_variables": {"Program_1": ["DemoDT100", "DemoDT101"]}` 可向已有程序追加 `VAR_EXTERNAL`。需同时在 GVL 中声明这两个变量，或引用已有的全局变量。新程序仍使用各自的 `externals` 数组。追加声明本身不会替换程序里的直接地址。

安装本版后运行[可复现示例](../examples/native_program.py)。脚本先用 CSV 导入三个变量，暂时保留直接地址。再将内嵌 ST 中的 `DT100` 和 `DT101` 分别换成映射至 `%MW5.100` 和 `%MW5.101` 的变量，另存并回读。重复执行时需使用新目录。

```powershell
.\.venv\Scripts\python.exe -X utf8 examples/native_program.py --output .\work\Named
```

脚本返回 `verified=true` 时已通过文件检查。`compiled=false` 表示脚本没有启动 IDE。离线全编译时请选择输出目录中的 `DemoNamed/DemoNamed.pro`。

## 变量 CSV

`export_variable_csv(name="GVL")` 返回 CSV 文本、行数和总数。每页都含表头，合并时保留一个表头。格式为 UTF-8，兼容 UTF-8 BOM、逗号和双引号转义。可能被表格软件当作公式的文本会加前置单引号，回读时还原。

导入时可用下面的 `variables_csv` 代替上文的 `global_variables`，其余参数保持一致。传入 CSV 文本，不传磁盘路径。

```json
{
  "variables_csv": "name,type,initial,address,comment,scope\r\nG_Demo,INT,0,,\"测试,计数\",VAR_GLOBAL\r\n"
}
```

导出可选程序、DUT 或 GVL。本节新增接口只向一个已有的本地 GVL 追加 `VAR_GLOBAL`，默认目标名为 `GVL`，可传 `gvl` 指定。支持 `BOOL`、`INT`、`UINT`、`WORD`、`DINT`、`UDINT`、`DWORD`、`REAL`、`TIME`。初值使用字符串，地址可留空。固定地址须采用已识别的 IEC 形式，有重叠时拒绝新增。类型、初值合法性和目标机型容量仍需 IDE 全编译核实。

## 已验证范围

| 副本 | Pro7 7.7.5.0 离线编译 | 保存回读 |
| --- | --- | --- |
| 新增 ST 程序、全局变量、外部声明、任务绑定 | 0 错误，3 警告，42 步 | 程序、声明、任务与配置一致 |
| 通过 CSV 导入 33 个变量并新增程序和绑定，文件从 96 KiB 增长至 128 KiB | 0 错误，3 警告，133 步 | 33 个变量保留，中文名称和含逗号的注释一致 |
| 只改 COM1 站号、协议、波特率、IPv4 和 WR/DT 保持起点 | 0 错误，3 警告，35 步 | 六个字段、保持区镜像与程序一致 |
| 用同一应用的模板从 FP-XH C40ET/C60ET 迁至 C30T/P、C40T、C60T/P | 0 错误，3 警告，35 步 | 148 个目标系统字段与源程序改动保留 |
| 已启用 CH0，修改启动速度和第 1 张定位表的四项参数 | 0 错误，3 警告，35 步 | 3486 字节 PMX 区一致 |
| 公开示例生成的 `DemoNamed.pro`，三个变量、两个程序、内嵌 ST 使用命名变量 | 0 错误，0 警告，42 步 | 任务顺序与声明一致 |
| 综合副本，35 个全局变量、两个程序、命名变量、通讯、保持区和 PMX | 0 错误，0 警告，133 步 | 程序、声明、任务和配置一致 |

表中出现的三条警告均来自原 Demo 的 DT100 和 DT101 直接地址。7.7.4 兼容副本已通过文件级回读，仍需 7.7.4 IDE 验证。以上结果不涵盖实机运行、在线下载或通讯。

写入仅适用于已识别的对象表、声明表、正文表及其索引。一次最多处理 100 个新增项，实际数量受可用索引页限制。已识别的 FP-XH 和 FP0R 16k 布局可直接创建首个 PROGRAM，其他布局需要可核对的现有 PROGRAM 记录，外部库和旧工程只读。可在已识别的两层索引内拆分叶页。未知布局、超出两层容量或无法安全建立空闲记录索引时会拒绝写入。删除程序请用[重构预检](native-edits.md#重构和任务)。改写已有声明和 SFC 需使用各自的专用预检与另存接口。
