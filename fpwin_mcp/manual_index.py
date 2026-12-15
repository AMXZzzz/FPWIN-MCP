"""Build a local, versioned SQLite index from an installed FPWIN Pro7 offline help tree."""

from __future__ import annotations

import html
import json
import os
import re
import sqlite3
import sys
import tempfile
import unicodedata
from collections import Counter
from contextlib import closing
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path

from .project import check

APP_ID = 0x4650574D
SCHEMA = 1
LANGUAGES = ("zh", "en")
TOPIC = re.compile(r"t-\d{6,12}\.html", re.I)
MATRICES = {"instruction": "t-0000023258", "variable": "t-0000026416"}
TITLE = re.compile(r"<title\b[^>]*>(.*?)</title>", re.I | re.S)
TAGS = re.compile(r"<[^>]+>")
JUNK = re.compile(r"<!--.*?-->|<(script|style|noscript)\b[^>]*>.*?</\1\s*>", re.I | re.S)
BLOCKS = re.compile(r"</?(?:p|div|h[1-6]|li|ul|dt|dd|tr|pre|br|hr|ol|table)\b[^>]*>", re.I)
CELL = re.compile(r"<t[dh]\b[^>]*?/\s*>|<t[dh]\b[^>]*>.*?</t[dh]>", re.I | re.S)
ROWS = re.compile(r"<tr\b[^>]*>.*?</tr>", re.I | re.S)
MODELS = re.compile(r'<span\b[^>]*\bid=["\x27]dPLC(\d+)["\x27][^>]*>(.*?)</span>', re.I | re.S)
LINK = re.compile(
    r'<a\b[^>]*href=["\x27][^"\x27]*?(t-\d+)\.html[^"\x27]*["\x27][^>]*>(.*?)</a>', re.I | re.S
)
PARA = re.compile(r"<p\b[^>]*>(.*?)</p>", re.I | re.S)
PRE = re.compile(r"<pre\b([^>]*)>(.*?)</pre>", re.I | re.S)
PARAM = re.compile(
    r"<p\b[^>]*\binoutput\b[^>]*>(.*?)</p>|<dt\b[^>]*>(.*?)</dt>\s*<dd\b[^>]*>(.*?)</dd>", re.I | re.S
)
CLEANUP = str.maketrans({"\u200b": None, "\ufeff": None, "\xa0": " ", "\u00ad": None})
DB_SCHEMA = """
CREATE TABLE info(meta TEXT NOT NULL);
CREATE TABLE topics(lang TEXT,topic TEXT,title TEXT,body TEXT,params TEXT,examples TEXT,
  ntitle TEXT,nbody TEXT,PRIMARY KEY(lang,topic));
CREATE TABLE models(lang TEXT,kind TEXT,slot INTEGER,model TEXT,
  PRIMARY KEY(lang,kind,model));
CREATE TABLE matrix(lang TEXT,kind TEXT,seq INTEGER,symbol TEXT COLLATE NOCASE,topic TEXT,
  address TEXT,marks TEXT,notes TEXT,PRIMARY KEY(lang,kind,seq));
CREATE INDEX by_symbol ON matrix(lang,kind,symbol);
CREATE INDEX by_address ON matrix(lang,kind,address COLLATE NOCASE);
"""


def default_index():
    if sys.prefix != sys.base_prefix:
        return Path(sys.prefix) / "share" / "fpwin-mcp" / "manual.sqlite3"
    return (
        Path(os.getenv("LOCALAPPDATA") or Path.home() / ".local" / "share")
        / "FPWIN-MCP"
        / "manual.sqlite3"
    )


def installations(directory, product, *, roots=None):
    if directory:
        yield Path(directory).expanduser()
        return
    if roots is None:
        roots = (os.getenv(name) for name in ("ProgramFiles(x86)", "ProgramW6432", "ProgramFiles"))
    for root in roots:
        if root:
            for vendor in (
                "Panasonic-ID SUNX Control",
                "Panasonic Industry Control",
                "Panasonic-EW Control",
            ):
                yield Path(root) / vendor / product


def discover_gr7(directory=None):
    for root in installations(directory, "FPWIN GR7"):
        files = {"zh": root / "GR7CHS.pdf", "en": root / "GR7ENU.pdf"}
        found = {lang: f.resolve() for lang, f in files.items() if f.is_file() and not f.is_symlink()}
        if found:
            return found
    if directory:
        raise ValueError("请用 --gr7-dir 指定包含 GR7CHS.pdf 或 GR7ENU.pdf 的 FPWIN GR7 安装目录")
    return {}


