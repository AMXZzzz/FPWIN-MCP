"""Read the measured GR7 .fpx envelope without interpreting or rewriting its payload."""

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
    "006400a5": "FP-XH C30T, 40T, 60T",
}
LIMIT = "当前 .fpx 快照只读文件头及摘要。用 import_gr7_project 调用本机 Pro7 转换副本，完成后打开返回的 .pro 读取 LD_GR 本体。"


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

    def __init__(self, data):
        check(
            len(data) > HEADER_SIZE and data.startswith(SIGNATURE), "非已识别的 GR7 .fpx 文件或文件截断"
        )
        start = struct.unpack_from(">I", data, 16)[0]
        check(start == HEADER_SIZE, "不支持该 GR7 文件头长度")
        size = struct.unpack_from(">I", data, 422)[0]
        stored = len(data) - start
        check(
            stored % 16 == 0 and 0 < size <= stored and stored - size <= 16, "GR7 正文长度与文件头不符"
        )
        times = [_timestamp(data[i : i + 18]) for i in (362, 380, 398)]
        check(any(times), "GR7 文件头缺少有效时间")
        self.binary = data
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

    def public(self):
        return dict(
            format=self.format,
            scope="header_and_hashes",
            plc=None,
            sample_plc_hint=SAMPLES.get(self.profile),
            bytes=len(self.binary),
            sha256=self.sha256,
            **self.header,
            program_decoded=False,
            editable=False,
            note=LIMIT,
        )

    def compare(self, other):
        return dict(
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
