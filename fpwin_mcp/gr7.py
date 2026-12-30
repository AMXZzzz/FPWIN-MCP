"""Header-only inspection is portable. Explicit program queries load the native reader."""

from __future__ import annotations

import re
import struct
from datetime import datetime

from .project import check, digest

SIGNATURE = bytes.fromhex("00000000 fffe 010a")
HEADER_SIZE = 448
# GR7 2.21, empty projects. These are observations, not a universal CPU enumeration.
SAMPLES = {
    "00c8004a": "FP0R C32CTT23",
    "00c80046": "FP0R C10, C14, C16",
    "00c80047": "FP0R C32",
    "00c80048": "FP0R T32",
    "00c80049": "FP0R F32",
    "006400a5": "FP-XH C30T, 40T, 60T",
    "006400ae": "FP-XH C40ET, C60ET",
}
LIMIT = "当前为 .fpx 文件头快照。调用 get_gr7_program 直接读取原生 PB，或 import_gr7_project 单独转换至 .pro。"


def valid_payload_size(stored, declared):
    # Aligned GR7 bodies occur both with and without a final full block of zeros.
    return stored % 16 == 0 and 0 < declared <= stored and stored - declared <= 16


def _timestamp(raw):
    if raw in (b"-" * 18, bytes(18)):
        return None
    check(re.fullmatch(rb"[0-9]{4}/[0-9]{2}/[0-9]{4}:[0-9]{2}:[0-9]{2}", raw), "GR7 时间格式异常")
    try:
        value = datetime.strptime(raw.decode("ascii"), "%Y/%m/%d%H:%M:%S")
    except ValueError as e:
        raise ValueError("GR7 时间无效") from e
    return value.isoformat()


class Gr7File:
    format = "fpx"
    # Never let an observed header match implicitly select a Pro7 compatibility matrix.
    plc = None

    def __init__(self, data, provider=None):
        self.provider = provider
        check(
            len(data) > HEADER_SIZE and data.startswith(SIGNATURE), "非已识别的 GR7 .fpx 文件或文件截断"
        )
        start = struct.unpack_from(">I", data, 16)[0]
        check(start == HEADER_SIZE, "不支持该 GR7 文件头长度")
        size = struct.unpack_from(">I", data, 422)[0]
        stored = len(data) - start
        check(valid_payload_size(stored, size), "GR7 正文长度与文件头不符")
        times = [_timestamp(data[i : i + 18]) for i in (362, 380, 398)]
        check(any(times), "GR7 文件头缺少有效时间")
        self.binary = data
        self.decoded = None
        self.sha256 = digest(data)
        self.profile = data[8:12].hex()
        self.header = dict(
            signature=SIGNATURE.hex(),
            profile_code=self.profile,
            timestamps=times,
            header_bytes=start,
            declared_bytes=size,
            stored_bytes=stored,
            header_sha256=digest(data[:start]),
            payload_sha256=digest(memoryview(data)[start:]),
        )

    def native(self):
        if self.decoded is None:
            from .fpx import Native

            self.decoded = Native.open(self.binary, self.provider)
        return self.decoded

    def public(self):
        return dict(
            format=self.format,
            scope="header_and_hashes" if self.decoded is None else "native_fpx",
            plc=None,
            sample_plc_hint=SAMPLES.get(self.profile),
            bytes=len(self.binary),
            sha256=self.sha256,
            **self.header,
            program_decoded=self.decoded is not None,
            editable=self.decoded is not None and self.decoded.editable,
            read_only_reason=self.decoded.read_only_reason if self.decoded is not None else None,
            note=LIMIT
            if self.decoded is None
            else "已读取 FPX 原生程序，请用 get_gr7_network 查询网络。",
        )

    def compare(self, other):
        result = dict(
            scope="header_and_hashes",
            sha256=self.sha256,
            other_sha256=other.sha256,
            same_binary=self.sha256 == other.sha256,
            same_header=self.header["header_sha256"] == other.header["header_sha256"],
            same_payload=self.header["payload_sha256"] == other.header["payload_sha256"],
            different_fields={
                key: {"current": value, "other": other.header[key]}
                for key, value in self.header.items()
                if value != other.header[key] and not key.endswith("_sha256")
            },
            same_program=None,
            note=LIMIT,
        )
        if self.decoded is not None:
            result.update(
                native_comparison(
                    self.native().snapshot(),
                    other.native().snapshot(),
                    self.native().comment_digest(),
                    other.native().comment_digest(),
                )
            )
        return result


def native_comparison(before, after, before_comments=None, after_comments=None):
    changed = sorted(int(k) for k in before.keys() | after.keys() if before.get(k) != after.get(k))
    return dict(
        scope="native_fpx",
        same_program=not {2, 3, 40}.intersection(changed),
        same_network_comment_section=62 not in changed,
        same_address_comments=(
            before_comments == after_comments
            if before_comments is not None and after_comments is not None
            else 61 not in changed
        ),
        changed_sections=changed,
        note="程序比较覆盖 PB 记录、程序步及网格。I/O 注释按地址比较三套文本。分区摘要保留记录顺序，忽略重定位及文件头时间。",
    )
