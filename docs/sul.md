# Pro7 原生用户库 .sul

FPWIN-MCP 0.14.0 可独立读写未保护的 Unicode 用户库。可以从零创建，也可以打开原库，修改后另存副本。文件操作无需安装 Pro7，无需引用库的 `.pro`，也无需从其他电脑复制松下组件或配置文件。

## 使用前检查

| 项目 | 当前范围 |
| --- | --- |
| 文件 | Pro7 7.7.4 / 7.7.5，格式号 99、101。新建默认用 7.7.4.0 和 101，含内嵌 ST 时传 `version="7.7.5.0"`，修改沿用原格式 |
| 环境 | Python 3.11 及以上和项目依赖。Windows x64 离线包适用于 CPython 3.12，已包含所需的依赖包 |
| 编解码器 | `portable`，使用项目已有的 `cryptography>=43` 和 Python 标准库。无需 `sc_base.dll`、x86 适配器或 .NET 编译器 |
| 对象 | FB、FUN、结构体 DUT 和一个 GVL。支持已识别的 ST 本体、LD/FBD 网络及[内嵌 ST](pro7-775.md) |
| 不支持 | 厂商系统库、受保护库、旧版非 Unicode 库、未知文件布局和其他编程语言的写入 |
| 保存 | 只在输出目录中新建副本，保留原件。工程缓存只读，普通另存 .pro 时配套库按原字节复制，降版时单独预检 |

调用 `get_sul_status` 时，服务用两种格式各自的已知结果核对编码字节，再解码检查原文。只读模式也可运行。成功时应看到以下字段。

```json
{
  "available": true,
  "backend": "portable",
  "codec": "cryptography",
  "formats": [99, 101],
  "vendor_dll": false,
  "ide_required": false,
  "compiler_required": false
}
```

