"""Optional offline FPX providers. No DLL paths or provider selection are exposed to MCP tools.

Create a private dictionary from regular, authorized project copies and prospective
edits on a reference workstation. A second workstation can combine known records
without the vendor library. Profiles contain project data and must stay private.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import struct
from pathlib import Path

from .gr7 import HEADER_SIZE, Gr7File
from .project import check

MAGIC = b"FPXMCP01"
LIMIT = 128 * 1024 * 1024
MAX_PROFILE = 32 * 1024 * 1024
ENTRY = struct.Struct("16s16s")


def _pairs(plain, stored):
    check(len(plain) == len(stored) and len(plain) % 16 == 0, "FPX 记录长度不一致")
    for pos in range(0, len(stored), 16):
        yield plain[pos : pos + 16], stored[pos : pos + 16]


class Records:
    """Local data, never a plugin. One profile belongs to one unprotected project lineage."""

    def __init__(self, path, data):
        self.path = path
        check(
            len(data) >= 32 + len(MAGIC) + 22 + 32 and data.startswith(MAGIC), "无效的 FPX 离线记录文件"
        )
        body = data[:-32]
        check(hashlib.sha256(body).digest() == data[-32:], "FPX 离线记录文件校验失败")
        self.scope = body[len(MAGIC) : len(MAGIC) + 22]
        entries = body[len(MAGIC) + 22 :]
        check(len(entries) % 32 == 0, "FPX 离线记录被截断")
        self.lookup = dict(ENTRY.iter_unpack(entries))
        self.inverse = {b: a for a, b in self.lookup.items()}
        check(len(self.lookup) == len(self.inverse) == len(entries) // 32, "FPX 离线记录冲突")

    def status(self):
        return dict(
            available=True,
            backend="records",
            vendor_dll=False,
            ide_required=False,
            profile_code=self.scope[:4].hex(),
            records=len(self.lookup),
            note="仅支持本档案已收录的工程及记录组合。缺少记录会停止，不回退到松下组件。",
        )

    def check_header(self, header):
        check(header[8:12] + header[362:380] == self.scope, "FPX 机型或创建标识不匹配离线记录文件")

    def transform(self, data, *, encode=False):
        check(0 < len(data) <= LIMIT and not len(data) % 16, "FPX 正文长度异常")
        table = self.lookup if encode else self.inverse
        result = bytearray()
        for pos in range(0, len(data), 16):
            block = table.get(data[pos : pos + 16])
            check(
                block is not None,
                "离线档案缺少所需记录，请用原始副本和相应编辑方案重新准备。未调用松下 DLL",
            )
            result.extend(block)
        return bytes(result)


class OwnerCodec:
    """Optional standard AES-ECB adapter for owner-provisioned format parameters only.

    No vendor key, key recovery, password support, or automatic discovery.
    """

    def __init__(self, path, data):
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

        self.path = path
        check(len(data) in (16, 24, 32), "自备文件编解码参数长度无效")
        self.cipher = Cipher(algorithms.AES(data), modes.ECB())

    def check_header(self, header):
        pass  # Native.open independently enforces the supported header profiles.

    def status(self):
        return dict(
            available=True,
            backend="owner_aes",
            vendor_dll=False,
            ide_required=False,
            note="仅表示本地参数已加载，兼容性需用有权处理的普通工程实测。失败时不切换后端。",
        )

    def transform(self, data, *, encode=False):
        check(0 < len(data) <= LIMIT and not len(data) % 16, "FPX 正文长度异常")
        context = self.cipher.encryptor() if encode else self.cipher.decryptor()
        return context.update(data) + context.finalize()


def load_profile(path):
    path = Path(path).expanduser().resolve(strict=True)
    check(path.is_file() and path.stat().st_size <= MAX_PROFILE, "离线档案不是普通文件或文件过大")
    data = path.read_bytes()
    if path.suffix.lower() == ".fpxparam":
        return OwnerCodec(path, data)
    return Records(path, data)


def _edits(plan):
    check(isinstance(plan, list), "编辑方案为数组，每项是一组从源文件开始的操作")
    for sequence in plan:
        check(isinstance(sequence, list) and sequence, "每个备选方案至少包含一个操作")
        yield sequence


def prepare(source, output, plan, provider=None):
    """Record only byte pairs observed in verified documents produced by normal edits."""
    source = Path(source)
    output = Path(output)
    check(
        source.suffix.lower() == ".fpx" and source.is_file() and source.stat().st_size <= LIMIT,
        "请选择普通 .fpx 文件",
    )
    check(output.suffix.lower() == ".fpxprofile", "离线记录文件需使用 .fpxprofile 后缀")
    doc = Gr7File(source.read_bytes(), provider)
    original = doc.native()
    entries = {}
    inverse = {}

    def add(binary, native):
        stored = binary[HEADER_SIZE:]
        plain = native.data[HEADER_SIZE:]
        for a, b in _pairs(plain + bytes(len(stored) - len(plain)), stored):
            check(
                entries.setdefault(a, b) == b and inverse.setdefault(b, a) == a,
                "文件组件未按独立记录编码，无法导出",
            )
        check(len(entries) * 32 + 62 <= MAX_PROFILE, "记录数过多，请减少备选方案")

    add(doc.binary, original)
    changes = 0
    for sequence in _edits(plan):
        current = original
        for item in sequence:
            check(
                isinstance(item, dict)
                and set(item) == {"operation", "args"}
                and isinstance(item["args"], dict)
                and isinstance(item["operation"], str),
                "未知编辑方案",
            )
            binary, expected, _ = current.edit(item["operation"], **item["args"])
            current = Gr7File(binary, provider).native()
            check(current.data == expected.data, "备选方案回读不符")
            add(binary, current)
            changes += 1
    scope = doc.binary[8:12] + doc.binary[362:380]
    data = MAGIC + scope + b"".join(ENTRY.pack(k, v) for k, v in sorted(entries.items()))
    data += hashlib.sha256(data).digest()
    local = Records(output, data)
    check(Gr7File(doc.binary, local).native().data == original.data, "离线档案复核失败")
    # This file contains source data. Do not overwrite any existing path.
    with os.fdopen(
        os.open(output, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600), "wb"
    ) as f:
        f.write(data)
    return dict(
        records=len(entries),
        changes=changes,
        source_sha256=doc.sha256,
        profile_sha256=hashlib.sha256(data).hexdigest(),
        note="含工程明文，仅供已获授权的人员保管。",
    )


def main():
    cli = argparse.ArgumentParser(description="在参考电脑上为已授权的普通 GR7 副本准备私有离线记录。")
    cli.add_argument("source", type=Path)
    cli.add_argument("--output", type=Path, required=True)
    cli.add_argument("--plan", type=Path, help="可选，UTF-8 JSON 备选编辑方案")
    cli.add_argument("--fpx-profile", type=Path, help="可选，已授权的本机编解码参数或已有档案")
    args = cli.parse_args()
    try:
        plan = json.loads(args.plan.read_text(encoding="utf-8-sig")) if args.plan else []
        provider = load_profile(args.fpx_profile) if args.fpx_profile else None
        print(
            json.dumps(prepare(args.source, args.output, plan, provider), ensure_ascii=False, indent=2)
        )
    except (OSError, ValueError, TypeError) as exc:
        cli.error(str(exc))


if __name__ == "__main__":
    main()
