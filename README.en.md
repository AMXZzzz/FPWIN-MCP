<p align="center">
  <img src="docs/assets/readme-header.svg" width="520" alt="">
</p>

<h1 align="center">FPWIN-MCP</h1>

<p align="center">
  <strong>Panasonic PLC projects for AI assistants</strong><br>
  A local MCP server for FPWIN Pro 7 and GR7, built for Codex and other AI clients.
</p>

<p align="center">
  <a href="https://github.com/AMXZzzz/FPWIN-MCP/releases/tag/v0.20.0"><img src="docs/assets/readme-checks.svg" alt="v0.20.0 · 441 local tests passed"></a>
  <a href="#connect"><img src="docs/assets/readme-runtime.svg" alt="Python 3.11+ · MCP stdio"></a>
</p>

<p align="center">
  <a href="https://github.com/AMXZzzz/FPWIN-MCP/releases/download/v0.20.0/FPWIN-MCP-0.20.0-win-x64-portable.zip"><strong>Download ZIP</strong></a> ·
  <a href="https://github.com/AMXZzzz/FPWIN-MCP/releases/download/v0.20.0/FPWIN-MCP-0.20.0-demo.zip">Demo</a> ·
  <a href="https://github.com/AMXZzzz/FPWIN-MCP/releases/tag/v0.20.0">Release</a> ·
  <a href="https://amxzzzz.github.io/FPWIN-MCP/en/">Site</a> ·
  <a href="README.md">中文</a>
</p>