若 `available=false`，请按 `reason` 检查依赖或运行环境对[旧格式兼容算法](https://cryptography.io/en/latest/hazmat/decrepit/ciphers/)的支持。服务不会回退到松下组件。`--doctor` 输出的 `sul_native` 对应本项自检，`gr7_native` 是单独的 GR7 检查。

读文件时，编解码器先检查文件头、格式号、记录长度和尾部填充，再按声明长度解压 zlib 正文，检查 UTF-16LE 标头和回编码结果。正文上限为 16 MiB。文件自检通过后还需核对对象目录与 GUID，最后用 Pro7 验证调用方能否正常编译。

## 安装前检查

在启动 Pro7 的安装窗口之前调用 `check_sul_install`。工具只读已保存的 `.pro` 目录记录和目标文件是否存在，无需松下 DLL。库名取自工程导航器的登记，可能与文件名不同。`open_project` 和 `get_project_status` 的 `user_libraries` 字段也会列出名称、路径和编号。

```json
{
  "project_path": "Mixed.pro",
  "name": "Demo",
  "path": ".\\Demo.sul"
}
```

`project_path` 相对首个工程根目录，也可传配置范围内的绝对路径。显式传入时直接检查磁盘文件，不切换当前会话，适用于尚未导入程序块的工程。省略时检查当前已打开且无草稿的 `.pro`，若磁盘工程发生变化，需要重新打开。相对库路径始终以该 `.pro` 的父目录为基准。核对时忽略大小写，统一斜杠并折叠 `.` 和 `..` 路径段。

| action | 判定 | 构建脚本应执行的操作 |
| --- | --- | --- |
| `skip` | 同名同路径已登记 | 直接继续后续步骤，不打开安装窗口。若 `file_exists=false`，需恢复原路径下的配套文件 |
| `conflict` | 同名异路径、同路径异名或登记不唯一 | 停止安装，按 `matches` 核对已有登记。不会自动移除、改名或覆盖 |
| `blocked` | 库未登记且目标文件不存在 | 停止安装，检查路径 |
| `install` | 未发现冲突且文件存在 | 仅此时 `should_install=true`，可以调用现有安装流程 |

预检只处理登记冲突。文件内容更新、库是否可解析及调用方编译须分别复核。工程被占用、无法解析或路径越界时，工具返回错误，调用方应停止安装。预检看不到 IDE 尚未保存的登记。

### 只读运行示例

在已安装项目的 PowerShell 中运行[只读示例](../examples/check_sul_install.py)。以下命令使用随包测试工程，预期返回 `action="install"`，表示未登记且库文件存在。预检不会实际安装。示例以工程所在目录为读取范围，启动独立 MCP 会话，输出 JSON，不打开 Pro7。遇到冲突、阻止或预检失败时会以非零状态退出。

```powershell
$python = ".\.venv\Scripts\python.exe"
$json = & $python -I -X utf8 .\examples\check_sul_install.py ".\demo\Mixed.pro" --name "Demo" --path ".\Demo.sul"
if ($LASTEXITCODE -ne 0) { throw "安装前检查未通过 $json" }
$plan = $json | ConvertFrom-Json
if ($plan.should_install) {
    Write-Output "可以调用安装流程"
} else {
    Write-Output $plan.message
}
```

### Python 构建脚本接入

用以下调用替换无条件打开安装窗口的代码。`install_in_pro7` 由本地构建程序提供，接收库名和路径，负责安装、保存和失败时抛出异常。应在 IDE 独占文件前检查已保存的工程。脚本在下一次调用时重新读取登记，不依赖上次的结果。

```python
from fpwin_mcp.sul_install import install_sul_if_needed

result = install_sul_if_needed(
    project_path=project_file,
    name="Demo",
    path=r".\Demo.sul",
    installer=install_in_pro7,
)
print(result["action"], result["installer_called"])
```

相同登记直接返回 `installer_called=False`。遇到冲突或未登记且文件缺失时抛出 `ValueError`，不会调用安装函数。回调仅供本地 Python 代码使用，MCP 接口不接受可执行命令。外部脚本需要接入这个入口或显式处理预检结果，手动点击 IDE 按钮不受拦截。

如果已有安装函数需要进程和窗口参数，建议在打开该工程之前检查登记，再按结果调用。下面的 `open_in_pro7` 和 `install_user_library` 由现有脚本提供。跳过时仍可执行后续导入或编译步骤。

```python
from pathlib import Path
from fpwin_mcp.workspace import Workspace

project = Path(out_pro).resolve(strict=True)
ws = Workspace([project.parent], read_only=True)
plan = ws.check_sul_install(lib_name, rel_path, project_path=str(project))
if plan["action"] not in ("skip", "install") or not plan["file_exists"]:
    raise RuntimeError(plan["message"])

proc, main_hwnd = open_in_pro7(project)
if plan["should_install"]:
    install_user_library(proc.pid, main_hwnd, lib_name, rel_path)
else:
    print(plan["message"])
```

## 五分钟验证

在已安装 FPWIN-MCP 的项目目录中运行 [示例程序](../examples/sul.py)。它使用独立 stdio 会话，数据为合成示例，无需客户工程。第二次运行需要新名称或新输出目录。

```powershell
& .\.venv\Scripts\python.exe -I -X utf8 .\examples\sul.py --output .\work\demo --name McpDemo
& .\.venv\Scripts\python.exe -I -X utf8 .\examples\sul.py --output .\work\demo --name McpCompat --format-code 99
```

第一条命令用默认格式 101 创建 `McpDemo/McpDemo.sul`，关闭后重开，将 `F_McpAdd` 中的 `+ 1` 改为 `+ 2`，再保存为 `McpDemoV2/McpDemoV2.sul`。第二条命令用格式 99 执行相同步骤。每份文件旁都有独立的 `review.json`。示例应返回 `backend="portable"`、`vendor_dll=false` 和 `verified=true`。`compiled=false` 表示本次示例没有启动编译器。

## 在 MCP 客户端里操作

### 读取现有库

1. 用 `list_projects` 查找候选文件，调用 `open_project` 并传入 `{"path":"Demo.sul"}`。可用 `get_project_status` 核对 `format_code`、`counts`、`guid_count` 和 `staged_sha256`。
2. 用 `list_objects` 获取对象目录。用 `get_variables` 查询成员、注释、地址和初始值，或用 `get_pou_code` 查看本体。梯形图可用 `list_ladder_networks` 和 `get_ladder_network` 分网查看。
3. 需要修改声明时，调用 `get_sul_object` 并传入对象名。按 `next_offset` 拼接所有 `definition`，确认每页的 `staged_sha256` 相同。定义中保留代码和注释，去掉由服务维护的标识与时间戳。默认每页 12000 个字符，上限 50000。
4. 用 `compare_libraries` 的 `kind=ALL` 比较 FB、FUN、DUT。跨 `.sul` 与 `.pro` 比较时，工具会忽略库中无注释、无地址且初值为 FALSE 的默认首对 EN/ENO，以及本体末尾的换行。返回值 `normalization` 标明这一处理。需要逐项查看原始差异时用 `get_object_diff`。

### 创建空库，再添加函数

下表按顺序列出工具和输入。尖括号表示上一步返回的值。对象定义采用 Pro7 的 IEC 文本格式，每个字符串只包含一个对象。也可以在 `create_sul_library` 中一次传入 `objects` 字符串数组。

| 工具 | 输入 |
| --- | --- |
| `create_sul_library` | `{"format_code":101}` |
| `edit_sul_object` | `{"operation":"add","name":"F_McpAdd","expected_sha256":"<staged_sha256>","definition":"FUNCTION F_McpAdd: INT\n(**)\n(**)\nVAR_INPUT\n    iValue: INT;\nEND_VAR\n'ST'\nBODY\nF_McpAdd := iValue + 1;\nEND_BODY\nEND_FUNCTION"}` |
| `preview_changes` | `{}` |
| `save_project` | `{"name":"McpReview","diff_sha256":"<diff_sha256>"}` |
| `verify_saved_project` | `{"path":"<save_project 返回的 path>"}` |

新库在第一次保存前没有源路径，`project` 和 `sha256` 为 `null`，此时使用 `staged_sha256`。用 `discard_changes` 放弃草稿。保存前如需查看完整差异，用 `next_offset` 继续翻页。

### 修改既有对象

| 修改内容 | 调用方式 |
| --- | --- |
| 替换函数、功能块或 DUT 的完整定义 | 用 `edit_sul_object` 的 `replace`，保留原名称和对象类型，传完整 `definition` 和最新库摘要 |
| 修改全局变量 | 对固定名称 `GVL` 使用 `replace`，保留 `CONFIGURATION scConfiguration` 和资源段。空库也有一个 GVL |
| 移除用户对象 | 用 `remove`，省略 `definition`。禁止删除 GVL |
| 仅改 ST | 用 `set_pou_code` 和 `get_pou_code` 返回的完整本体 `sha256` |
| 编辑已有 LD 网络 | 用 `set_ladder_network` 和目标网络 `sha256`。导入的 LD_GR 保持只读 |

对象插入和删除后，按名称重新读目录，旧位置编号可能已改变。格式 101 在替换时复用同名对象和同名字段的 GUID。重命名字段会获得新 GUID，删除再新建的对象也会获得新 GUID。仅改本体不会重新分配标识。格式 99 不写入这些 GUID。

服务会在暂存和落盘后重新解码。保存前检查源文件摘要，源文件有变化会拒绝保存。`same_binary` 校验完整字节，`same_objects` 校验已解析声明和本体，`same_library_content` 还检查格式号、对象顺序以及含标识和注释的定义摘要。清单不保存本体源码。

## 用 Pro7 复核

在临时工程中使用[松下帮助所述的用户库安装命令](https://infohub.industry.panasonic.eu/data/fpwin/en/topics/t-0000014397.html)，选择新副本。在调用处实际引用要验证的对象，再执行“编译全部”。`compile_project` 的输入是已保存的 `.pro`，不能直接编译单个 `.sul`。使用新库的工程需要自行核对关联和调用点，服务不会更新原工程的库引用或替换其缓存。

### 0.11.0 验收记录

| 检查 | 实测结果 |
| --- | --- |
| 与旧版文件组件交叉验证 | 两种格式各 21 组测试数据，覆盖 1 至 262147 字节及 2048、4096 字节边界。编码逐字节一致，双方都能解码对方的结果 |
| 8 份不同的用户库文件 | 包含空库、合成库和实际工程库。原文重新编码与原文件逐字节一致，编辑后两种实现对同一正文的编码仍一致 |
| 独立创建与修改 | 禁用松下组件调用和子进程，在两种格式中分别创建 DUT、FB、FUN、GVL，重开后修改函数，再另存和复核 |
| Pro7 7.7.4.0 安装与编译 | 同一临时工程分别安装 `port99.sul` 和 `port101.sul`，程序同时引用两个修改后的函数。编译日志列出两个函数本体，30938 步、0 错误、0 警告 |
| 保存工程后重读 | 按上述规则忽略默认 EN/ENO 及末尾换行，两个库的 8 个对象声明和本体均与工程缓存匹配。两项安装预检都返回 `skip` |

LD 网络编辑使用合成样本验证。结果不覆盖其他 Pro7 版本、全部指令、其他机型或硬件运行。

文件布局和兼容范围来自本项目对本地样本的验证。松下帮助链接说明 IDE 操作流程。