def discover(directory=None):
    """Allow an installation, OfflineHelp, fpwin, language or topics directory. No downloads."""
    for path in installations(directory, "Control FPWIN Pro 7"):
        for suffix in ("OfflineHelp/src/data/fpwin", "src/data/fpwin", "data/fpwin", "fpwin", ""):
            base = path / suffix
            options = {lang: base / lang / "topics" for lang in LANGUAGES}
            if base.name in LANGUAGES:
                options = {base.name: base / "topics"}
            elif base.name.lower() == "topics" and base.parent.name in LANGUAGES:
                options = {base.parent.name: base}
            found = {
                lang: p.resolve()
                for lang, p in options.items()
                if p.is_dir() and any(p.glob("t-*.html"))
            }
            if found:
                return found
    if directory:
        raise ValueError("没有找到 Pro7 中英文离线帮助，请用 --help-dir 指定 OfflineHelp 或 fpwin 目录")
    return {}


def norm(txt):
    txt = unicodedata.normalize("NFKC", txt).translate(CLEANUP).casefold()
    return " ".join(txt.replace("通讯", "通信").replace("波特率", "通信速度").split())


def plain(txt):
    return " ".join(html.unescape(TAGS.sub(" ", txt)).translate(CLEANUP).split())


def title_of(raw):
    m = TITLE.search(raw)
    return plain(m[1]) if m else ""


def page_data(raw):
    start = re.search(r"<body\b[^>]*>", raw, re.I)
    body = raw[start.end() :] if start else raw
    body = JUNK.sub(" ", body)
    body = re.split(r'<div\b[^>]*class="htmlfooter"', body, maxsplit=1, flags=re.I)[0]
    samples = {}

    def code(m):
        kind = re.search(r"\b(pou|ld|st|il|fbd|sfc)(\d*)code\b", m[1], re.I)
        key = (kind[1] + kind[2]).lower() if kind else "code"
        value = html.unescape(TAGS.sub("", re.sub(r"<br\s*/?>", "\n", m[2], flags=re.I))).strip("\r\n")
        if value.strip():
            samples[key] = (samples.get(key, "") + "\n" + value).strip("\r\n")
        return "\n"

    body = PRE.sub(code, body)
    params = []
    direction = ""
    for match in PARAM.finditer(body):
        if match[1] is not None:
            direction = plain(match[1])
        elif "parmname" in match[2] or "dlterm" in match[0]:
            name = re.search(
                r"<(?:span|var)\b[^>]*\bparmname\b[^>]*>(.*?)</(?:span|var)>", match[2], re.S
            )
            decl = plain(match[2])
            if decl:
                params.append(
                    dict(
                        direction=direction,
                        name=plain(name[1]) if name else decl.split()[0],
                        declaration=decl,
                        description=plain(match[3])[:1200],
                    )
                )
    lines = html.unescape(TAGS.sub("", BLOCKS.sub("\n", body))).translate(CLEANUP)
    text = "\n".join(line for s in lines.splitlines() if (line := " ".join(s.split())))
    return text, params, samples


def document_version(folder):
    toc = folder / "toc.html"
    if not toc.is_file() or toc.is_symlink():
        return ""
    label = title_of(toc.read_text("utf-8-sig", errors="replace"))
    m = re.search(r"\d+\.\d+\.\d+(?:\.\d+)?", label)
    return m[0] if m else ""


