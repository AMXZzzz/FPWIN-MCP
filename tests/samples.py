"""Small artificial fixtures. Never bundle customer logic, paths or libraries."""

import codecs
import io
import zlib
from struct import pack, pack_into
from zipfile import ZIP_DEFLATED, ZipFile


def gr7(profile="00c8004a", second=b"2026/01/0203:04:05", body=bytes(range(64))):
    """Artificial header and opaque filler. No actual GR7 program is embedded."""
    header = bytearray(448)
    header[:12] = bytes.fromhex("00000000 fffe010a " + profile)
    header[16:20] = pack(">I", 448)
    header[362:416] = b"2026/01/0203:04:05" + second + b"-" * 18
    header[422:426] = pack(">I", len(body) - 4)
    return bytes(header) + body


def plain_fpx():
    """Artificial, unencoded FP0R-shaped records, including an empty PB and three labels."""
    ids = (1, 2, 3, 4, 5, 6, 40, 56, 61, 62, 63, 60, 201, 202, 203, 301, 40960)
    header = bytearray(gr7()[:448])
    pack_into(">H", header, 20, len(ids))
    header[416:422] = bytes.fromhex("000100000000")
    header[426:] = b"\xff\xff" + bytes(4) + b"\xff" * 16

    def text(s):
        raw = s.encode("utf-16le")
        return pack(">H", len(raw) // 2) + raw + bytes(len(raw))

    def ptr(a):
        return pack(">Q", a)

    directory = bytearray()
    data = bytearray()
    for k in ids:
        a = 448 + 11 * len(ids) + len(data)
        directory += pack(">HBQ", k, 16, a)
        if k == 2:
            data += bytes(39) + pack(">H", 1) + ptr(a + 59) + bytes(10)
            data += text("Fixture") + text("PB") + text("Demo") + pack(">2xB H B B 18x", 1, 1, 1, 1)
        elif k == 3:
            data += ptr(a + 8) + pack(">H14x", 2) + bytes(32)
        elif k == 40:
            data += ptr(a + 8) + pack(">B31xH", 10, 2) + ptr(a + 58) + ptr(a + 270)
            grid = (bytes(16) + bytes([255]) * 4) * 10
            data += (pack(">HIIH", 512, 0, 0, 1) + grid) * 2
        elif k == 61:
            info = pack(">I28xHHI", 1, 65535, 2, 1) + text("样本") + text("beta") + text("gamma")
            data += ptr(a + 16) + ptr(a + 16 + len(info)) + info + ptr(a + 24 + len(info)) + bytes(32)
        elif k in (62, 60):
            data += ptr(a + 8) + bytes(32)
        elif k == 63:
            data += ptr(a) + ptr(a + 48) + bytes(32) + ptr(a + 56) + bytes(32)
        elif k not in (4, 6, 56, 301):
            data += b"opaque"
    payload = directory + data
    pack_into(">I", header, 422, len(payload))
    return bytes(header + payload + bytes(16 - len(payload) % 16))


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


LD_GR = (
    LD.replace("'LD'", "'LD_GR'")
    .replace("NWTYPELD", "NWTYPELDGR")
    .replace(
        "B(B_FB,FB_Count!,fb,10,2,20,8,,?BEN?BbRun?AENO?Avalue);",
        """B(B_COMMENT,,合成,文本ø^第二行,1,0,12,1,);
B(B_CONTACT,,XC,3,1,5,3,N);
B(B_F,F385_POS_WRITE_DATA!,,13,0,25,7,,?DEN?Ds1_ChannelAndArea?Ds2_Start?Dn_Number?Dd_Offset?AENO);
B(B_VARIN,,DT1,11,3,13,5,);
B(B_VAROUT,,Y1,25,3,27,5,);
B(B_COIL,,R12,30,1,32,3,S);
L(5,2,13,2);""",
    )
)
GR_BODY = LD_GR[LD_GR.index("BODY\n") : LD_GR.index("END_PROGRAM")].replace("\n", "\r\n")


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


def positioning(mask=0x3F):
    """Artificial FP-XH block with nonzero sentinels in every reserved range."""
    data = bytearray(b"\xa5" * 3486)
    pack_into("<IHHHI7H", data, 0, 0xFFFFFFFF, 16, 3, 1, 30, mask, 1, 2, 3, 4, 5, 6)
    pack_into("<HI", data, 74, 2, 200)
    pack_into("<HI", data, 480, 3, 1500)
    for ch in range(6):
        pack_into(
            "<HIHHHHIIHiHHIIHH",
            data,
            80 + 60 * ch,
            ch,
            100,
            1,
            0,
            100,
            100,
            1000,
            100,
            1,
            -ch,
            0,
            0,
            1000 + ch,
            1000,
            100,
            100,
        )
        for i in range(20):
            pack_into("<HHHHIiH", data, 486 + 500 * ch + 20 * i, 1, 0, 100, 100, 1000 + ch, -i, 0)
    return bytes(data)


def native(lib=None, room=200, hardware=None):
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

    main_name = (hardware or {}).get("main_name", "Main")
    out = [
        b"Pro!Vers:\x007.7.4.0\x00PLC!Type:\x00Mock\x00",
        obj(1, 0, 0, "root"),
        obj(2, 1, 4, "programs"),
        obj(3, 2, 15, main_name),
        obj(4, 3, 11, "header"),
        obj(5, 3, 26, "body"),
        content(2, pack("<II", 1, 3)),
        content(3, bytes(84) + pack("<II", 4, 5)),
        content(4, bytes(8)),
        content(5, string("a := 1;\r\n") + b"\x01", room),
    ]
    if lib:
        out += [obj(6, 1, 24, "external"), content(6, bytes(32) + string(lib))]
    if hardware is not None:
        alt = hardware.get("ethernet", False)
        profile = "FP-XH 32k C40ET,C60ET" if alt else "FP-XH 32k C30T/P,C40T,C60T/P"
        out[0] = out[0].replace(b"Mock", profile.encode())
        out[6] = content(2, pack("<III", 2, 3, 7))
        out[9] = content(5, string(hardware.get("source", "a := 1;\r\n")) + b"\x01", room)
        if "gr_body" in hardware:
            out[5] = obj(5, 3, 107, "body")
            out[9] = content(5, hardware["gr_body"].encode("utf-16le"), room)
        if "graphic" in hardware:
            kind, body, suffix = hardware["graphic"]
            out[5] = obj(5, 3, kind, "body")
            out[9] = content(5, body.encode("utf-16le") + suffix, room)
        out.extend(
            [
                obj(7, 2, 15, "Next"),
                obj(8, 7, 11, "header"),
                obj(9, 7, 26, "body"),
                content(7, bytes(84) + pack("<II", 8, 9)),
                content(8, bytes(8)),
                content(9, string("b := 2;\r\n") + b"\x01", room),
                obj(10, 1, 18, "Tasks"),
                obj(11, 10, 14, "Programs"),
                content(10, pack("<II", 1, 11)),
                content(
                    11,
                    b"\xff" * 4
                    + string("TRUE")
                    + string("0")
                    + string("31")
                    + pack("<IIIII", 0xFFFFFFFE, 3, 100, 101, 102)
                    + bytes(32),
                    100,
                ),
                obj(20, 1, 2, "PLC"),
                obj(21, 20, 100, ""),
                obj(22, 20, 73, ""),
                obj(23, 20, 25, "PMX"),
                content(23, hardware.get("pmx", b"mock-position-block"), hardware.get("pmx_room", 0)),
            ]
        )

        def declaration(key, owner, kind, raw, slack=60):
            return record(
                4, pack("<IIIBBI", key, owner, kind, 0, 2, len(raw)) + zlib.compress(raw), slack
            )

        for n, program in enumerate([main_name, "", "Next"]):
            out.append(declaration(100 + n, 11, 53, string(program)))
        if "gr_body" in hardware:
            out[8] = content(4, pack("<IIII", 0, 2, 103, 104))
            for n, (loc, comment) in enumerate([("%IX0.12", "样本传感器"), ("%MW5.9", "预留")]):
                raw = string("") + bytes(4) + string("") + bytes(2)
                raw += b"".join(string(v) for v in [comment, "", "", loc, "VAR_GLOBAL"])
                out.append(declaration(103 + n, 4, 51, raw))
        dt = hardware.get("dt", 25500)
        wr = hardware.get("wr", 480)
        memory = bytearray(726)
        memory[:22] = "EM_PLCTYPE:".encode("utf-16le")
        memory[46:54] = "SIZE".encode("utf-16le")
        memory[54:58] = pack("<I", 300)
        memory[82:86] = pack("<I", hardware.get("mirror", wr))
        memory[118:122] = pack("<I", dt)
        memory[362:366] = pack("<I", hardware.get("code", 0x834 if alt else 0x836))
        if "type_time" in hardware:
            memory[716:722] = b";\x00" + pack("<I", hardware["type_time"])
        out.append(content(21, bytes(memory), 80))
        host = "\r\n".join(
            [
                "BEGIN_OBJECT COMMUNICATION_AND_NETWORK_PARAMETERS",
                "\tCommunicationType=11",
                "\tBEGIN_OBJECT COMMUNICATION_PARAMETERS_SERIAL",
                "\t\tSerialComPortNumber=1",
                "\t\tSerialBaudRate=115200",
                "\t\tSerialAutoBaudRate=1",
                "\tEND_OBJECT COMMUNICATION_PARAMETERS_SERIAL",
                "\tBEGIN_OBJECT COMMUNICATION_PARAMETERS_ETHERNET",
                "\t\tEthernetDestinationIPAddress=0.0.0.0",
                "\tEND_OBJECT COMMUNICATION_PARAMETERS_ETHERNET",
                "END_OBJECT COMMUNICATION_AND_NETWORK_PARAMETERS",
                "",
            ]
        )
        if hardware.get("bad_host"):
            host = host.replace("END_OBJECT COMMUNICATION_PARAMETERS_SERIAL", "")
        out.append(content(22, host.encode("utf-16le"), 120))
        settings = [
            (106, "R 保持", str(wr)),
            (107, "DT 保持", str(dt)),
            (597, "R 容量", "#1"),
            (539, "DT 容量", "#1"),
            (330, "站号", "1"),
            (331, "通信模式", "#0"),
            (338, "通信速度", hardware.get("baud", "#1")),
            (900, "Password", "mock-secret"),
        ]
        if alt:
            settings.extend(
                [
                    (556, "IPv4地址", "192.0.2.22"),
                    (557, "IPv4子网掩码", "255.255.255.0"),
                    (1624, "目标端口号", "2100"),
                ]
            )
        if hardware.get("full_serial"):
            settings.extend(
                [
                    (521, "站号", "1"),
                    (522, "通信模式", "#0"),
                    (532, "通信速度", "#1"),
                    (350, "站号", "1"),
                    (351, "通信模式", "#2"),
                    (359, "通信速度", "#1"),
                    (603, "站号", "1"),
                    (604, "COM3: 通信模式", "#0"),
                    (611, "通信速度", "#1"),
                ]
            )
        settings.extend(hardware.get("extra_settings", []))
        if hardware.get("duplicate"):
            settings.append((330, "站号", "2"))
        for n, (code, name, value) in enumerate(settings):
            raw = (
                string(name)
                + b"\xff" * 4
                + string(value)
                + pack("<IIIH", code, 0xFFFFFFFE, 8 if code == 331 else 0, 0)
            )
            out.append(
                declaration(
                    hardware.get("first", 200) + n, 0, 61, raw, 0 if hardware.get("tight") else 60
                )
            )
    return b"".join(out)
