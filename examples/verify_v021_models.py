"""Exercise template-free Pro7 creation and migration in memory with synthetic SFC and serial settings."""

import json
from collections import Counter

from fpwin_mcp import __version__, model_change, new_project, sfc, sfc_edit

if __package__:
    from .verify_v018 import SPEC
else:
    from verify_v018 import SPEC

MODELS = ("ET", "T", "FP0R16", "FP0R_C32", "FP0R_T32", "FP0R_F32", "FP0H_T", "FP0H_ET")


def require(value, case):
    if not value:
        raise ValueError(case)


def graph(p):
    item = p.find(SPEC["charts"][0]["name"])
    result = sfc.read_chart(p, item)
    require(result["linked_transitions"] == result["transitions"] == 7, p.plc)
    return result["items"]


def run():
    rows = []
    actions = Counter()
    checks = 0
    for version in ("7.7.4.0", "7.7.5.0"):
        sources = {}
        for key in MODELS:
            serial = {"COM1": dict(station=12, buffer_start=300, buffer_words=16)}
            spec = SPEC | dict(model=key, version=version, serial=serial)
            report, project = new_project.plan(spec)
            p = sfc_edit.read_project(project.binary)
            require(p.version == version and p.sha256 == report["sha256"], (version, key))
            require(p.config.serial_receive_buffers()["COM1"]["last"] == 315, (version, key))
            sources[p.plc] = p
        require(sources.keys() == set(model_change.MODELS), version)
        checks += len(sources)
        for model, p in sources.items():
            chart = graph(p)
            for target in sources.keys() - {model}:
                case = (version, model, target)
                info, candidate = model_change.plan(p, {}, target)
                require(candidate and not info["uses_template"], (case, info["blockers"]))
                q = sfc_edit.read_project(candidate.binary)
                require(q.plc == target and q.version == version and q.sha256 == info["sha256"], case)
                require(p.sources == q.sources and p.tasks == q.tasks and graph(q) == chart, case)
                action = info["field_action"]
                settings = q.config.serial_receive_buffers()["COM1"]
                if action == "reset_controller_defaults":
                    require(settings["status"] == "zero_capacity", case)
                else:
                    require(settings["last"] == 315, case)
                actions[action] += 1
                rows.append(
                    dict(version=version, source=model, target=target, action=action, checked=True)
                )
    return dict(
        version=__version__,
        created=checks,
        conversions=len(rows),
        actions=dict(actions),
        cases=sorted(rows, key=lambda x: (x["version"], x["source"], x["target"])),
        connected_to_plc=False,
        started_ide=False,
        compiled=False,
    )


if __name__ == "__main__":
    print(json.dumps(run(), indent=2, ensure_ascii=False))
