import asyncio
import ctypes
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from fpwin_mcp import project_csv
from fpwin_mcp.new_project import plan
from fpwin_mcp.pro7_ide import EXPORT_ALL, Session, Windows, _menu_supported
from fpwin_mcp.project import Project
from fpwin_mcp.server import create_server
from fpwin_mcp.workspace import Workspace

TEXT = """SECTION;COMMON
ENTRYNUMBER;4
PROJECT;Demo.pro
COMMENT;""
Control FPWIN Pro7;7.7.5.0

SECTION;GLOBAL_VARS
LIBNUMBER;1
LIBNAME;Project
VARNUMBER;
VAR_GLOBAL;Total;%MW5.3245;DT3245;INT;1;"原始"
SECTION;TASK_POOL
TASKNUMBER;27
TASKNAME;程序
VARNUMBER;0
SECTION;POU_POOL
POUNUMBER;1
POUNAME;MainDemo
VARNUMBER;
VAR;MainDemo.State;%MW5.3246;DT3246;INT;2;"局部"
VAR_EXTERNAL;MainDemo.Total;%MW5.3245;DT3245;INT;1;"原始"
SECTION;TYPE
TYPENUMBER;0
SECTION;PLC_CONFIG
"""
EDITED = TEXT.replace('1;"原始"', '3;"新值"').replace('2;"局部"', '4;"本地"')


