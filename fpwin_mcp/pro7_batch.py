"""Independent, ordered, single-step offline jobs. No caller-provided scripts or PID control."""

from .analysis import hash_json
from .project import check
from .workspace import Workspace

SUCCESS = {
    "compile": "compiled",
    "snapshot": "saved_snapshot",
    "export": "exported",
    "import_gr7": "converted",
}


def _input(ws, path, operation):
    check(operation in SUCCESS and isinstance(path, str) and path, "批处理仅接受工程路径和指定操作")
    copy = Workspace(ws.roots, ws.output, read_only=ws.read_only)
    copy.fpx_provider = ws.fpx_provider
    copy.load(path)
    check(all(copy.libs.values()), "配套库缺失，无法固定批次输入")
    check(
        copy.opened.format == ("fpx" if operation == "import_gr7" else "pro"), "操作与输入文件类型不符"
    )
    return copy


def _describe(source, operation):
    return dict(
        path=str(source.path),
        operation=operation,
        source_sha256=source.opened.sha256,
        libraries=dict(source.libs),
        version=getattr(source.opened, "version", None),
    )


class Batches:
    def __init__(self, jobs):
        self.jobs = jobs
        self.plans = {}

    def preview(self, steps):
        check(isinstance(steps, list) and 1 <= len(steps) <= 16, "批次需要 1..16 个离线任务")
        rows = []
        for item in steps:
            check(
                isinstance(item, dict)
                and set(item) == {"operation", "path"}
                and isinstance(item["operation"], str),
                "每项只填写 operation 和 path",
            )
            source = _input(self.jobs.ws, **item)
            rows.append(_describe(source, item["operation"]))
        key = hash_json(rows)
        if key not in self.plans:
            if len(self.plans) >= 32:
                del self.plans[next(iter(self.plans))]
            self.plans[key] = rows
        return dict(
            plan_sha256=key,
            steps=rows,
            ide_started=False,
            read_only=self.jobs.ws.read_only,
            note="按 step 从 1 开始逐项执行。每项分别使用指定的磁盘原件副本，前项输出不自动作为后项输入。",
        )

    def advance(self, plan_sha256, step, previous_job_id=""):
        self.jobs.ws._writable()
        rows = self.plans.get(plan_sha256)
        check(rows and type(step) is int and 1 <= step <= len(rows), "批次已失效或步骤无效，请重新预览")
        if step == 1:
            check(not previous_job_id, "首项请省略前序任务")
        else:
            check(previous_job_id in self.jobs.jobs, "缺少本会话前序任务")
            prev, future = self.jobs.jobs[previous_job_id]
            check(
                prev.get("plan_sha256") == plan_sha256 and prev.get("step") == step - 1,
                "前序任务与本批次不符",
            )
            check(future.done(), "请等待前序任务完成")
            result = future.result()
            check(
                result.get("state") == SUCCESS[prev["operation"]] and result.get("passed", True) is True,
                "前序任务未通过",
            )
            check(
                not any(
                    info.get("previous_job_id") == previous_job_id for info, _ in self.jobs.jobs.values()
                ),
                "前序任务已用于推进，先查询任务历史",
            )
        row = rows[step - 1]
        current = _input(self.jobs.ws, row["path"], row["operation"])
        check(_describe(current, row["operation"]) == row, "输入工程或配套库已变化，请重新预览")
        return self.jobs.start(
            row["operation"],
            row["source_sha256"],
            workspace=current,
            batch=dict(
                plan_sha256=plan_sha256, step=step, step_count=len(rows), previous_job_id=previous_job_id
            ),
        )

    def history(self, offset=0, limit=40, plan_sha256=""):
        check(0 <= offset and 1 <= limit <= 100, "offset 从 0 开始，limit 为 1..100")
        fields = (
            "job_id",
            "operation",
            "started_at",
            "source_sha256",
            "plan_sha256",
            "step",
            "step_count",
            "previous_job_id",
            "pro7_version",
        )
        found = []
        for info, future in reversed(self.jobs.jobs.values()):
            if plan_sha256 and info.get("plan_sha256") != plan_sha256:
                continue
            row = {k: info[k] for k in fields if k in info}
            if future.done():
                result = future.result()
                row.update(state=result["state"], diagnostic_total=len(result.get("diagnostics", [])))
                for field in ("passed", "path", "sha256"):
                    if field in result:
                        row[field] = result[field]
            else:
                row.update(state="running")
            found.append(row)
        return dict(
            total=len(found),
            items=found[offset : offset + limit],
            next_offset=offset + limit if offset + limit < len(found) else None,
        )
