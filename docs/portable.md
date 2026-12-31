# FPWIN-MCP Windows x64 免安装包

解压完整目录，在含有 `runtime` 的目录打开 PowerShell。无需单独安装 Python，也不会改动系统 PATH、注册表或 AI 客户端配置。

[v0.26.0 更新和验证范围](./v026.md) · [FP-XH 串口仿真示例](./gr7-offline-xh.md) · [GR7 读回件核对](./gr7-readback.md) · [DT 快照核对](./dt-recovery.md)

要演练整项目备份、模拟下载、扫描、恢复和梯形图监视，运行 `.\runtime\python.exe -I -B -X utf8 .\examples\verify_v022.py`。示例不连接 PLC，不要求安装 GR7。其他指南中以 `python` 开头的命令可将其换为 `.\runtime\python.exe -I -B -X utf8`。

用 `verify_project_tools.py` 复核工程快照、批次预览和 18 个模拟点。用 `verify_v025.py` 复核 GR7 串口、保持区和跨 PB 时序。详见 [v0.25.0 离线验证](./v025.md#本地复现)。

运行 `.\runtime\python.exe -I -B -X utf8 .\examples\verify_v026.py`，复核跨 PB 子程序、FP0R 换型、变址转换、K0 假设与 SFC 跳转。详见[验证记录](./v026.md)。

## 第一次使用

运行 `.\demo-check.cmd`。它检查只读服务，打印握手结果和本机路径的 MCP JSON。只需复制最后的 `mcpServers` 配置到支持 stdio 的 AI 客户端。单独生成 JSON 或 Codex TOML 可用以下命令。

```powershell
.\runtime\python.exe -I -X utf8 -m fpwin_mcp --root .\demo --read-only --config json
.\runtime\python.exe -I -X utf8 -m fpwin_mcp --root .\demo --read-only --config toml
```

让 AI 打开 `Mixed.pro`，列出 `Program_1` 的内嵌 ST 网络。v0.26.0 只读模式有 82 个工具。若要编辑副本，请指定自己的工程目录和一个独立输出目录。换位置后重新生成配置。

```powershell
.\runtime\python.exe -I -X utf8 -m fpwin_mcp --root .\demo --output .\copies --config json
.\runtime\python.exe -I -X utf8 .\examples\native_copy.py --output .\trial
.\runtime\python.exe -I -X utf8 .\examples\new_project.py --output .\trial-new
.\runtime\python.exe -I -X utf8 .\examples\verify_v018.py --output .\trial-fp0r
.\runtime\python.exe -I -X utf8 .\examples\verify_v019.py --output .\trial-mixed
.\runtime\python.exe -I -X utf8 .\examples\verify_v020.py --output .\trial-plan
.\runtime\python.exe -I -X utf8 .\examples\verify_v021.py
```

`verify_v020.py` 默认仅做新建预检。有整文件后端时，传 `--write-fpx` 并指定新的输出目录，验证无模板创建、PB 调整、跨块移动和分支修改。[操作和限制](./gr7-020.md)。

0.26.0 副本模式提供 131 个工程工具。另加 `--pro7-ide` 可启用隔离窗口和变量导入等操作，共 139 个。`native_copy.py` 使用随包样本。`new_project.py` 通过真实 MCP 连接[从空目录生成六份工程](./new-projects.md)，重复运行请选择新的输出目录。`verify_v018.py` 创建 FP0R 的两个文件版本，回读串口站号与[嵌套 SFC 的条件回跳](./sfc-creation.md#条件回跳)。`verify_v019.py` 复核 47 步 GR7 程序块、创建 T32 及其 FP0H ET 换型副本，另建 FP0H T 三串口工程和包含中断输入、时钟及接收缓冲区的 FP0H ET 工程。`verify_gr7_blocks.py` 可配合本机文件后端只读复核所有 PB。所有示例均不启动 IDE。批处理编译和完整工程导出仍需本机 Pro7。手册索引按需从自己的松下离线帮助生成。安装包不包含松下软件、项目私有资料、授权数据或预制手册索引。

如已安装支持的松下文件组件，可额外运行下面的示例。它将 `Parallel.fpx` 另存为带有 47 步混合网络的 `Process.fpx`，回读并与样本核对。没有本机组件时，仍可执行上方的独立程序块示例。

```powershell
.\runtime\python.exe -I -X utf8 .\examples\verify_v019.py --output .\trial-gr7 --write-fpx
```

查阅[上版逐项验收和原版 IDE 编译结果](./offline-validation.md)、[GR7 程序块](./gr7-native.md)与[硬件参数设置](./plc-configuration.md)。

## 联合采样模拟

```powershell
.\runtime\python.exe -I -X utf8 -m fpwin_mcp.mewtocol --simulate --read-dt 100:1123 --contacts X0 Y10 --read-sd 90000:90015
```

这是独立的 stdio 服务，直接启动时会等待 MCP 客户端。模拟模式不访问串口或网络。工程服务和模拟服务需分别配置。不要把模拟结果当成现场数据。

## 构建说明

源码仓库根目录的 `portable.py` 需要 [CPython 3.14.11 官方 Windows x64 嵌入式 ZIP](https://www.python.org/downloads/release/python-31411/)、本项目 wheel 和兼容 CPython 3.14 的依赖 wheel 目录。构建机需安装 Python 和 pip。脚本会核对运行时摘要及九份 Demo，调用 pip 离线安装依赖，随后在含中文和空格的新路径解压并实测两种模式、新建工程和原生重构示例。运行时许可在 `runtime/LICENSE.txt`，依赖许可随各包元数据一起保留。

```powershell
python -m pip wheel --no-deps . -w dist
python -m pip download --only-binary=:all: --platform win_amd64 --implementation cp --python-version 3.14 --abi cp314 --dest wheels .\dist\fpwin_mcp-0.26.0-py3-none-any.whl
python portable.py --runtime .\python-3.14.11-embed-amd64.zip --wheel .\dist\fpwin_mcp-0.26.0-py3-none-any.whl --wheels .\wheels
```
