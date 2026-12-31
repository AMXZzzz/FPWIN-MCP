<p align="center">
  <img src="docs/assets/readme-header.svg" width="520" alt="">
</p>

<h1 align="center">FPWIN-MCP</h1>

<p align="center">
  <strong>Let AI assistants create, read and edit native Panasonic PLC projects</strong><br>
  FPWIN Pro 7 projects <code>.pro</code> · User libraries <code>.sul</code> · FPWIN GR7 projects <code>.fpx</code>
</p>

<p align="center">
  <a href="https://github.com/AMXZzzz/FPWIN-MCP/releases/tag/v0.26.0"><img src="docs/assets/readme-checks.svg" alt="v0.26.0 · 1014 local tests passed"></a>
  <a href="#connect"><img src="docs/assets/readme-runtime.svg" alt="Python 3.11+ · MCP stdio"></a>
</p>

<p align="center">
  <a href="https://github.com/AMXZzzz/FPWIN-MCP/releases/download/v0.26.0/FPWIN-MCP-0.26.0-win-x64-portable.zip"><strong>Download ZIP</strong></a> ·
  <a href="https://github.com/AMXZzzz/FPWIN-MCP/releases/download/v0.26.0/FPWIN-MCP-0.26.0-demo.zip">Demo</a> ·
  <a href="https://github.com/AMXZzzz/FPWIN-MCP/releases/tag/v0.26.0">Release</a> ·
  <a href="https://amxzzzz.github.io/FPWIN-MCP/en/">Site</a> ·
  <a href="README.md">中文</a>
</p>

**FPWIN-MCP v0.26.0** connects AI assistants to Panasonic PLC projects and, through a separate MEWTOCOL service, to physical PLCs. The Windows x64 portable package includes Python.

> **[New in v0.26.0](docs/v026.md)** Edit linked GR7 program blocks, configure four FP0R serial profiles and compare GR7 settings with a Pro 7 conversion. Test K0 and motion timing under different scan assumptions. Recover two known .pro defects using an intact original and save a copy after checking a re-exported variable CSV.

