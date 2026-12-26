# FPWIN-MCP · Panasonic PLC tools for AI assistants

[**简体中文**](README.md) · [Project site](https://amxzzzz.github.io/FPWIN-MCP/en/) · [Releases](https://github.com/AMXZzzz/FPWIN-MCP/releases/latest) · [Report an issue](CONTRIBUTING.md)

**FPWIN-MCP** is a local Model Context Protocol (MCP) server for Panasonic FPWIN Pro 7 and FPWIN GR7. Connect an AI client such as Codex over stdio to inspect projects, trace function block calls, edit user libraries and run offline Pro7 builds on copies.

**v0.14.0 · Python 3.11+ · MCP stdio · 54 tools in read-only mode · 82 in copy mode**

[Download the v0.14.0 Windows x64 offline kit](https://github.com/AMXZzzz/FPWIN-MCP/releases/download/v0.14.0/FPWIN-MCP-0.14.0-win-amd64-cpython312-offline.zip) · [Download just the demo files](https://github.com/AMXZzzz/FPWIN-MCP/releases/download/v0.14.0/FPWIN-MCP-0.14.0-demo.zip) · [Checksums](https://github.com/AMXZzzz/FPWIN-MCP/releases/download/v0.14.0/SHA256SUMS) · [Connect your client](#connect)

**New in v0.14.0** · Inspect the project tree, nested DUT fields, task bindings and SFC transitions. Create ST programs and global variables in a native copy, import CSV declarations and append bindings to existing tasks. See [parameters and offline build results](docs/native-projects.md).

For a standard-library-only query from the repository root, run `python -S -m fpwin_mcp.structure demo/Mixed.pro --view tasks --limit 2`. The MCP server still needs the dependencies installed below.

**Demo kit [v0.14.0](https://github.com/AMXZzzz/FPWIN-MCP/releases/tag/v0.14.0)** · The source and offline packages include [six offline test files](demo/README.md). Try the prompts below without supplying a project. The standalone demo ZIP contains only the test files and instructions.

## Demo

On Windows x64, install 64-bit CPython 3.12. Extract the offline kit and open PowerShell in the folder containing `install.py`. To use Git instead, get the tagged source with the commands below. The source installer uses the configured package index.

```powershell
git clone --branch v0.14.0 --depth 1 https://github.com/AMXZzzz/FPWIN-MCP.git
Set-Location FPWIN-MCP
```

Run these commands from either folder. The demo runs locally without FPWIN, a PLC, a model account or a customer project.

```powershell
py -3.12 .\install.py --root ".\demo" --read-only --skip-index
& .\.venv\Scripts\python.exe -I -m fpwin_mcp --demo
```

The demo generates two ASC files in a temporary directory and starts a read-only MCP session. It compares the libraries, reads the diff and follows the call graph to the `counter` instance in `Main`, network 1.

```diff
-    value := value + 1;
+    value := value + 2;
```

The command removes its temporary files on exit. The six files in `demo/` stay available for your AI client. You should see `"different": 1` and `"function_block": "FB_Count"`. The command does not open a project from your workstation.

## Connect

1. On Windows x64 with 64-bit CPython 3.12, extract the offline kit and open PowerShell in the folder containing `install.py`. Use the command below to allow access to the bundled `demo` folder. If you ran the source installation above, continue with step 2.
2. Copy the generated `[mcp_servers.fpwin]` section from `fpwin.local.toml` into your Codex configuration, or merge `mcpServers.fpwin` from `fpwin.local.json` into a compatible JSON client. The installer never edits a client's global settings.
3. Reload the service. Try `get_project_status`, `list_projects` and `open_project`. Both configuration files contain absolute local paths. Generate new ones on each machine.

```powershell
py -3.12 .\install.py --root ".\demo" --read-only --skip-index
$python = ".\.venv\Scripts\python.exe"
& $python -I -X utf8 -m fpwin_mcp --root ".\demo" --read-only --doctor
```

Try these read-only prompts with the supplied files.

> Use fpwin to compare FB_Count in Line_B.asc with Reference.asc. Show the changed ST line and the caller, network number and instance. Keep this read-only.

Expect the increment to change from 1 to 2 in `FB_Count`. The call is in `Main`, network 1, instance `counter`.

- “Compare FB_Count in Reference.asc and Line_B.asc against Demo.sul. Which one differs?”
- “Open Mixed.pro. Show each network type in Program_1 and explain how ST network 2 calculates DT101.”
- “Read the raw COM1 station, protocol and speed codes from Mixed.pro. Show PC connection settings separately. Keep the original codes.”
- “Check whether Mixed.pro can be saved for Pro7 7.7.4. List blockers and compare the proposed ST with Legacy.pro. Do not write any files.”
- “Check the GR7 backend. If available, find the network writing R10 in Parallel.fpx and explain the parallel branches. Otherwise read only the header.”

In [copy mode](#saving-a-copy), try “In Mixed.pro, change the DT100 assignment in Program_1 ST network 2 to 2345. Show the diff before saving a copy.” You can also edit `F_Add` in `Demo.sul`. Keep all examples offline. Never download these files to a PLC.

Each stdio process has its own project snapshot. The service opens local files and sends selected results to the client. Check your client's data policies before sharing PLC code with an external model.

## Native additions and monitoring

After installing the offline kit or source package, run `.\.venv\Scripts\python.exe -X utf8 examples/native_program.py --output .\work\Named`. The [example](examples/native_program.py) imports three variables, appends external declarations to an existing program, adds a second program to the task and edits inline ST. It verifies copies without starting the IDE. A separate Pro7 7.7.5.0 build of the final copy produced 42 steps, zero errors and zero warnings.

Use `find_plc_templates` to check existing files before a model migration. A compatible target project is still required. SFC inspection now resolves both linked bodies and local Boolean transitions and handles older charts retained in upgraded projects. No SFC editing is available.

The engineering service stays offline. A [separate MEWTOCOL-COM service](docs/mewtocol.md) supports bounded DT reads, sampling and opt-in writes. Use `python -m fpwin_mcp.mewtocol --simulate` for the in-memory, read-only mode. Tests cover simulated and TCP loopback peers. No hardware was connected.

## Formats

| Input | Inspection | Changes saved to a new copy |
| --- | --- | --- |
| FPWIN Pro 7 `.pro` | Recognized 7.7.4 and 7.7.5 layouts, objects, declarations, tasks, PLC model, project configuration and cached library objects | ST bodies, individual LD/FBD networks, inline ST, compatibility copies, new ST programs, GVL additions, task bindings and selected settings on four FP-XH record layouts |
| `.asc` and ZIP exports | PRG, FB, FUN, DUT and GVL, declarations and code | ST bodies and LD/FBD networks including inline ST and supported fixed GVL addresses |
| Standalone Pro7 `.sul` | Read FB, FUN, struct DUT and GVL definitions, fields and bodies | Create a library, add, replace or remove objects, edit ST or LD and save a copy. The GVL can be replaced |
| `lib/*.sul` referenced from a project | Inspect cached definitions and compare file digests | Normal saves preserve companion files. Downgrades list any library conversions |
| GR7 `.fpx` | Inspect headers, native PBs, ladder cells, program words, and three sets of I/O comments | Rebuild nested parallel paths and grouped outputs, copy verified networks and edit eligible operands, addresses and primary I/O comments in a new .fpx. Converted LD_GR remains read-only |

Pro7 can [import GR7 files](https://infohub.industry.panasonic.eu/data/fpwin/en/topics/t-0000014347.html) into its GR/GR7 editor. Read the [conversion restrictions](https://infohub.industry.panasonic.eu/data/fpwin/en/topics/t-0000036458.html) before migrating.

### Pro7 7.7.5 inline ST and 7.7.4 copies

Use `list_ladder_networks` to find ST networks in LD or FBD. Read `st_code` with `get_ladder_network`. Pass the complete replacement body and that network's hash to `set_st_network`. To insert a new network, call `insert_st_network` with the **POU** hash from `get_pou_code` and `after_network` (0 inserts first). Preview and save a copy. A normal save retains the original version. Use `version="7.7.5.0"` when creating a new user library with inline ST.

For a saved 7.7.5.0 `.pro`, run `inspect_pro7_downgrade` and review the diff and blockers. Pass the returned `plan_sha256` to `save_pro7_downgrade` to create a separate 7.7.4.0 folder. ST with empty graphical networks becomes a standalone ST body. With real LD logic, only simple assignments can be lowered to E_MOVE. Check the resulting step count. Complex mixed logic, unsupported instructions and ambiguous string encodings block conversion. All 215 local tests passed on Windows x64 with CPython 3.12. The previous parser read both sample copies, and Pro7 7.7.5.0 compiled them. One conversion to E_MOVE increased the step count from 47 to 52. A full rebuild in **7.7.4** is still required. See [test results and limitations](docs/pro7-775.md).

### Native Pro7 user libraries

Before starting an installation, call `check_sul_install` with `name`, `path` and optionally `project_path`. Relative library paths use the saved project directory. An existing name and path return `action="skip"` to prevent C5042. Continue only on `should_install=true`. A conflicting registration or missing target stops the operation. This read-only check needs no IDE or vendor DLL. Python builders can use [install_sul_if_needed](fpwin_mcp/sul_install.py) to guard their existing installer.

Open an unprotected Unicode `.sul` directly with `open_project` or start with `create_sul_library`. The portable codec reads and writes formats 99 and 101 tested with Pro7 7.7.4.0. It uses the existing `cryptography>=43` dependency. No host project, Panasonic DLL, Pro7 installation or .NET compiler is required for file operations. System libraries and protected files are outside this scope.

Call `get_sul_status` to test both formats. Expect `available=true`, `backend="portable"` and `vendor_dll=false`. If the test fails, check `reason`. There is no fallback to a vendor component. Use `list_objects` and `get_sul_object` to read definitions. For structural changes pass the current `staged_sha256` to `edit_sul_object`. For ST edits pass the body digest to `set_pou_code`. Preview, save and verify the copy. To validate a caller, install the library in an isolated Pro7 project and rebuild it with the IDE.

Run `python examples/sul.py --output work/sul-demo --name McpCheck` with the installed environment to create, reopen and revise a sample. See the [library guide in Chinese](docs/sul.md).

### Local import and offline build

Install Control FPWIN Pro 7.7.4 or 7.7.5 on an interactive Windows desktop. Save and close any active Pro7 session first. Copy mode exposes two explicit IDE actions. Each requires a native confirmation. Untested versions and incompatible output are rejected. The local integration was tested with the Chinese IDE.

1. Check `get_pro7_status` for `enabled`. Use `open_project` and pass the returned `sha256` as `expected_sha256` to `import_gr7_project` for a saved `.fpx`, or `compile_project` for a saved `.pro`.
2. Check the Pro7 prompt against the exact `batch_path`. Poll `get_pro7_status` with the same session's `job_id` and `wait_seconds` up to 30. Keep the session open until the IDE exits.
3. For `converted`, open the returned `path` and inspect `get_gr7_program`, `get_gr7_network` and `search_gr7_devices`. Check the conversion notes in `GR_1_README` before requesting a separate build. These views also work on existing imported projects in read-only mode.
4. For `compiled` with `passed=true`, review warnings and call `verify_saved_project` on the new copy. For `compile_errors`, inspect `diagnostics` and pass `next_diagnostic_offset` as `diagnostic_offset` for the next page. The `failed` state covers unverified results. Neither error state publishes a build.

The [standalone example](examples/pro7.py) uses an installed server. Run `python examples/pro7.py demo/Parallel.fpx` to inspect the test file. With Pro7 7.7.5 installed, `python examples/pro7.py demo/Mixed.pro --action compile --output work/build` runs an offline build on a copy. See the [detailed guide in Chinese](docs/pro7-automation.md).

For an existing Pro7 build log, open the saved `.pro` with no pending edits and call `get_compile_report` with `{"filename":"compile.log"}`. Save one complete compile pane transcript in the project folder. The tool reports errors, warnings, steps and possible version mismatches. A log alone cannot establish which binary was compiled.

## Manuals

The installer detects local Pro7 HTML help and GR7 PDF guides. Use `--skip-index` to skip discovery. No vendor manuals or generated databases are redistributed. For custom installations, explicitly include each source you want to keep in the rebuilt index.

```powershell
& $python -I -X utf8 -m fpwin_mcp --build-index --help-dir "D:\Panasonic\Control FPWIN Pro 7" --gr7-dir "D:\Panasonic\FPWIN GR7"
& $python -I -X utf8 -m fpwin_mcp --index-status
```

Call `get_manual_status` first. For English results set `language` to `en`. Try `search_manual` with `{"query":".fpx","product":"gr7","language":"en"}`, then pass the returned `topic_id` and `language` to `get_manual_topic`. GR7-only installations can search the guides. Model checks require the Pro7 tables.

## Compatibility

Use `list_plc_types` to identify a specific target. Try `check_instruction_support` with `{"name":"F385_Positioning_WriteData_Backup","plc":"FP-XH C60ET"}`. After opening a project, call `check_plc_compatibility` with `{"plc":"FP-XH C60ET","issues_only":true}`. ASC and ZIP files require an explicit target. A blank table cell or unknown call needs review.

The reference Pro7 7.7.4.0 help installation contains 1,188 instructions, 2,180 system variables or constants and 44 model entries. The table does not determine which binary layouts can be edited. Static checks cannot confirm hardware compatibility or runtime behavior.

## Saving a copy

For write access install with `--root ".\demo" --output ".\work\demo-copies" --skip-index` and reload the new client settings. Read the current object and digest, stage the change, inspect `preview_changes`, call `save_project` with its `diff_sha256`, then use `verify_saved_project`. Keep the original. Review .fpx copies in GR7 and request a separate full build for .pro copies in Pro7. The server has no PLC download or runtime control tools.

### Native GR7 projects

Call `get_gr7_native_status` or run `--doctor`. The default outer codec uses the verified local `mew_lib.dll` and x86 C# compiler on Windows. To work without Panasonic DLLs on a second machine, prepare an authorized private `.fpxprofile` on the reference machine and pass it via `--fpx-profile`. This profile contains plaintext project data. It supports only the recorded blocks and combinations of them. Unknown blocks stop the operation. A new, unprepared .fpx generally still requires the reference machine. No Panasonic binaries or private files are bundled.

Use `open_project`, `get_gr7_program`, then `get_gr7_network` and `get_gr7_steps` with a PB name or `#1` and a one-based network number. For a confirmed empty row, stage `set_gr7_rung` with `contacts=["R1","/R2"]` and `coil="R3"`. Each edit requires the latest whole-file `sha256`. Use `set_gr7_device` only for identified single-word X/Y/R fields of the same class, and `set_gr7_io_comment` for the primary label. Use the copy workflow above. Verification compares PBs, words and grids separately from the three sets of address labels. GR7 may reorder labels when saving.

Use `get_gr7_instructions` with `include_flow=true` to see the conditions feeding each output. For supported layouts, `set_gr7_parallel` builds nested branches and grouped coils, `copy_gr7_network` duplicates a verified network into an empty one in the same PB and `set_gr7_operand` replaces an eligible operand of the same type and width. [Runnable two-network example](examples/gr7_parallel.py) · [Profile workflow](docs/gr7-portable.md).

GR7 2.21 opened and re-saved the 27-step FP0R and FP-XH test copies. On a separate FP-XH ET sample, all 340 networks with program words reassembled byte for byte. This result covers one file. GR7 2.21 rejected both the unchanged and edited ET copies as an unsupported PLC model. [Native workflow and limits in Chinese](docs/gr7-native.md).

For supported FP-XH projects, call `get_plc_serial_ports` to check COM0 through COM3. Use `set_plc_serial_port` with `{"port":"COM1","station":2,"baud_rate":9600,"protocol":"Modbus RTU","expected_sha256":"<config_sha256>"}` and review the draft before saving. The workstation connection is separate. Protocol writes cover MEWTOCOL-COM and Modbus RTU. Model migration requires a matching target template created in Pro7.

### FP-XH positioning

Use `get_pmx_configuration` for channels 0–5 and `get_pmx_table` for tables 1–20. Run `get_pmx_runtime_writes` to locate F385 calls in ST or LD. Where declarations and offsets match, the report maps source members to PMX fields. Dynamic values and execution conditions still need review.

On enabled, independent axes, `set_pmx_axis` and `set_pmx_table` accept integer changes to selected speeds, times and positions. Use the latest `config_sha256` as `expected_sha256`. Check `pmx_runtime` in the preview before saving. File-level verification covers four Pro7 7.7.4.0 projects. Inspect the saved copy in Configurator PMX and run a full build in Pro7 before use. See the [PMX guide](docs/pmx.md).

[Tool reference in Chinese](README.md#工具索引) · [Configuration details](docs/plc-configuration.md) · [Development and tests](CONTRIBUTING.md)

FPWIN-MCP is an independent community project. It is not affiliated with Panasonic.
