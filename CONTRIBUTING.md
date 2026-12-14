# 反馈与贡献 · Contributing

[提交问题 / Open an issue](https://github.com/AMXZzzz/FPWIN-MCP/issues/new)

请描述软件版本、输入格式、MCP 工具名、预期结果及实际结果。优先用 `--demo` 或合成的最小测试复现。公开问题中不要上传真实生产工程、设备地址、客户逻辑、手册、索引、密钥、私有路径或客户端配置。

Include the FPWIN-MCP version, Python and OS versions, file format, tool name, expected behavior and observed result. Prefer a minimal generated example. Keep production projects, device addresses, private logic, manuals, indexes, secrets, local paths and client configurations out of public issues and pull requests.

## 本地验证 · Local checks

Use a separate development environment from your working installation.

```powershell
py -3.12 -m venv .venv-dev
$python = ".\.venv-dev\Scripts\python.exe"
& $python -m pip install -e ".[dev]"
& $python -m fpwin_mcp --demo
& $python -m unittest discover -s tests -t .
& $python -m ruff check .
& $python -m ruff format --check .
```

新增工程格式或编辑功能时，请添加合成测试，覆盖原文件保持不变、另存和重新打开。标明哪些测试使用模拟数据，哪些经过 IDE 编译验证。

For format and editing changes, add a synthetic test that checks the source stays unchanged and the copy reopens. Distinguish file-level tests from an actual IDE build. Keep the Chinese and English quick starts aligned when changing the CLI.
