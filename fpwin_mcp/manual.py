"""Read-only manual search and model-specific interpretation of Pro7 availability tables."""

from __future__ import annotations

import json
import re
import sqlite3
from collections import defaultdict
from contextlib import closing, contextmanager
from pathlib import Path

from .manual_index import LANGUAGES, MATRICES, document_version, metadata, norm, open_index
from .project import VERSION, VERSIONS, check


def index_status(path):
    path = Path(path)
    base = dict(path=str(path), ready=False, expected_version=VERSION, supported_versions=list(VERSIONS))
    if not path.is_file():
        return base | dict(message="未建立本机索引。请运行 fpwin-mcp --build-index")
    try:
        with closing(open_index(path)) as db:
            info = metadata(db)
            for meta in info["languages"].values():
                root = Path(meta["directory"])
                meta["source_present"] = root.is_dir()
                meta["installed_version"] = document_version(root)
                meta["rebuild_recommended"] = (
                    not root.is_dir() or meta["version"] != meta["installed_version"]
                )
                meta["matches_project_reader"] = meta["version"] in VERSIONS
            for meta in info.get("gr7", {}).values():
                file = Path(meta["path"])
                meta["source_present"] = file.is_file()
                meta["rebuild_recommended"] = (
                    not file.is_file() or file.stat().st_mtime_ns != meta["mtime_ns"]
                )
            return base | info | dict(ready=True)
    except (sqlite3.Error, ValueError, KeyError, TypeError, OSError) as exc:
        return base | dict(message=f"本地索引不可用 {exc}")


@contextmanager
def manual(path, language="auto"):
    try:
        with closing(open_index(path)) as db:
            yield Manual(db, language)
    except sqlite3.Error as exc:
        raise ValueError(f"无法查询本机离线帮助索引 {exc}") from exc


def page(items, offset, limit):
    check(offset >= 0 and 1 <= limit <= 500, "offset 从 0 开始，limit 为 1..500")
    return dict(
        total=len(items),
        items=items[offset : offset + limit],
        next_offset=offset + limit if offset + limit < len(items) else None,
    )


def normalize_model(name):
    text = norm(name).replace("模式", " mode").replace("fpσ", "fp-sigma")
    return re.sub(r"\s*([,/(])\s*", r"\1", text).replace(" )", ")").strip()


def model_aliases(name):
    full = normalize_model(name)
    family = full.split()[0]
    short = re.sub(r"\s+\d+(?:,\d+)?k\b", "", full)
    aliases = {full, short}
    if " " not in short:
        return aliases
    for member in short.split(" ", 1)[1].split(","):
        variants = {member}
        if "/" in member:
            first, *rest = member.split("/")
            prefix = re.match(r"[a-z]+\d+", first)
            variants.add(first)
            for label in rest:
                variants.add(prefix[0] + label if prefix and label.isalpha() else label)
        for item in variants:
            aliases.update([item, f"{family} {item}"])
    return aliases


def parse_exceptions(notes, models):
    """Prefer the longest complete model. C38AT and C38AT (FP-X mode) are distinct."""
    excluded = set()
    uncertain = False
    ordered = sorted(((normalize_model(m), m) for m in models), key=lambda v: -len(v[0]))
    for note in notes:
        s = normalize_model(note)
        if not re.match(r"^\(?\s*(?:except\b|not\b|非)", s):
            uncertain = True
            continue
        s = re.sub(r"^\(?\s*(?:except\b|not\b|非)\s*", "", s)
        while s.strip(" ,;)"):
            s = s.lstrip(" ,;")
            match = next(
                (
                    (key, m)
                    for key, m in ordered
                    if s.startswith(key) and (len(s) == len(key) or s[len(key)] in " ,;)")
                ),
                None,
            )
            if not match:
                uncertain = True
                break
            excluded.add(match[1])
            s = s[len(match[0]) :]
    return excluded, uncertain