**[v0.20.0](https://github.com/AMXZzzz/FPWIN-MCP/releases/tag/v0.20.0) · Build GR7 projects with your AI assistant.** Start an FP0R or FP-XH project without a template, add or reorder program blocks, edit nested branches and move networks with their comments. Planning needs no DLL. Writing a complete `.fpx` requires a compatible local backend. [Guide](#native-gr7-projects) · [Three-block example](demo/Branch20.fpx) · [Offline verification](docs/offline-validation.md)

## Ask your AI assistant to install FPWIN-MCP

Copy the entire prompt into an AI assistant that can download files, run local commands and configure MCP. It starts with read-only access to the bundled demos. You can also [set up the demo manually](#demo).

```text
Install and verify FPWIN-MCP for the current AI client. Name the stdio service fpwin.
Allow read-only access to the bundled demo folder only. Do not connect to a PLC.

Get the latest stable release from https://github.com/AMXZzzz/FPWIN-MCP/releases/latest
On Windows x64, verify *-win-x64-portable.zip against the matching SHA256SUMS.
Extract it into my user directory. From the folder containing runtime, run this check.
.\runtime\python.exe -I -X utf8 -m fpwin_mcp --root .\demo --read-only --doctor
On other platforms, check the release README for compatibility. If supported, install
in an isolated Python environment and run the equivalent read-only check.

If it passes, replace --doctor with --config toml (Codex) or --config json (mcpServers).
Back up the client settings and merge only fpwin. Reuse a matching entry.
Ask before replacing a conflicting entry. Reload the service and call get_project_status
and list_projects through fpwin. Confirm read-only mode and check for Mixed.pro.
Report the version, install path and results. If I need to grant access or restart
the client, tell me what remains unverified.
```

## Demo

The Windows x64 portable package includes Python and [nine synthetic test files](demo/README.md). Try the first prompt with `Mixed.pro` without installing Panasonic software or connecting a PLC.

1. **Extract** the [portable package](https://github.com/AMXZzzz/FPWIN-MCP/releases/download/v0.20.0/FPWIN-MCP-0.20.0-win-x64-portable.zip) and open PowerShell in the folder containing `runtime`.
2. **Connect** by running the command below. Merge the printed `[mcp_servers.fpwin]` section into your Codex configuration and reload the service. Other clients can use [JSON](#connect).
3. **Ask** your assistant to inspect the demo and check its answer.

```powershell
.\runtime\python.exe -I -X utf8 -m fpwin_mcp --root .\demo --read-only --config toml
```

> Use fpwin to open `Mixed.pro`. Find the inline ST network in `Program_1`. What value is assigned to DT100 and how is DT101 calculated? Keep this read-only.

**Expected result**　Network **2** sets `DT100` to `1234`. The statement `DT101 := DT100 + 2` gives `1236`.

[Connect](#connect) · [Example prompts](#example-prompts) · [Native editing](#native-additions-and-monitoring) · [Formats](#formats) · [Manuals](#manuals) · [Saving a copy](#saving-a-copy)

## What you can ask your AI assistant to do

| Task | What you can check | Guide |
| --- | --- | --- |
| Explore projects | Tasks, FB calls, nested DUT fields and SFC transitions | [Project structure](docs/native-projects.md) |
| Create Pro7 projects | Eight model groups across FP-XH, FP0R and FP0H, with nested SFC branches and conditional jumps | [New projects](docs/new-projects.md) · [SFCs](docs/sfc-creation.md) |
| Edit code | Copy POUs with dependencies, change ST, LD or inline ST, prepare a 7.7.4 copy | [Editing](docs/native-edits.md) · [Compatibility](docs/pro7-775.md) |
| Manage libraries | Read and write unprotected `.sul` files and check for duplicate installations | [User libraries](docs/sul.md) |
| Review configuration | Serial ports, retention, positioning tables and the impact of changing PLC models | [PLC settings](docs/plc-configuration.md) · [PMX](docs/pmx.md) |
| Write GR7 projects | Plan and create native `.fpx` files for two model groups, manage PBs, edit branches and transfer networks | [GR7](#native-gr7-projects) |
| Search local manuals | Instructions, supported models and original help pages | [Offline reference](docs/offline-manual.md) |
| Build offline | Errors, warnings and step counts for a project copy using an installed Pro7 IDE | [Build and export](docs/pro7-automation.md) |

**Read-only · 65 tools** for inspection and review. **Copy mode · 108 tools** for planning, editing and verifying new files. The project server has no PLC connection. [MEWTOCOL](docs/mewtocol.md) runs as a separate service.

> [!IMPORTANT]
> Check the plan before saving. Switching PLC families resets the hardware configuration, serial station and retention settings to the target defaults. Rebuild copies in the target Pro7 version. Check what project code and paths your AI client may share with a cloud model.

## Connect

| Download v0.20.0 | Choose this if you want to… |
| --- | --- |
| **[Windows x64 portable](https://github.com/AMXZzzz/FPWIN-MCP/releases/download/v0.20.0/FPWIN-MCP-0.20.0-win-x64-portable.zip)** | Use the bundled Python runtime and [start with the demo](#demo) |
| [Windows x64 offline kit](https://github.com/AMXZzzz/FPWIN-MCP/releases/download/v0.20.0/FPWIN-MCP-0.20.0-win-amd64-cpython312-offline.zip) | Install offline with 64-bit CPython 3.12 |
| [Source ZIP](https://github.com/AMXZzzz/FPWIN-MCP/releases/download/v0.20.0/FPWIN-MCP-0.20.0-source.zip) | Develop with Python 3.11+ and install dependencies from your package index |
| [Python wheel](https://github.com/AMXZzzz/FPWIN-MCP/releases/download/v0.20.0/fpwin_mcp-0.20.0-py3-none-any.whl) | Use an existing environment and supply dependencies separately |
| [Demo only](https://github.com/AMXZzzz/FPWIN-MCP/releases/download/v0.20.0/FPWIN-MCP-0.20.0-demo.zip) | Point an existing fpwin service at the nine test files |

[SHA-256 checksums](https://github.com/AMXZzzz/FPWIN-MCP/releases/download/v0.20.0/SHA256SUMS) · [Release notes](https://github.com/AMXZzzz/FPWIN-MCP/releases/tag/v0.20.0) · [Portable guide](docs/portable.md)

In the portable folder, run `.\demo-check.cmd` to check the connection and print a read-only JSON configuration. To generate just the configuration, choose `--config toml` for Codex or `--config json` for clients using `mcpServers`.

```powershell
.\runtime\python.exe -I -X utf8 -m fpwin_mcp --root .\demo --read-only --config json
```

Merge the `fpwin` entry into your existing settings. Reload the service and try `get_project_status` and `list_projects`. Regenerate the configuration after moving the folder or changing computers.

<details>
<summary><strong>Install from source or the CPython 3.12 offline kit</strong></summary>

On Windows x64, install 64-bit CPython 3.12. Extract the offline kit and open PowerShell in the folder containing `install.py`. To use Git instead, get the tagged source with the commands below. The source installer uses the configured package index.

```powershell
git clone --branch v0.20.0 --depth 1 https://github.com/AMXZzzz/FPWIN-MCP.git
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

Try these read-only prompts with the supplied files.

> Use fpwin to compare FB_Count in Line_B.asc with Reference.asc. Show the changed ST line and the caller, network number and instance. Keep this read-only.

Expect the increment to change from 1 to 2 in `FB_Count`. The call is in `Main`, network 1, instance `counter`.

<details>
<summary><strong>More prompts for the v0.20.0 demo files and a new FP0R project</strong></summary>

- “Compare FB_Count in Reference.asc and Line_B.asc against Demo.sul. Which one differs?”
- “Open Mixed.pro. Show each network type in Program_1 and explain how ST network 2 calculates DT101.”
- “Read the raw COM1 station, protocol and speed codes from Mixed.pro. Show PC connection settings separately. Keep the original codes.”
- “Check whether Mixed.pro can be saved for Pro7 7.7.4. List blockers and compare the proposed ST with Legacy.pro. Do not write any files.”
- “Check the GR7 backend. If available, find the network writing R10 in Parallel.fpx and explain the parallel branches. Otherwise read only the header.”
- “Use `inspect_new_gr7_project` to plan an FP_XH_T project. Inputs drives R0 from R8. Main drives R20 from R0 AND (R1 OR R2). Report the step count per block and check the local file backend. Do not write any files.”

In [copy mode](#saving-a-copy), try “In Mixed.pro, change the DT100 assignment in Program_1 ST network 2 to 2345. Show the diff before saving a copy.” You can also edit `F_Add` in `Demo.sul`. Keep all examples offline. Never download these files to a PLC.

With **v0.20.0** in copy mode, try a project from scratch.

> Create an FP0R16 project named StationDemo in Pro7 7.7.5.0 format. Set COM1 to station 12. Have MainCycle assign 7 to a global INT named G_Count. Bind MainCycle to Programs. Show the plan, save a new copy, reopen it and check the station and task. Do not start the IDE or connect to a PLC.

The assistant can call `inspect_new_pro7_project` in either mode. In copy mode, pass the same `spec`, the returned `plan_sha256` and a new `name` to `create_pro7_project`. Run `verify_saved_project` on the returned `path`, then `open_project` and `inspect_pro7_build` to check build prerequisites.

</details>

Each stdio process has its own project snapshot. The service opens local files and sends selected results to the client. Check your client's data policies before sharing PLC code with an external model.

## Native additions and monitoring

With **v0.20.0**, ask your assistant to [create a native Pro7 project](docs/new-projects.md) for one of eight supported FP0R, FP0H and FP-XH model groups, define variables, bind tasks and build [sequential function charts (SFCs)](docs/sfc-creation.md) with nested branches and conditional jumps. Project creation and file verification run locally without a template, an IDE or a PLC.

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

- **Inspect an SFC** with `get_sfc_chart` on a native project or a full ASC export. Check each transition's source steps, destination steps and condition. For supported 7.x layouts, use `inspect_pro7_sfc` and `save_pro7_sfc` to edit a copy. Renaming a label updates the jumps that refer to it. Version 6.00.00 charts remain read-only.
- **Change the PLC model** with [template-free migration](docs/new-projects.md). Call `inspect_plc_migration` with the full `target_model`, such as `FP0R 16k C10,C14,C16`. Review `blockers`, `affected_fields` and `non_default_fields` before `save_plc_migration`. Switching between FP-XH and FP0R **resets PLC settings and memory retention boundaries to the target defaults**. It preserves program bodies, declarations, charts, tasks, library references and PC connection settings. Custom PMX or EtherNet/IP blocks prevent this conversion. Within FP-XH, ET to T removes ET-specific settings and the reverse conversion adds defaults. Use `find_plc_templates` for template-based migration.
- **Check serial ports** with `get_plc_serial_ports` before calling `set_plc_serial_port`. v0.20.0 supports station, baud rate, protocol, data bits, parity and stop bits on FP0R TOOL and COM1, FP0H COM0–2 and FP-XH COM0–3. The [five serial examples](examples/serial.json) use port-specific choices. FP0R TOOL has no Modbus RTU option. PC connection settings are separate.
- **Check addresses and buffers** before building. FP0R16 fixed DT declarations must fit within DT0–DT12314, including the last word of an array. For FP-XH ET and FP0H ET, use `get_plc_ethernet` to check configured user connections, receive buffer overlap and matching global declarations. Review [PLC configuration](docs/plc-configuration.md) and the compiler's reserved DT ranges.

**Offline builds in Pro7 7.7.5.0** produced zero errors and zero warnings on the following test copies.

| Test copy | Compiled steps |
| --- | ---: |
| Migration between FP0R 16k and FP-XH ET | 73 in each direction |
| `Combined`, five SFCs with 57 transitions, three labels and four jumps | 1,286 before editing and 1,286 after editing |
| FP0R SFC example after changing the COM1 station | 187 |
| FP0R 7.7.4.0 compatibility copy upgraded to 7.7.5.0 by the IDE | 187 |

The [v0.20.0 offline verification](docs/offline-validation.md) covers **441 passing tests** and 25 builds in Pro7 7.7.4 and 7.7.5 with zero errors and 13 warnings in total. The downgraded five-chart SFC built in the original **7.7.4 IDE** with 1,286 steps and no warnings or errors. GR7 2.21 opened and re-saved both generated projects. Only the timestamps changed. No PLC was connected. See [verification scope](docs/status.md).

The engineering service stays offline. A [separate MEWTOCOL-COM service](docs/mewtocol.md) can list local ports, probe one configured station, read bounded DT ranges and sample CPU status, R/X/Y contacts and special DT registers. UDP and serial sessions are read-only. DT writes are opt-in on TCP and the simulator. Use `python -m fpwin_mcp.mewtocol --simulate` for the in-memory, read-only mode. Tests cover the simulator, TCP/UDP loopback and a mock serial port.

## Formats

| Input | Inspection | Changes saved to a new copy |
| --- | --- | --- |
| FPWIN Pro 7 `.pro` | Recognized 7.7.4 and 7.7.5 layouts, objects, declarations, tasks, SFCs, PLC model, configuration and cached library objects | New FP-XH, FP0R and FP0H projects, model changes, ST bodies, individual LD/FBD networks, inline ST, SFC edits, compatibility copies, declarations, task bindings and selected settings |
| `.asc` and ZIP exports | PRG, FB, FUN, DUT and GVL, declarations and code | ST bodies and LD/FBD networks including inline ST and supported fixed GVL addresses |
| Standalone Pro7 `.sul` | Read FB, FUN, struct DUT and GVL definitions, fields and bodies | Create a library, add, replace or remove objects, edit ST or LD and save a copy. The GVL can be replaced |
| `lib/*.sul` referenced from a project | Inspect cached definitions and compare file digests | Normal saves preserve companion files. Downgrades list any library conversions |
| GR7 `.fpx` | Inspect headers, native PBs, ladder cells, program words, output conditions and three sets of I/O comments | Rebuild supported branches with comparisons, coils, timers and selected F instructions. Copy verified networks and edit eligible operands, addresses and primary I/O comments. Converted LD_GR remains read-only |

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

Install Control FPWIN Pro 7.7.4 or 7.7.5 on an interactive Windows desktop. Save and close any active Pro7 session first. Import, export and full builds run on isolated copies and require confirmation in Pro7. The local integration was tested with the Chinese IDE.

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

Use `inspect_new_gr7_project` with `spec={}` for a blank FP0R C32CTT23 or choose `model="FP_XH_T"`. Pass the same spec and `plan_sha256` to `create_gr7_project` in copy mode. `edit_gr7_program_block` adds, removes, renames, moves, enables or clones PBs. Clones start disabled. `edit_gr7_network` patches lists inside a branch tree. `transfer_gr7_networks` moves or copies a range including selected comment rows. Positions start at 1.

The [stdio example](examples/verify_v020.py) runs a template-free plan without a DLL. Add `--write-fpx` with an appropriate full-file backend to create and re-open a three-block, eight-network example. [Branch20.fpx](demo/Branch20.fpx) contains 45 program words. GR7 2.21 displays 47 steps at project level and 2, 41 and 2 in the individual PBs. See the [Chinese guide](docs/gr7-020.md) for examples and editing limits.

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