- **Pro 7 and GR7 files.** Create and edit native `.pro`, unprotected `.sul` and supported `.fpx` copies. Edit GR7 program blocks and ladder networks, then simulate supported logic offline. Complete `.fpx` access requires a compatible local backend.
- **Project analysis.** Read the project tree, source, declarations, tasks, DUTs and SFCs in one call. Compare projects and libraries and trace ST changes to ladder calls.
- **Live PLC monitoring.** Read DT values, monitor contacts and perform authorized writes with readback. [FP-XH bench results and limits](https://amxzzzz.github.io/FPWIN-MCP/capabilities/) include DT and R restoration. The default project service works offline. Physical Y forcing is unavailable.

**[Ask AI to install](#ask-your-ai-assistant-to-install-fpwin-mcp)** · [Try a native edit](#edit-a-native-pro-file) · [Supported formats](#formats) · [AI reference](https://amxzzzz.github.io/FPWIN-MCP/llms.txt) · [v0.26.0 notes](docs/v026.md)

Try the [nine synthetic demos](demo/README.md) without a PLC. Edit supported 7.7.4 and 7.7.5 projects directly, preview the diff and save a new native copy. No ASC export is required.

## What you can ask your AI assistant to do

| Task | Supported operations |
| --- | --- |
| Inspect a project | Explore the [object tree](docs/native-projects.md), POU source and declarations, global variables (GVL), nested DUTs, tasks and SFC steps, actions and transitions. Compare `.pro`, ASC and ZIP files and trace an FB call to its ladder network. |
| Create and edit Pro 7 projects | [Start from scratch](docs/new-projects.md) on supported FP-XH, FP0R and FP0H models. Edit [ST, LD, FBD and inline ST](docs/native-edits.md) and supported [SFC branches](docs/sfc-creation.md). Copy POUs with dependencies, edit variables and bind programs to tasks. |
| Maintain libraries | [Create, read and edit unprotected `.sul` files](docs/sul.md). Add, replace or remove FBs, functions and structure DUTs, replace the GVL, compare cached definitions and check for duplicate installations. |
| Write and simulate GR7 logic | [Create `.fpx` files and edit PBs and networks](#native-gr7-projects), [compare readbacks](docs/gr7-readback.md), [step through scans and replay breakpoints](docs/gr7-extra-ops.md) or [simulate FP-XH serial traffic](docs/gr7-offline-xh.md). Full file access requires a compatible local backend. |
| Configure and build | Edit supported Pro 7 [serial, Ethernet, retention and model settings](docs/plc-configuration.md). Inspect [PMX tables](docs/pmx.md) and [FP0R motion](docs/axis-control.md). Check [7.7.5 to 7.7.4 conversion](docs/pro7-775.md) and [build a copy](docs/pro7-automation.md) with an installed Pro 7 IDE. |
| Search manuals and monitor a PLC | Search [local Pro 7 and GR7 manuals](docs/offline-manual.md). The project server stays offline. A separately authorized [MEWTOCOL service](docs/mewtocol.md) supports monitoring, DT backups and controlled writes. |

**Why do I see only 82 tools?** In v0.26.0, `--read-only` hides editing tools. Use `--output` with a separate destination for **131 tools in copy mode**, including the read-only tools. Add `--pro7-ide` for 139 tools including isolated window and CSV operations. Check the active mode with `get_project_status`.

## Ask your AI assistant to install FPWIN-MCP

Copy the entire prompt into an AI assistant that can download files, run local commands and configure MCP. It starts with read-only access to the bundled demos. You can also [set up the demo manually](#demo).

```text
Install and verify FPWIN-MCP v0.26.0 for the current AI client. Name the stdio service fpwin.
Allow read-only access to the bundled demo folder only. Keep the communication service off.
Do not connect to a PLC.

Get the release files from https://github.com/AMXZzzz/FPWIN-MCP/releases/tag/v0.26.0
On Windows x64, download FPWIN-MCP-0.26.0-win-x64-portable.zip and SHA256SUMS.
Verify the archive against that checksum list. Stop if verification fails.
Extract into a new folder under my user directory. From the folder containing runtime, run
.\runtime\python.exe -I -X utf8 -m fpwin_mcp --root .\demo --read-only --doctor
On other platforms, check the release README for compatibility. If supported, install
in an isolated Python environment and run the equivalent read-only check.

Confirm version 0.26.0 and 82 read-only tools. Replace --doctor with --config toml (Codex)
or --config json (mcpServers).
Back up the client settings and merge only fpwin. Reuse a matching entry.
Ask before replacing a conflicting entry. Reload the service and call get_project_status
and list_projects through fpwin. Confirm read-only mode and all nine demos.
Open Mixed.pro and report the DT100 and DT101 assignments in Program_1, network 2.
Report the version, install path and results. If I need to grant access or restart
the client, tell me what remains unverified.
```

## Demo

Try the first prompt with `Mixed.pro`. It works without Panasonic software or a PLC connection.

1. **Extract** the [portable package](https://github.com/AMXZzzz/FPWIN-MCP/releases/download/v0.26.0/FPWIN-MCP-0.26.0-win-x64-portable.zip) and open PowerShell in the folder containing `runtime`.
2. **Connect** by running the command below. Merge the printed `[mcp_servers.fpwin]` section into your Codex configuration and reload the service. Other clients can use [JSON](#connect).
3. **Ask** your assistant to inspect the demo and check its answer.

```powershell
.\runtime\python.exe -I -X utf8 -m fpwin_mcp --root .\demo --read-only --config toml
```

> Use fpwin to open `Mixed.pro`. Find the inline ST network in `Program_1`. What value is assigned to DT100 and how is DT101 calculated? Keep this read-only.

**Expected result**　Network **2** sets `DT100` to `1234`. The statement `DT101 := DT100 + 2` gives `1236`.

[Connect](#connect) · [Example prompts](#example-prompts) · [Native editing](#native-additions-and-monitoring) · [Formats](#formats) · [Manuals](#manuals) · [Saving a copy](#saving-a-copy)

## Edit a native .pro file

Replace `--read-only` with `--output .\copies` in the demo command above. [Regenerate the configuration](#connect) and reload the server. Check that `get_project_status` reports `offline-copy`, then try this prompt.

> Open Mixed.pro from the demo folder. In Program_1, network 2, change only the inline ST assignment to DT100 from 1234 to 2345. Show the diff. After I approve, save Edited.pro, reopen it and compare all four networks with the original. Stay offline.

**Expected result**　Network 2 in the new copy contains `DT100 := 2345` followed by the unchanged `DT101 := DT100 + 2`. Networks 1, 3 and 4 and the original file stay intact.

The edit uses `open_project` → `get_ladder_network` → `set_st_network` → `preview_changes` → `save_project`. Pass `name="Edited"` and the preview's `diff_sha256` to save. To start from scratch, use `inspect_new_pro7_project` and `create_pro7_project`.

> [!IMPORTANT]
> Check the plan before saving. Switching PLC families resets the hardware configuration, serial station and retention settings to the target defaults. Rebuild copies in the target Pro7 version. Check what project code and paths your AI client may share with a cloud model.

## Connect

| Download v0.26.0 | Choose this if you want to… |
| --- | --- |
| **[Windows x64 portable](https://github.com/AMXZzzz/FPWIN-MCP/releases/download/v0.26.0/FPWIN-MCP-0.26.0-win-x64-portable.zip)** | Use the bundled Python runtime and [start with the demo](#demo) |
| [Windows x64 offline kit](https://github.com/AMXZzzz/FPWIN-MCP/releases/download/v0.26.0/FPWIN-MCP-0.26.0-win-amd64-cpython312-offline.zip) | Install offline with 64-bit CPython 3.12 |
| [Source ZIP](https://github.com/AMXZzzz/FPWIN-MCP/releases/download/v0.26.0/FPWIN-MCP-0.26.0-source.zip) | Develop with Python 3.11+ and install dependencies from your package index |
| [Python wheel](https://github.com/AMXZzzz/FPWIN-MCP/releases/download/v0.26.0/fpwin_mcp-0.26.0-py3-none-any.whl) | Use an existing environment and supply dependencies separately |
| [Demo only](https://github.com/AMXZzzz/FPWIN-MCP/releases/download/v0.26.0/FPWIN-MCP-0.26.0-demo.zip) | Point an existing fpwin service at the nine test files |

[SHA-256 checksums](https://github.com/AMXZzzz/FPWIN-MCP/releases/download/v0.26.0/SHA256SUMS) · [Release notes](https://github.com/AMXZzzz/FPWIN-MCP/releases/tag/v0.26.0) · [Portable guide](docs/portable.md)

In the portable folder, run `.\demo-check.cmd` to check the connection and print a read-only JSON configuration. To generate just the configuration, choose `--config toml` for Codex or `--config json` for clients using `mcpServers`.

```powershell
.\runtime\python.exe -I -X utf8 -m fpwin_mcp --root .\demo --read-only --config json
```

Merge the `fpwin` entry into your existing settings. Reload the service and try `get_project_status` and `list_projects`. Regenerate the configuration after moving the folder or changing computers.

<details>
<summary><strong>Install from source or the CPython 3.12 offline kit</strong></summary>

On Windows x64, install 64-bit CPython 3.12. Extract the offline kit and open PowerShell in the folder containing `install.py`. To use Git instead, get the tagged source with the commands below. The source installer uses the configured package index.

```powershell
git clone --branch v0.26.0 --depth 1 https://github.com/AMXZzzz/FPWIN-MCP.git
Set-Location FPWIN-MCP
```

```powershell
py -3.12 .\install.py --root ".\demo" --read-only --skip-index
$python = ".\.venv\Scripts\python.exe"
& $python -I -X utf8 -m fpwin_mcp --root ".\demo" --read-only --doctor
```

Copy the generated `[mcp_servers.fpwin]` section from `fpwin.local.toml` into your Codex configuration, or merge `mcpServers.fpwin` from `fpwin.local.json` into a compatible JSON client. The installer never edits a client's global settings. Reload the service. Try `get_project_status`, `list_projects` and `open_project`. Both configuration files contain absolute local paths. Generate new ones on each machine.

For a standard-library-only query from the repository root, run `python -S -m fpwin_mcp.structure demo/Mixed.pro --view tasks --limit 2`. The MCP server still needs the dependencies installed by `install.py`.

</details>

<details>
<summary><strong>Run an offline comparison without an AI client</strong></summary>

From the portable folder run `.\runtime\python.exe -I -X utf8 -m fpwin_mcp --demo`. For a Python installation, use `.\.venv\Scripts\python.exe` instead.

The demo generates two ASC files in a temporary directory and starts a read-only MCP session. It compares the libraries, reads the diff and follows the call graph to the `counter` instance in `Main`, network 1.

```diff
-    value := value + 1;
+    value := value + 2;
```

The command removes its temporary files on exit. The files in `demo/` stay available for your AI client. You should see `"different": 1` and `"function_block": "FB_Count"`. The command does not open a project from your workstation.

</details>

## Example prompts

**Try the FP-XH serial model** with synthetic inputs. No GR7 installation or project file is required.

> Use trace_gr7_program with an in-memory FP_XH_T spec, offline_model="fp_xh" and view="watch". Hold X0 on to drive R1. Start DT0 and DT1 at 0 and COM1 with tx_ready=false. Run two scans. On scan 2 inject tx_complete=true and rx_hex="4142" on COM1. Show DT0, DT1, R9038, R913A and R913B per scan. No devices or files.

On scan 2, expect `DT0 = 2`, `DT1 = 16961` and all three relays on. [Full request and assumptions](docs/gr7-offline-xh.md)

Try these read-only prompts with the supplied files.

> Use fpwin to compare FB_Count in Line_B.asc with Reference.asc. Show the changed ST line and the caller, network number and instance. Keep this read-only.

Expect the increment to change from 1 to 2 in `FB_Count`. The call is in `Main`, network 1, instance `counter`.

<details>
<summary><strong>More prompts for the v0.26.0 demo files and a new FP0R project</strong></summary>

- “Compare FB_Count in Reference.asc and Line_B.asc against Demo.sul. Which one differs?”
- “Open Mixed.pro. Show each network type in Program_1 and explain how ST network 2 calculates DT101.”
- “Read the raw COM1 station, protocol and speed codes from Mixed.pro. Show PC connection settings separately. Keep the original codes.”
- “Check whether Mixed.pro can be saved for Pro7 7.7.4. List blockers and compare the proposed ST with Legacy.pro. Do not write any files.”
- “Check the GR7 backend. If available, find the network writing R10 in Parallel.fpx and explain the parallel branches. Otherwise read only the header.”
- “Use `inspect_new_gr7_project` to plan an FP_XH_T project. Inputs drives R0 from R8. Main drives R20 from R0 AND (R1 OR R2). Report the step count per block and check the local file backend. Do not write any files.”
- “Use `decode_motion_control` to interpret `16#10000010` for both FP0R F172 and F171. Explain why the same digits select reverse motion in one case and an absolute target in the other.”
- “Plan an FP0R16 project in memory with one network `{"stages":["X0"],"outputs":[{"coil":"Y0"}]}`. Start with X0 and Y0 off. Use `trace_gr7_program` to report Y0 for three scans with X0 off, on and off. Keep the project in memory.”

In [copy mode](#saving-a-copy), try “In Mixed.pro, change the DT100 assignment in Program_1 ST network 2 to 2345. Show the diff before saving a copy.” You can also edit `F_Add` in `Demo.sul`. Keep all examples offline. Never download these files to a PLC.

In copy mode, try a project from scratch.

> Create an FP0R16 project named StationDemo in Pro7 7.7.5.0 format. Set COM1 to station 12. Have MainCycle assign 7 to a global INT named G_Count. Bind MainCycle to Programs. Show the plan, save a new copy, reopen it and check the station and task. Do not start the IDE or connect to a PLC.

The assistant can call `inspect_new_pro7_project` in either mode. In copy mode, pass the same `spec`, the returned `plan_sha256` and a new `name` to `create_pro7_project`. Run `verify_saved_project` on the returned `path`, then `open_project` and `inspect_pro7_build` to check build prerequisites.

</details>

Each stdio process has its own project snapshot. The service opens local files and sends selected results to the client. Check your client's data policies before sharing PLC code with an external model.

## Native additions and monitoring

| Task | Tools in v0.26.0 |
| --- | --- |
| Read or repair a project | `get_project_snapshot` returns all sections in one call. Use `diagnose_pro7_file` on an unreadable .pro. With a matching original, run `inspect_pro7_repair` before `save_pro7_repair`. |
| Review GR7 settings and timing | `get_gr7_system_registers`, `check_gr7_communication` and `analyze_gr7_timing`. Stage serial changes on four FP0R profiles or FP-XH T 32k with `set_gr7_serial_ports`. Retention edits require FP-XH T 32k. |
| Run offline IDE jobs | `inspect_pro7_batch`, `advance_pro7_batch` and `list_pro7_jobs` handle up to 16 ordered steps. Each step uses its own copy. |
| Check native variable imports | Enable `--pro7-ide`. Preview with `inspect_pro7_ide_import`, submit with `import_pro7_ide_csv` and re-export with `export_pro7_ide_csv`. Use `save_pro7_ide_csv_copy` after the results match. |
| Check expected values | `monitor_mewtocol_variables` supports DT/SD bits and WX/WY/WR/WL words assembled from 16 individually authorized contacts. Use `expected` for per-sample differences. |

Ask your assistant to [create a native Pro7 project](docs/new-projects.md) for one of eight supported FP0R, FP0H and FP-XH model groups, define variables, bind tasks and build [sequential function charts (SFCs)](docs/sfc-creation.md) with nested branches and conditional jumps. Project creation and file verification run locally without a template, an IDE or a PLC.

<details>
<summary><strong>Create a sample FP0R project and verify a 7.7.4 copy</strong></summary>

Try [verify_v018.py](examples/verify_v018.py) from the repository root after installing the source package. Use a fresh output directory.

```powershell
.\.venv\Scripts\python.exe -B -X utf8 .\examples\verify_v018.py --output .\trial-v018
```

The script creates an FP0R project in 7.7.5.0 format and saves a 7.7.4.0 compatibility copy. It reopens both files and checks the COM1 station, task binding, all seven transitions and the jump back to `InspectPart`. Expect `verified=true` and `compiled=false`. See [offline build results](#native-additions-and-monitoring) for the separate IDE checks.

</details>

After installing the offline kit or source package, run `.\.venv\Scripts\python.exe -X utf8 examples/native_program.py --output .\work\Named`. The [example](examples/native_program.py) imports three variables, appends external declarations to an existing program, adds a second program to the task and edits inline ST. It verifies copies without starting the IDE. A separate Pro7 7.7.5.0 build of the final copy produced 42 steps, zero errors and zero warnings.

The [native editing guide](docs/native-edits.md) covers copying POUs and their dependencies, renaming variables, updating declarations from CSV and creating LD, FB, FUN and DUT objects. For six FP-XH examples including a hardware configuration transfer, run [new_project.py](examples/new_project.py) with `--output trial-new`.

Use `export_variable_csv` with `dialect="pro7"` for a seven-column global variable export. In copy mode, pass the reviewed page and its `csv_sha256` to `save_variable_csv` to save the page in a separate directory.

- **Inspect an SFC** with `get_sfc_chart` on a native project or a full ASC export. Check each transition's source steps, destination steps and condition. For supported 7.x layouts, use `inspect_pro7_sfc` and `save_pro7_sfc` to edit a copy. Renaming a label updates the jumps that refer to it. Version 6.00.00 charts remain read-only.
- **Change the PLC model** with [template-free migration](docs/new-projects.md). Call `inspect_plc_migration` with the full `target_model`, such as `FP0R 16k C10,C14,C16`. Review `blockers`, `affected_fields` and `non_default_fields` before `save_plc_migration`. Switching between FP-XH and FP0R **resets PLC settings and memory retention boundaries to the target defaults**. It preserves program bodies, declarations, charts, tasks, library references and PC connection settings. Custom PMX or EtherNet/IP blocks prevent this conversion. Within FP-XH, ET to T removes ET-specific settings and the reverse conversion adds defaults. Use `find_plc_templates` for template-based migration.
- **Check serial ports** with `get_plc_serial_ports` before calling `set_plc_serial_port`. You can set the station, baud rate, protocol, data bits, parity and stop bits on FP0R TOOL and COM1, FP0H COM0–2 and FP-XH COM0–3. The [five serial examples](examples/serial.json) use port-specific choices. FP0R TOOL has no Modbus RTU option. PC connection settings are separate.
- **Check addresses and buffers** before building. FP0R16 fixed DT declarations must fit within DT0–DT12314, including the last word of an array. For FP-XH ET and FP0H ET, use `get_plc_ethernet` to check configured user connections, receive buffer overlap and matching global declarations. Review [PLC configuration](docs/plc-configuration.md) and the compiler's reserved DT ranges.

**Offline builds in Pro7 7.7.5.0** produced zero errors and zero warnings on the following test copies.

| Test copy | Compiled steps |
| --- | ---: |
| Migration between FP0R 16k and FP-XH ET | 73 in each direction |
| `Combined`, five SFCs with 57 transitions, three labels and four jumps | 1,286 before editing and 1,286 after editing |
| FP0R SFC example after changing the COM1 station | 187 |
| FP0R 7.7.4.0 compatibility copy upgraded to 7.7.5.0 by the IDE | 187 |

**[v0.26.0 validation](docs/v026.md)** covers **1014 passing tests**. All 96 fields across 12 ports matched in five GR7 and Pro 7 file pairs. Two repaired copies each built with zero errors and three warnings in Pro 7. Three CSV entries matched on re-export. The saved CSV-based copy still needs a full build. See [earlier GR7 simulation results](docs/v024.md) and [IDE builds](docs/offline-validation.md).

Run the [three-service simulation](examples/verify_v022.py) with the portable runtime using `./runtime/python.exe -I -B -X utf8 examples/verify_v022.py`. The exercise uses synthetic data and never connects to hardware.

### Separate communication service

The project server stays offline. Start the [MEWTOCOL-COM service](docs/mewtocol.md) separately to sample authorized DT words and contacts, configure polling triggers or monitor an axis. For an in-memory demo, run `python -m fpwin_mcp.mewtocol --simulate --cpu --read-dt 100:131`.

[Compare saved DT snapshots](docs/dt-recovery.md) offline before considering a restore. Snapshots omit program and system configuration data. Serial and UDP sessions are read-only by default. Explicitly authorized FP-XH USB bench sessions can preview a write of up to eight ordinary DT words. Hardware checks covered a single unused word through write, readback and restore. Full-range restore was rehearsed in memory only.

GR7 itself handled the program uploads used for file checks. MCP has no live program transfer, dedicated C-NET programming session or hardware breakpoints.

## Formats

| Input | Inspection | Changes saved to a new copy |
| --- | --- | --- |
| FPWIN Pro 7 `.pro` | Recognized 7.7.4 and 7.7.5 layouts, objects, declarations, tasks, SFCs, PLC model, configuration and cached library objects | New FP-XH, FP0R and FP0H projects, model changes, ST bodies, individual LD/FBD networks, inline ST, SFC edits, compatibility copies, declarations, task bindings and selected settings |
| `.asc` and ZIP exports | PRG, FB, FUN, DUT and GVL declarations and code, plus recognized configuration-only ASC fragments | ST bodies and LD/FBD networks including inline ST and supported fixed GVL addresses |
| Standalone Pro7 `.sul` | Read FB, FUN, struct DUT and GVL definitions, fields and bodies | Create a library, add, replace or remove objects, edit ST or LD and save a copy. The GVL can be replaced |
| `lib/*.sul` referenced from a project | Inspect cached definitions and compare file digests | Normal saves preserve companion files. Downgrades list any library conversions |
| GR7 `.fpx` | Inspect headers, PBs and program words. Compare two local files and isolate changes to comments and drawings | Edit supported branches, operands and retained drawings. In imported Pro7 `LD_GR` networks, edit only the [verified layouts and fields](docs/pro-edits-extra.md) |

Pro7 can [import GR7 files](https://infohub.industry.panasonic.eu/data/fpwin/en/topics/t-0000014347.html) into its GR/GR7 editor. Read the [conversion restrictions](https://infohub.industry.panasonic.eu/data/fpwin/en/topics/t-0000036458.html) before migrating.

### Pro7 7.7.5 inline ST and 7.7.4 copies

Use `list_ladder_networks` to find ST networks in LD or FBD. Read `st_code` with `get_ladder_network`. Pass the complete replacement body and that network's hash to `set_st_network`. To insert a new network, call `insert_st_network` with the **POU** hash from `get_pou_code` and `after_network` (0 inserts first). Preview and save a copy. A normal save retains the original version. Use `version="7.7.5.0"` when creating a new user library with inline ST.

For a saved 7.7.5.0 `.pro`, run `inspect_pro7_downgrade` and review the diff and blockers. Pass the returned `plan_sha256` to `save_pro7_downgrade` to create a separate 7.7.4.0 folder. ST with empty graphical networks becomes a standalone ST body. With real LD logic, only simple assignments can be lowered to E_MOVE. Check the resulting step count. One conversion to E_MOVE increased it from 47 to 52. Complex mixed logic, unsupported instructions and ambiguous string encodings block conversion. For SFCs, review `sfc_charts` and check the links, actions and transition bodies in the saved copy. A full rebuild in **7.7.4** is still required. See [test results and limitations](docs/pro7-775.md).

### Native Pro7 user libraries

Before starting an installation, call `check_sul_install` with `name`, `path` and optionally `project_path`. Relative library paths use the saved project directory. An existing name and path return `action="skip"` to prevent C5042. Continue only on `should_install=true`. A conflicting registration or missing target stops the operation. This read-only check needs no IDE or vendor DLL. Python builders can use [install_sul_if_needed](fpwin_mcp/sul_install.py) to guard their existing installer.

Open an unprotected Unicode `.sul` directly with `open_project` or start with `create_sul_library`. The portable codec reads and writes formats 99 and 101 tested with Pro7 7.7.4.0. It uses the existing `cryptography>=43` dependency. No host project, Panasonic DLL, Pro7 installation or .NET compiler is required for file operations. System libraries and protected files are outside this scope.

Call `get_sul_status` to test both formats. Expect `available=true`, `backend="portable"` and `vendor_dll=false`. If the test fails, check `reason`. There is no fallback to a vendor component. Use `list_objects` and `get_sul_object` to read definitions. For structural changes pass the current `staged_sha256` to `edit_sul_object`. For ST edits pass the body digest to `set_pou_code`. Preview, save and verify the copy. To validate a caller, install the library in an isolated Pro7 project and rebuild it with the IDE.

Run `python examples/sul.py --output work/sul-demo --name McpCheck` with the installed environment to create, reopen and revise a sample. See the [library guide in Chinese](docs/sul.md).

### Local import and offline build

Install Control FPWIN Pro 7.7.4 or 7.7.5 on an interactive Windows desktop. Save and close any active Pro7 session first. Import, export and full builds run on isolated copies. By default an operator confirms the Pro7 prompt. Keep any one-time approval limited to the reviewed job and out of persistent client settings.

1. Check `get_pro7_status` for `enabled`. Use `open_project` and pass the returned `sha256` as `expected_sha256` to `import_gr7_project` for a saved `.fpx`, or to `compile_project` or `export_pro7_project` for a saved `.pro`.
2. Poll `get_pro7_status` with the same session's `job_id` and `wait_seconds` up to 30. A new dialog can return control early. Review the actual Pro7 prompt and check the exact `batch_path` before approving it. Keep the session open until the IDE exits.
3. For `converted`, open the returned `path` and inspect `get_gr7_program`, `get_gr7_network` and `search_gr7_devices`. Check the conversion notes in `GR_1_README` before requesting a separate build. These views also work on existing imported projects in read-only mode.
4. For `compiled` with `passed=true`, review warnings and call `verify_saved_project` on the new copy. For `compile_errors`, inspect `diagnostics` and pass `next_diagnostic_offset` as `diagnostic_offset` for the next page. The `failed` state covers unverified results. Neither error state publishes a build.
5. For `exported`, call `verify_saved_project` on `path` and check `same_export`. Use `export_path` to inspect the full ASC separately. To save only a native snapshot, pass `include_asc=false` and check for `saved_snapshot`.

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

In the portable folder, generate a new configuration with a separate output directory.

```powershell
.\runtime\python.exe -I -X utf8 -m fpwin_mcp --root .\demo --output .\copies --config toml
```

If you use `install.py`, run it with `--root ".\demo" --output ".\work\demo-copies" --skip-index` then reload the new client settings. Read the current object and digest, stage the change, inspect `preview_changes`, call `save_project` with its `diff_sha256`, then use `verify_saved_project`. Keep the original. Review .fpx copies in GR7 and request a separate full build for .pro copies in Pro7. The server has no PLC download or runtime control tools.

### Native GR7 projects

Use `inspect_new_gr7_project` with `spec={}` for a blank FP0R C32CTT23. Supported model keys are `FP0R16`, `FP0R_C32`, `FP0R_T32`, `FP0R_F32`, `FP0R_C32CTT23` and `FP_XH_T`. Pass the same spec and `plan_sha256` to `create_gr7_project` in copy mode. `edit_gr7_program_block` adds, removes, renames, moves, enables or clones PBs. Clones start disabled. `edit_gr7_network` patches branch lists. `transfer_gr7_networks` moves or copies a range with selected comments. Positions start at 1.

[Run the six-model example](examples/verify_v021.py) to check template-free planning without a DLL. Complete project files require a compatible local backend. The bundled [Branch20.fpx](demo/Branch20.fpx) contains 45 program words. GR7 2.21 displays 47 steps at project level and 2, 41 and 2 in the individual PBs.

For two saved files, call [`compare_gr7_readback`](docs/gr7-readback.md) with `alignment_offset=0`. Review program words and section differences first. Repeated networks may make alignment ambiguous. Timestamp-only changes are listed separately.

Use `inspect_gr7_batch` to compare selected points before and after edits under the same inputs. Stage approved edits with `edit_gr7_batch`. Use `simulate_gr7_controller` for offline stepping and replay. `TMX K0` blocks execution by default. An explicit simulation assumption cannot establish how a real timer behaves.

Call `get_gr7_native_status` or run `--doctor`. The default outer codec uses the verified local `mew_lib.dll` and x86 C# compiler on Windows. To work without Panasonic DLLs on a second machine, prepare an authorized private `.fpxprofile` on the reference machine and pass it via `--fpx-profile`. This profile contains plaintext project data. It supports only the recorded blocks and combinations of them. Unknown blocks stop the operation. A new, unprepared .fpx generally still requires the reference machine. No Panasonic binaries or private files are bundled.

Use `open_project`, `get_gr7_program`, then `get_gr7_network` and `get_gr7_steps` with a PB name or `#1` and a one-based network number. For a confirmed empty row, stage `set_gr7_rung` with `contacts=["R1","/R2"]` and `coil="R3"`. Each edit requires the latest whole-file `sha256`. Use `set_gr7_device` for same-class addresses on X/Y/R/L/T contacts or R/Y/L coils marked `editable=true`. A change in instruction length requires a fully reconstructible network. Use `set_gr7_io_comment` for the primary label and save a copy. Verification compares PBs, words and grids separately from the three sets of address labels. GR7 may reorder labels when saving.

Use `get_gr7_instructions` with `include_flow=true` to see the conditions feeding each output. For supported layouts, `set_gr7_parallel` builds nested branches with 16- or 32-bit comparisons, grouped coils, timers and selected F instructions. Use `copy_gr7_network` to duplicate a verified network into an empty one in the same PB. Use `set_gr7_operand` for a same-type, same-width replacement at an index listed in `editable_operands`. [Runnable two-network example](examples/gr7_parallel.py) · [Mixed branches and profile workflow](docs/gr7-portable.md).

GR7 2.21 opened and re-saved the 27-step FP0R and FP-XH test copies. GR7 2.21 also opened and re-saved the 47-step `Process.fpx` demo. The program and drawing bytes matched. No live PLC was used. On a separate FP-XH ET sample, all 340 networks with program words reassembled byte for byte. This result covers one file. GR7 2.21 rejected both the unchanged and edited ET copies as an unsupported PLC model. [Native workflow and limits in Chinese](docs/gr7-native.md).

### FP-XH positioning

Use `get_pmx_configuration` for channels 0–5 and `get_pmx_table` for tables 1–20. Run `get_pmx_runtime_writes` to locate F385 calls in ST or LD. Where declarations and offsets match, the report maps source members to PMX fields. Dynamic values and execution conditions still need review.

On enabled, independent axes, `set_pmx_axis` and `set_pmx_table` accept integer changes to named control bits, repeat counts, speeds, times and positions. Use the latest `config_sha256` as `expected_sha256`. Check `pmx_runtime` in the preview for possible overrides by F385 calls before saving.

Use `inspect_pmx_channels` and `save_pmx_channels` to synchronize pulse outputs and interpolation pairs 0+1, 2+3 or 4+5. Channels 4 and 5 require a six-axis CPU. Inspect the saved copy in Configurator PMX and run a full build in Pro7. See the [PMX guide](docs/pmx.md).

[Tool reference in Chinese](README.md#工具索引) · [Configuration details](docs/plc-configuration.md) · [Development and tests](CONTRIBUTING.md)

FPWIN-MCP is an independent community project. It is not affiliated with Panasonic.

[Contributing and reporting issues](CONTRIBUTING.md) · [Validation results](docs/status.md)
