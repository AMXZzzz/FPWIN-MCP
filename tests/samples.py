"""Small artificial fixtures. Never bundle customer logic, paths or libraries."""

import codecs
import io
import zlib
from struct import pack
from zipfile import ZIP_DEFLATED, ZipFile

HEADER = "(*FPWIN Pro:5033386F8EB641EA\n  VERSION:7.7.4.0*)\n"
GLOBALS = """GLOBAL_VARIABLE_LIST Globals
VAR_GLOBAL RETAIN
    flag AT %MX0.2.1 : BOOL;
    sensor AT %IX0.12 : BOOL;
    count AT %MW5.10 : INT;
    total AT %MD5.12 : DINT;
    bad AT NaN.0 : INT; (* 计数 *)
END_VAR
END_GLOBAL_VARIABLE_LIST
"""
ST = """FUNCTION_BLOCK FB_Count
VAR_INPUT
    bRun : BOOL;
END_VAR
VAR_OUTPUT
    value : INT;
END_VAR
'ST'
BODY
(* nested (* comment *) *)
IF bRun THEN value := value + 1; END_IF;
END_BODY
END_FUNCTION_BLOCK
PROGRAM Main
VAR
    instance : FB_Count;
END_VAR
'ST'
BODY
(* FB_Dummy() *)
instance(bRun := TRUE);
END_BODY
END_PROGRAM
"""
LD = """PROGRAM Ladder
VAR
    fb : FB_Count;
END_VAR
'LD'
BODY
    WORKSPACE
        NETWORK_LIST_TYPE := NWTYPELD ;
    END_WORKSPACE
    NET_WORK
        NETWORK_TYPE := NWTYPELD ;
        NETWORK_TITLE := 计数测试 ;
        NETWORK_BODY
            B(B_FB,FB_Count!,fb,10,2,20,8,,?BEN?BbRun?AENO?Avalue);
        END_NETWORK_BODY
    END_NET_WORK
END_BODY
END_PROGRAM
"""


def asc(source=GLOBALS + ST + LD):
    return codecs.BOM_UTF16_LE + (HEADER + source).replace("\n", "\r\n").encode("utf-16le")


def archive(parts=None):
    output = io.BytesIO()
    with ZipFile(output, "w", compression=ZIP_DEFLATED) as z:
        z.comment = b"fixture"
        for name, data in (
            parts
            if parts is not None
            else [
                ("xml/声明.asc", asc(GLOBALS)),
                ("program.asc", (HEADER + ST + LD).encode("utf-8-sig")),
                ("readme.txt", b"preserve me"),
            ]
        ):
            z.writestr(name, data)
    return output.getvalue()


def native(lib=None, room=200):
    def string(s):
        raw = s.encode("utf-16le")
        return pack("<I", len(raw) // 2) + raw

    def record(table, data, extra=0):
        return pack("<HIIII", 0xFAFA, 18 + len(data) + extra, len(data), table, 0) + data + bytes(extra)

    def obj(key, owner, kind, name):
        return record(2, pack("<III", key, owner, kind) + bytes(11) + string(name))

    def content(key, raw, extra=0):
        blob = zlib.compress(raw)
        return record(6, pack("<IIiI", key, 0, -4 - len(blob), len(raw)) + blob, extra)

    out = [
        b"Pro!Vers:\x007.7.4.0\x00PLC!Type:\x00Mock\x00",
        obj(1, 0, 0, "root"),
        obj(2, 1, 4, "programs"),
        obj(3, 2, 15, "Main"),
        obj(4, 3, 11, "header"),
        obj(5, 3, 26, "body"),
        content(2, pack("<II", 1, 3)),
        content(3, bytes(84) + pack("<II", 4, 5)),
        content(4, bytes(8)),
        content(5, string("a := 1;\r\n") + b"\x01", room),
    ]
    if lib:
        out += [obj(6, 1, 24, "external"), content(6, bytes(32) + string(lib))]
    return b"".join(out)