class Variables(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.project = plan(
            dict(
                definitions=[
                    dict(
                        kind="PRG",
                        name="MainDemo",
                        externals=["Total"],
                        variables=[dict(name="State", type="INT", initial="2", comment="局部")],
                        code="Total := State;",
                    )
                ],
                global_variables=[dict(name="Total", type="INT", initial="1", comment="原始")],
            )
        )[1]
        (self.root / "Demo.pro").write_bytes(self.project.binary)
        self.file = self.root / "Demo.csv"
        self.file.write_text(EDITED, encoding="utf-16")
        self.ws = Workspace([self.root], self.root / "out")
        self.ws.load("Demo.pro")

    def test_round_trip(self):
        for before in (TEXT, TEXT.replace(";", ","), "\ufeff" + TEXT):
            r, candidate = project_csv.plan(self.project, {}, before)
            self.assertEqual(r["matched"], 3)
            self.assertFalse(r["can_save"])
            self.assertEqual(candidate.sha256, self.project.sha256)
        r, candidate = self.ws.variable_plan(owner="*", csv_path="Demo.csv")
        self.assertEqual(len(r["changes"]), 3)
        self.assertEqual(len(r["preserved_auto_addresses"]), 2)
        self.assertFalse(r["native_menu_import"])
        saved = self.ws.save_variables("Copy", r["plan_sha256"], owner="*", csv_path="Demo.csv")
        result = Project(Path(saved["path"]).read_bytes())
        self.assertEqual(result.sha256, candidate.sha256)
        self.assertFalse(project_csv.plan(result, {}, EDITED)[0]["can_save"])
        self.assertEqual(result.sources, self.project.sources)
        self.assertEqual(result.tasks, self.project.tasks)
        self.assertEqual(result.find("GVL")["variables"][0]["address"], "")
        self.assertEqual([x["initial"] for x in result.find("MainDemo")["variables"]], ["4", "3"])
        self.assertEqual((self.root / "Demo.pro").read_bytes(), self.project.binary)

    def test_delimiter_quotes_and_external_link(self):
        edit = TEXT.replace('1;"原始"', '3;"新;值 ""G"""', 1)
        report, candidate = project_csv.plan(self.project, {}, edit)
        self.assertEqual(len(report["changes"]), 2)
        self.assertEqual(candidate.find("MainDemo")["variables"][1]["comment"], '新;值 "G"')

    def test_wrong_owner_alias_duplicate_or_external_only(self):
        for bad in [
            TEXT.replace("MainDemo.State", "Alien.State"),
            TEXT.replace("MainDemo.Total;%MW5.3245;DT3245", "MainDemo.Total;%MW5.3248;DT3248"),
            TEXT.replace("PLC_CONFIG", "TASK_POOL"),
            TEXT.replace(";DT3246;", ";DT3247;"),
            TEXT.replace(";INT;2;", ";WORD;2;"),
            TEXT.replace("MainDemo.State", "MainDemo.Total"),
            TEXT.replace("7.7.5.0", "7.7.4.0"),
            TEXT.replace("VAR_EXTERNAL;", "VAR;"),
            TEXT.replace("LIBNAME;Project", "LIBNAME;Library"),
            TEXT[: TEXT.index("VAR;")] + TEXT[TEXT.index("VAR_EXTERNAL;") :],
            TEXT.replace('1;"原始"\nSECTION;TYPE', '1;"修改引用"\nSECTION;TYPE'),
        ]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.ws.variable_plan(owner="*", variables_csv=bad)
        with self.assertRaises(ValueError):
            self.ws.variable_plan(owner="*", variables_csv=TEXT, add_missing=True)

    def test_drift(self):
        report, _ = self.ws.variable_plan(owner="*", csv_path="Demo.csv")
        self.file.write_text(EDITED.replace("本地", "其他"), encoding="utf-16")
        with self.assertRaises(ValueError):
            self.ws.save_variables("Wrong", report["plan_sha256"], owner="*", csv_path="Demo.csv")
        self.assertFalse((self.root / "out" / "Wrong").exists())

    def test_server_opt_in_and_file_import(self):
        async def run():
            basic = create_server(self.ws)
            enabled = create_server(self.ws, pro7_ide=True)
            extra = {t.name for t in await enabled.list_tools()} - {
                t.name for t in await basic.list_tools()
            }
            self.assertEqual(
                extra,
                {
                    "get_pro7_windows",
                    "open_pro7_ide_copy",
                    "export_pro7_ide_csv",
                    "manage_pro7_window",
                    "verify_pro7_ide_csv",
                    "inspect_pro7_ide_import",
                    "import_pro7_ide_csv",
                    "save_pro7_ide_csv_copy",
                },
            )
            self.assertEqual((await enabled.call_tool("get_pro7_windows", {}))[1]["state"], "idle")
            opts = dict(owner="*", csv_path="Demo.csv")
            plan = (await basic.call_tool("inspect_pro7_variables", opts))[1]
            saved = (
                await basic.call_tool(
                    "save_pro7_variables", dict(**opts, plan_sha256=plan["plan_sha256"], name="Edited")
                )
            )[1]
            self.assertEqual(saved["sha256"], plan["sha256"])

        asyncio.run(run())
        with self.assertRaises(ValueError):
            create_server(Workspace([self.root], read_only=True), pro7_ide=True)


class WindowsMessageTests(unittest.TestCase):
    """Exercise the production window adapter with a simulated set of processes and controls."""

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.path = self.root / "Copy.pro"
        self.target = self.root / "变量 表.csv"
        self.driver = Windows()
        self.proc = Mock(pid=12)
        self.proc.poll.return_value = None
        self.gui = gui = Mock()
        process = Mock()
        self.enterContext(patch.dict(sys.modules, {"win32gui": gui, "win32process": process}))
        process.GetWindowThreadProcessId.side_effect = lambda h: (1, 12 if h != 9 else 99)
        self.handles = [9, 1]
        self.children = [3, 4]
        self.text = {
            1: "Copy.pro - Control FPWIN Pro 7",
            2: "导出到文件",
            3: "",
            4: "保存(&S)",
            9: "Copy.pro - Control FPWIN Pro 7",
        }
        gui.EnumWindows.side_effect = lambda f, ctx: [f(h, ctx) for h in self.handles]
        gui.EnumChildWindows.side_effect = lambda p, f, ctx: [f(h, ctx) for h in self.children]
        gui.GetWindowText.side_effect = self.text.__getitem__
        gui.GetClassName.side_effect = {
            1: "Frame",
            2: "#32770",
            3: "Edit",
            4: "Button",
            5: "Edit",
        }.__getitem__
        gui.GetDlgCtrlID.side_effect = {3: 1148, 4: 1, 5: 1001}.__getitem__
        gui.IsWindowVisible.return_value = gui.IsWindowEnabled.return_value = True
        gui.IsIconic.return_value = False
        gui.GetWindowPlacement.return_value = (0, 1, (0, 0), (0, 0), (0, 0, 640, 480))
        gui.IsChild.return_value = True
        gui.GetWindow.return_value = 1
        self.enterContext(patch("fpwin_mcp.pro7_dialog._read_text", side_effect=self.text.__getitem__))

    def test_bound_dialog_and_exact_output(self):
        def fill(h, msg, w, ptr, flags, timeout):
            self.assertEqual((h, msg, w, flags, timeout), (3, 12, 0, 2, 1500))
            self.text[h] = ctypes.wstring_at(ptr)

        self.gui.SendMessageTimeout.side_effect = fill
        self.driver.act(self.proc, self.path, (1,), "export")
        self.gui.PostMessage.assert_called_once_with(1, 0x111, EXPORT_ALL, 0)
        self.handles.append(2)
        self.driver.respond(self.proc, self.path, (1, 2), "export", self.target)
        self.assertEqual(self.text[3], str(self.target))
        self.gui.PostMessage.assert_called_with(4, 0xF5, 0, 0)

    def test_wrong_owner_duplicate_control_or_failed_path_check(self):
        self.handles.append(2)

        def blocked():
            with self.assertRaises(ValueError):
                self.driver.respond(self.proc, self.path, (1, 2), "export", self.target)
            self.gui.PostMessage.assert_not_called()

        self.gui.GetWindow.return_value = 9
        blocked()
        self.gui.GetWindow.return_value = 1
        self.children.append(5)
        blocked()
        self.children.pop()
        self.gui.SendMessageTimeout.assert_not_called()
        blocked()
        self.text[3] = str(self.target)
        self.target.touch()
        blocked()
        self.proc.poll.return_value = 0
        blocked()


class Fake:
    def __init__(self):
        self.proc = Mock()
        self.proc.poll.return_value = None
        self.dialog = None
        self.actions = []
        self.prompt = "compile"

    def launch(self, exe, path, sha):
        self.path = path
        return self.proc

    def observe(self, proc, path):
        if self.dialog:
            return dict(state="blocked", dialog=self.dialog, dialogs=1), (1, 2)
        return dict(state="ready", minimized=False, dialogs=0), (1,)

    def act(self, proc, path, ids, action):
        self.actions.append(action)
        if action == "export":
            self.dialog = self.prompt

    def respond(self, proc, path, handles, kind, target):
        self.actions.append("answer_" + kind)
        if kind == "compile":
            self.dialog = "export"
        elif kind == "export":
            self.dialog = None
            target.write_text(TEXT.replace("Demo.pro", str(path)), encoding="utf-16")


class WindowsTests(unittest.TestCase):
    def setUp(self):
        Variables.setUp(self)
        self.backend = Fake()
        self.session = Session(self.ws, self.backend)
        self.enterContext(
            patch("fpwin_mcp.pro7.locate", return_value=(self.root / "fpwinpro.exe", "7.7.5.0"))
        )
        self.enterContext(patch("fpwin_mcp.pro7.idle", return_value=True))
        self.enterContext(patch("fpwin_mcp.pro7_ide._menu_supported", return_value=True))
        self.opened = self.session.open(self.project.sha256)
        self.args = (self.opened["session_id"], self.opened["window_token"])

    def test_live_session_is_not_reused(self):
        with self.assertRaises(ValueError):
            self.session.open(self.project.sha256)
        self.assertNotEqual(self.backend.path, self.ws.path)
        self.assertEqual(self.backend.path.read_bytes(), self.project.binary)
        self.session.manage(*self.args, "restore")
        with self.assertRaises(ValueError):
            self.session.manage(*self.args, "close")
        state = self.session.status()
        self.backend.dialog = "other"
        with self.assertRaises(ValueError):
            self.session.manage(state["session_id"], state["window_token"], "close")
        self.assertEqual(self.backend.actions, ["restore"])

    def test_no_confirmation_fallback(self):
        result = self.session.export(*self.args)
        self.assertTrue(result["requires_attention"])
        self.assertEqual(self.backend.actions, ["export"])
        self.assertFalse(result["verified"])

    def test_unknown_dialog_exited_pid_and_raw_action(self):
        with self.assertRaises(ValueError):
            self.session.manage(*self.args, "WM_COMMAND")
        self.backend.prompt = "other"
        result = self.session.export(*self.args, allow_compile=True)
        self.assertEqual(result["dialog"], "other")
        self.assertEqual(self.backend.actions, ["export"])
        self.backend.proc.poll.return_value = 0
        self.backend.proc.returncode = 0
        self.assertEqual(self.session.status()["state"], "exited")

    def test_export(self):
        result = self.session.export(*self.args, allow_compile=True)
        self.assertTrue(result["verified"])
        self.assertEqual(self.backend.actions, ["export", "answer_compile", "answer_export"])
        path = Path(result["csv_path"])
        self.assertEqual(path.parent, self.backend.path.parent)
        path.write_text(EDITED.replace("Demo.pro", str(self.backend.path)), encoding="utf-16")
        self.assertFalse(self.session.verify(self.args[0])["verified"])
        path.write_text(
            TEXT.replace("Demo.pro", str(self.root / self.backend.path.name)), encoding="utf-16"
        )
        with self.assertRaisesRegex(ValueError, "工程路径"):
            self.session.verify(self.args[0])
        path.write_text(TEXT, encoding="utf-16")
        with self.assertRaises(ValueError):
            self.session.verify(self.args[0])

    def test_wrong_version_or_unknown_menu(self):
        self.assertFalse(_menu_supported(self.root / "missing.exe"))
        self.session.supported = False
        with self.assertRaises(ValueError):
            self.session.export(*self.args)
        self.assertEqual(self.backend.actions, [])