class Catalog:
    def __init__(self, db, lang, kind):
        self.kind = kind
        self.lang = lang
        self.models = {
            row["model"]: row["slot"]
            for row in db.execute(
                "SELECT model,slot FROM models WHERE lang=? AND kind=? ORDER BY slot,model", (lang, kind)
            )
        }
        self.groups = defaultdict(list)
        for label, slot in self.models.items():
            self.groups[slot].append(label)
        self.entries = defaultdict(list)
        self.reverse = defaultdict(set)
        cached = {}
        for row in db.execute("SELECT * FROM matrix WHERE lang=? AND kind=? ORDER BY seq", (lang, kind)):
            item = dict(row)
            item["notes"] = json.loads(row["notes"])
            key = row["symbol"].casefold()
            if row["notes"] not in cached:
                cached[row["notes"]] = parse_exceptions(item["notes"], self.models)
            item["excluded"], item["uncertain"] = cached[row["notes"]]
            self.entries[key].append(item)
            if row["address"] and row["address"][0].isalpha():
                self.reverse[row["address"].casefold()].add(key)

    def resolve(self, plc):
        check(isinstance(plc, str) and plc.strip(), "请指定完整的 PLC 机型，或先打开原生 .pro")
        token = normalize_model(plc)
        for model in self.models:
            if token == normalize_model(model):
                return model
        found = [model for model in self.models if token in model_aliases(model)]
        if len(found) == 1:
            return found[0]
        candidates = found or [model for model in self.models if token in normalize_model(model)]
        check(
            False, "未找到唯一的机型，请使用 list_plc_types 返回的完整名称 " + " | ".join(candidates[:8])
        )

    def candidates(self, name):
        key = name.strip().casefold()
        check(key and len(key) <= 160, "请输入有效的名称或地址")
        if key in self.entries:
            return [key]
        if key in self.reverse:
            return sorted(self.reverse[key])
        if re.fullmatch(r"f\d+", key):
            return [k for k in self.entries if k.startswith(key + "_")]
        return [k for k in self.entries if key in k]

    def evaluate(self, key, plc):
        if key not in self.entries:
            return dict(status="unknown", name=key, kind=self.kind, plc=plc)
        items = self.entries[key]
        model = self.models[plc]
        results = []
        for item in items:
            mark = item["marks"][model]
            if mark == "-":
                continue
            if plc in item["excluded"]:
                state = "excluded"
            elif item["uncertain"]:
                state = "review"
            elif mark == "●":
                state = "available"
            elif mark == "Δ":
                state = "compile_only"
            elif self.kind == "variable":
                state = "conditional_address"
            elif any(m in item["excluded"] for m in self.groups[model]):
                state = "available"
            else:
                state = "review"
            results.append(
                dict(status=state, mark=mark, address=item["address"] or None, notes=item["notes"])
            )
        states = {r["status"] for r in results}
        state = next(
            (
                s
                for s in ("available", "compile_only", "review", "conditional_address", "excluded")
                if s in states
            ),
            "not_listed",
        )
        valid = sorted(
            {
                r["address"]
                for r in results
                if r["address"] not in (None, "-") and r["status"] == "available"
            }
        )
        if len(valid) > 1:
            state = "review"
        return dict(
            status=state,
            kind=self.kind,
            name=items[0]["symbol"],
            plc=plc,
            addresses=[v for v in valid if v[0].isalpha()],
            values=[v for v in valid if not v[0].isalpha()],
            matches=results,
            topic_id=items[0]["topic"],
        )