def availability(raw, kind):
    """Validate the actual header order and keep continuations of multi-address variables."""
    rows = iter(ROWS.findall(raw))
    first = next(rows, "")
    header = CELL.findall(first)
    lead = 1 if kind == "instruction" else 2
    mapping = {
        i: [plain(x) for x in re.split(r"<br\s*/?>", s, flags=re.I) if plain(x)]
        for i, s in MODELS.findall(first)
    }
    groups = []
    for cell in header[lead:]:
        m = re.search(r'\bid=["\x27]hPLC(\d+)["\x27]', cell, re.I)
        check(m and mapping.get(m[1]), "官方机型表缺少子型号或表头标识")
        groups.append(mapping[m[1]])
    check(groups and len(groups) == len(mapping), "机型列数不符")
    flat = [m for group in groups for m in group]
    check(len(set(flat)) == len(flat), "机型表存在重复子型号")
    entries = []
    remaining = 0
    head_notes = []
    for i, line in enumerate(rows, 1):
        cells = CELL.findall(line)
        count = lead + len(groups)
        if remaining:
            check(
                len(cells) == count - 1 and not LINK.search(cells[0]), f"系统变量第 {i} 行合并单元格异常"
            )
            remaining -= 1
        else:
            check(len(cells) == count, f"机型表第 {i} 行列数不符")
            a = LINK.search(cells[0])
            check(a and plain(a[2]), f"机型表第 {i} 行缺少名称或链接")
            symbol, topic = plain(a[2]), a[1]
            head_notes = [plain(p) for p in PARA.findall(cells[0])[1:] if plain(p)]
            span = re.search(r'rowspan\s*=\s*["\x27](\d+)', cells[0], re.I)
            remaining = int(span[1]) - 1 if span else 0
            check(remaining >= 0 and (kind == "variable" or not remaining), "指令行跨行结构异常")
        address = ""
        notes = head_notes.copy()
        if kind == "variable":
            address = plain(cells[-len(groups) - 1])
            where = re.search(r"\s*[（(]\s*(?:not\s+|except\s+|非)", address, re.I)
            if where:
                notes.append(address[where.start() :].strip())
                address = address[: where.start()].strip()
        marks = [plain(c) for c in cells[-len(groups) :]]
        check(all(m in ("", "●", "○", "o", "Δ") for m in marks), f"机型表第 {i} 行有未知标记")
        entries.append(
            (
                i,
                symbol,
                topic,
                address,
                "".join(m or "-" for m in marks),
                json.dumps(notes, ensure_ascii=False),
            )
        )
    check(entries and not remaining, "机型表不完整")
    return groups, entries


def open_index(path):
    path = Path(path)
    check(
        path.is_file(),
        "未建立离线知识库。运行 fpwin-mcp --build-index 或 install.py --help-dir 指定本机帮助目录",
    )
    db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA query_only=ON")
        check(
            db.execute("PRAGMA application_id").fetchone()[0] == APP_ID
            and db.execute("PRAGMA user_version").fetchone()[0] == SCHEMA,
            "文件并非受支持的 FPWIN-MCP 帮助索引",
        )
        return db
    except Exception:
        db.close()
        raise


def metadata(db):
    return json.loads(db.execute("SELECT meta FROM info").fetchone()[0])


def document_files(folder):
    for f in sorted(folder.glob("t-*.html")):
        if (
            TOPIC.fullmatch(f.name)
            and f.is_file()
            and not f.is_symlink()
            and f.resolve().parent == folder
        ):
            yield f


def load_language(db, lang, folder):
    source_hash = sha256()
    total = 0
    tables = {}
    skipped = []
    files = list(document_files(folder))
    check(files, f"{folder} 没有可索引的官方帮助主题")
    matrix_ids = {topic: kind for kind, topic in MATRICES.items()}
    for f in files:
        check(f.stat().st_size <= 16 * 1024 * 1024, f"帮助主题过大 {f.name}")
        data = f.read_bytes()
        source_hash.update(f.name.encode() + sha256(data).digest())
        raw = data.decode("utf-8-sig")
        title = title_of(raw)
        if not title:
            skipped.append(f.name)
            continue
        if f.stem in matrix_ids:
            kind = matrix_ids[f.stem]
            groups, entries = availability(raw, kind)
            db.executemany(
                "INSERT INTO models VALUES(?,?,?,?)",
                ((lang, kind, i, name) for i, group in enumerate(groups) for name in group),
            )
            db.executemany(
                "INSERT INTO matrix VALUES(?,?,?,?,?,?,?,?)", ((lang, kind, *row) for row in entries)
            )
            names = Counter(row[1].casefold() for row in entries)
            tables[kind] = dict(
                rows=len(entries), symbols=len(names), groups=len(groups), models=sum(map(len, groups))
            )
            text = plain(raw.split("<tr", 1)[0])
            params, samples = [], {}
        else:
            text, params, samples = page_data(raw)
        db.execute(
            "INSERT INTO topics VALUES (?,?,?,?,?,?,?,?)",
            (
                lang,
                f.stem,
                title,
                text,
                json.dumps(params, ensure_ascii=False),
                json.dumps(samples, ensure_ascii=False),
                norm(title),
                norm(text),
            ),
        )
        total += 1
    check(total > 0, "没有读到帮助主题标题，请核对帮助版本")
    missing = [
        r[0]
        for r in db.execute(
            "SELECT DISTINCT m.topic FROM matrix m LEFT JOIN topics t ON m.lang=t.lang AND m.topic=t.topic "
            "WHERE t.topic IS NULL AND m.lang=? ORDER BY m.topic",
            (lang,),
        )
    ]
    return dict(
        directory=str(folder),
        version=document_version(folder),
        topics=total,
        tables=tables,
        source_sha256=source_hash.hexdigest(),
        skipped=skipped,
        missing_topics=missing,
    )


def load_gr7(db, lang, file):
    """Extract selectable text from installed GR7 guides, preserving physical page numbers."""
    from io import BytesIO

    from pypdf import PdfReader
    from pypdf.errors import PyPdfError

    check(lang in LANGUAGES and file.stat().st_size <= 64 * 1024 * 1024, "GR7 手册语言或大小异常")
    data = file.read_bytes()
    version = ""
    indexed = 0
    try:
        pdf = PdfReader(BytesIO(data))
        check(not pdf.is_encrypted and 0 < len(pdf.pages) <= 2000, "无法读取 GR7 操作指南")
        for i, p in enumerate(pdf.pages, 1):
            lines = [" ".join(s.split()) for s in p.extract_text().splitlines() if s.strip()]
            text = "\n".join(lines)
            if i == 1:
                check(re.search(r"FPWIN\s*GR7", text, re.I), "请核实 GR7 操作指南封面")
                rev = re.search(r"WUM[A-Z]*-FPWINGR7-\d+", text, re.I)
                version = rev[0] if rev else ""
            if not lines:
                continue
            heading = next((s for s in lines[:6] if re.match(r"^\d+(?:\.\d+)+\s+\S", s)), lines[0])
            title = f"{heading[:110]} · GR7 PDF {i}"
            db.execute(
                "INSERT INTO topics VALUES (?,?,?,?,?,?,?,?)",
                (lang, f"gr7-{lang}-p{i:04d}", title, text, "[]", "{}", norm(heading), norm(text)),
            )
            indexed += 1
    except PyPdfError as exc:
        raise ValueError(f"GR7 手册读取失败 {file.name} {exc}") from exc
    return dict(
        path=str(file),
        version=version,
        pages=len(pdf.pages),
        indexed_pages=indexed,
        source_sha256=sha256(data).hexdigest(),
        mtime_ns=file.stat().st_mtime_ns,
    )


def build_index(path, folders, gr7=None):
    check(folders or gr7, "未检测到帮助，可用 --help-dir 指定 Pro7 或 --gr7-dir 指定 GR7 目录")
    path = Path(path).absolute()
    check(
        path.suffix.lower() in {".sqlite", ".sqlite3", ".db"} and not path.is_symlink(),
        "索引必须是独立的 SQLite 文件",
    )
    if path.exists():
        # Never replace an arbitrary user database, project or document.
        with closing(open_index(path)) as old:
            metadata(old)
    path.parent.mkdir(parents=True, exist_ok=True)
    info = dict(
        schema=SCHEMA,
        built_utc=datetime.now(UTC).isoformat(timespec="seconds"),
        languages={},
        gr7={},
        search="substring",
    )
    with tempfile.TemporaryDirectory(dir=path.parent, prefix=".fpwin-index-") as tmp:
        db_path = Path(tmp) / "manual.sqlite3"
        with closing(sqlite3.connect(db_path)) as db:
            db.execute(f"PRAGMA application_id={APP_ID}")
            db.execute(f"PRAGMA user_version={SCHEMA}")
            db.executescript(DB_SCHEMA)
            for lang, folder in folders.items():
                check(lang in LANGUAGES, "仅支持中英文帮助")
                info["languages"][lang] = load_language(db, lang, Path(folder).resolve())
            for lang, file in (gr7 or {}).items():
                info["gr7"][lang] = load_gr7(db, lang, Path(file).resolve())
            try:
                db.execute(
                    "CREATE VIRTUAL TABLE fulltext USING fts5(ntitle,nbody,content='topics',content_rowid='rowid',tokenize='trigram')"
                )
            except sqlite3.OperationalError as exc:
                if not any(t in str(exc).lower() for t in ("tokenizer", "no such module")):
                    raise
            else:
                db.execute("INSERT INTO fulltext(fulltext) VALUES('rebuild')")
                info["search"] = "fts5-trigram"
            db.execute("INSERT INTO info VALUES (?)", (json.dumps(info, ensure_ascii=False),))
            db.commit()
            check(db.execute("PRAGMA quick_check").fetchone()[0] == "ok", "SQLite 索引校验未通过")
        with closing(open_index(db_path)) as check_db:
            check(metadata(check_db) == info, "索引元数据回读失败")
        os.replace(db_path, path)
    return info | dict(path=str(path), ready=True)