class Manual:
    def __init__(self, db, language):
        self.db = db
        self.info = metadata(db)
        check(language in ("auto", *LANGUAGES), "language 应为 auto、zh 或 en")
        present = set(self.info["languages"]) | set(self.info.get("gr7", {}))
        self.langs = [lang for lang in LANGUAGES if lang in present and language in ("auto", lang)]
        check(self.langs, "索引未包含指定语言")
        self.catalogs = {}

    def catalog(self, kind):
        if kind not in self.catalogs:
            lang = next(
                (
                    lang
                    for lang in self.langs
                    if kind in self.info["languages"].get(lang, {}).get("tables", {})
                ),
                None,
            )
            check(lang, f"需要 Pro7 帮助中的 {kind} 机型表，当前索引或语言未收录")
            self.catalogs[kind] = Catalog(self.db, lang, kind)
        return self.catalogs[kind]

    def source(self, lang, topic):
        if topic.startswith("gr7-"):
            meta = self.info["gr7"][lang]
            number = int(topic.rsplit("p", 1)[1])
            path = Path(meta["path"])
            return dict(
                product="gr7",
                language=lang,
                topic_id=topic,
                version=meta["version"],
                pdf_page=number,
                path=str(path),
                uri=f"{path.as_uri()}#page={number}",
            )
        meta = self.info["languages"][lang]
        path = Path(meta["directory"]) / (topic + ".html")
        return dict(
            language=lang,
            product="pro7",
            topic_id=topic,
            version=meta["version"],
            path=str(path),
            uri=path.as_uri() if path.is_absolute() else None,
        )

    def search(self, query, offset=0, limit=10, product="all"):
        check(product in ("all", "pro7", "gr7"), "product 应为 all、pro7 或 gr7")
        original = query.strip()
        query = norm(query).replace("串口", "串行端口")
        tokens = list(dict.fromkeys(query.split()))
        check(
            tokens and len(tokens) <= 12 and len(query) <= 200 and "\0" not in query,
            "查询为 1..200 字符，最多 12 个关键词",
        )
        check(0 <= offset and 1 <= limit <= 50, "offset 从 0 开始，limit 为 1..50")
        args = list(self.langs)
        where = ["t.lang IN (" + ",".join("?" for _ in self.langs) + ")"]
        if product != "all":
            where.append("t.topic LIKE ?")
            args.append("gr7-%" if product == "gr7" else "t-%")
        long_words = [t for t in tokens if len(t) >= 3]
        use_fts = long_words and self.info["search"] == "fts5-trigram"
        table = "topics t"
        if use_fts:
            table += " JOIN fulltext ON fulltext.rowid=t.rowid"
            where.append("fulltext MATCH ?")
            args.append(" AND ".join('"' + w.replace('"', '""') + '"' for w in long_words))
        for word in tokens:
            if not use_fts or len(word) < 3:
                where.append("(instr(t.ntitle,?) OR instr(t.nbody,?))")
                args.extend([word, word])
        rank = "rank" if use_fts else "0"
        rows = self.db.execute(
            f"SELECT t.lang,t.topic,t.title,t.ntitle,{rank} AS score FROM {table} WHERE "
            + " AND ".join(where),
            args,
        )
        matches = sorted(
            rows,
            key=lambda r: (
                r["ntitle"] != query,
                not r["ntitle"].startswith(query),
                -sum(w in r["ntitle"] for w in tokens),
                self.langs.index(r["lang"]),
                r["score"],
                r["topic"],
            ),
        )
        unique = {}
        for row in matches:
            unique.setdefault(row["topic"], row)
        if not unique and "站号" in query:
            alt = self.search(query.replace("站号", "单元编号"), offset, limit, product)
            if alt["total"]:
                return alt | dict(original_query=original)
        if (
            not unique
            and re.fullmatch(r"(?:sr|r|dt|sd|wr|ld|sv|ev)[0-9a-f]+", query)
            and product != "gr7"
            and any(
                "variable" in self.info["languages"].get(lang, {}).get("tables", {})
                for lang in self.langs
            )
        ):
            cat = self.catalog("variable")
            for key in sorted(cat.reverse.get(query, ())):
                tid = cat.entries[key][0]["topic"]
                row = self._topic(tid, cat.lang)
                if row:
                    unique.setdefault(tid, row)
        data = page(list(unique.values()), offset, limit)
        items = []
        for row in data["items"]:
            detail = self.db.execute(
                "SELECT body FROM topics WHERE lang=? AND topic=?", (row["lang"], row["topic"])
            ).fetchone()[0]
            start = max(0, norm(detail).find(tokens[0]) - 50)
            items.append(
                dict(
                    title=row["title"],
                    snippet=detail[start : start + 300],
                    **self.source(row["lang"], row["topic"]),
                )
            )
        return data | dict(items=items, query=query, original_query=original, product=product)

    def _topic(self, topic, preferred=None):
        check(re.fullmatch(r"t-\d{6,12}|gr7-(?:zh|en)-p\d{4}", topic), "请使用检索结果中的 topic_id")
        for lang in dict.fromkeys([preferred, *self.langs]):
            if lang:
                row = self.db.execute(
                    "SELECT * FROM topics WHERE lang=? AND topic=?", (lang, topic)
                ).fetchone()
                if row:
                    return row
        return None

    def topic(self, topic, section="text", offset=0, limit=5000, preferred=None):
        row = self._topic(topic, preferred)
        check(row, "索引中未收录该详情页")
        codes = json.loads(row["examples"])
        check(
            section == "text" or section in codes,
            "该页没有指定的示例，可用 " + ", ".join(["text", *codes]),
        )
        content = row["body"] if section == "text" else codes[section]
        check(0 <= offset <= len(content) and 1 <= limit <= 30000, "offset 不得越界，limit 为 1..30000")
        return dict(
            **self.source(row["lang"], topic),
            title=row["title"],
            section=section,
            text=content[offset : offset + limit],
            total_chars=len(content),
            offset=offset,
            next_offset=offset + limit if offset + limit < len(content) else None,
            examples={k: len(v) for k, v in codes.items()},
        )

    def lookup(self, kind, name, plc="", offset=0, limit=10):
        cat = self.catalog(kind)
        model = cat.resolve(plc) if plc else None
        keys = cat.candidates(name)
        check(1 <= limit <= 30, "limit 为 1..30")
        result = page(keys, offset, limit)
        records = []
        for key in result["items"]:
            variants = cat.entries[key]
            primary = variants[0]
            topic = primary["topic"]
            data = dict(
                name=primary["symbol"],
                topic_id=topic,
                support=cat.evaluate(key, model) if model else None,
            )
            row = self._topic(topic, cat.lang)
            data["detail_available"] = row is not None
            if row:
                data.update(
                    title=row["title"],
                    summary=row["body"][:420],
                    source=self.source(row["lang"], topic),
                    examples=list(json.loads(row["examples"])),
                )
                if len(keys) == 1:
                    data["parameters"] = json.loads(row["params"])
            if kind == "variable":
                data["address_variants"] = [
                    dict(address=v["address"], notes=v["notes"]) for v in variants
                ]
                if model and name.strip().casefold() in cat.reverse:
                    data["address_matches_target"] = name.strip().casefold() in {
                        x.casefold() for x in data["support"]["addresses"]
                    }
            if not model and len(keys) == 1:
                data["by_plc"] = {m: cat.evaluate(key, m)["status"] for m in cat.models}
            records.append(data)
        return result | dict(items=records, plc=model, matrix=self.source(cat.lang, MATRICES[kind]))

    def support(self, name, plc):
        cat = self.catalog("instruction")
        target = cat.resolve(plc)
        keys = cat.candidates(name)
        exact = name.strip().casefold()
        if exact not in cat.entries and (not re.fullmatch(r"f\d+", exact) or len(keys) != 1):
            answer = dict(
                status="ambiguous" if len(keys) > 1 else "unknown",
                name=name,
                plc=target,
                suggestions=[cat.entries[k][0]["symbol"] for k in keys[:20]],
            )
        else:
            answer = cat.evaluate(keys[0], target)
            if self._topic(answer["topic_id"], cat.lang):
                answer["source"] = self.source(cat.lang, answer["topic_id"])
        return answer | dict(matrix=self.source(cat.lang, MATRICES["instruction"]))

    def system_register(self, query="", field=None, offset=0, limit=10):
        """Use explicit labels for hardware register numbers. File field IDs are a separate namespace."""
        query = query.strip() or (
            field["name"] if field else "系统寄存器" if self.langs[0] == "zh" else "system registers"
        )
        check(0 < len(query) <= 120 and 1 <= limit <= 30, "搜索词最多 120 个字符，limit 为 1..30")
        match = re.fullmatch(
            r"(?:(?:系统寄存器|system\s+registers?)\s*)?(?:(?:no\.?|#)\s*)?(\d{1,5})", norm(query)
        )
        topics = ["t-0000014573", "t-0000014574"]
        if (
            field
            and field["group"].startswith("COM")
            or re.search("端口|串口|通信|站号|接收|波特率|serial|baud|com[0-9]", norm(query))
        ):
            topics[:0] = ["t-0000017925", "t-0000017945"]
        references = []
        for topic in topics:
            row = self._topic(topic)
            if row:
                references.append(dict(title=row["title"], **self.source(row["lang"], topic)))
        if match:
            number = match[1]
            pattern = re.compile(
                r"(?:系统寄存器|system\s+registers?)\s*(?:编号|号|number)?\s*[:：]?\s*(?:no\.?|#)?\s*"
                + number
                + r"(?!\d)",
                re.I,
            )
            found = {}
            for lang in self.langs:
                for row in self.db.execute(
                    "SELECT topic,title,body FROM topics WHERE lang=? AND topic LIKE 't-%' AND instr(nbody,?) ORDER BY topic",
                    (lang, number),
                ):
                    m = pattern.search(row["body"])
                    if m and row["topic"] not in found:
                        found[row["topic"]] = dict(
                            **self.source(lang, row["topic"]),
                            title=row["title"],
                            snippet=row["body"][max(0, m.start() - 60) : m.end() + 110],
                        )
            result = page(list(found.values()), offset, limit)
        else:
            result = self.search(query, offset, limit, "pro7")
        return result | dict(
            query=query,
            field=field,
            related_topics=references,
            evidence="explicit_register_reference" if match else "manual_search",
            note="硬件寄存器编号与工程字段 ID 分开。数字只返回帮助中明确标注的寄存器引用，缺失时请查对应机型手册。",
        )
