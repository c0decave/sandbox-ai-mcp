#!/usr/bin/env python3
"""Checks a built x64dbg plugin (a Windows DLL, read as bytes - never loaded or run): a PE of the expected machine
(x86-64 for the .dp64, i386 for the .dp32) that is a DLL, exports what x64dbg calls (pluginit, plugsetup, plugstop,
CBMENUENTRY) and imports only from the Windows DLLs the reviewed source names (kernel32, ws2_32, user32, gdi32,
advapi32) and ntdll (Zig's standard library) - nothing else, so nothing beyond the reviewed code is loaded with it.

    python3 -I check_plugin.py FILE x64|x86 [FILE x64|x86 ...]

Exit 0 when every file passes, 1 with what is wrong. Standard library only."""
import struct
import sys

MACHINES = {"x64": 0x8664, "x86": 0x014C}
EXPORTS = {"pluginit", "plugsetup", "plugstop", "CBMENUENTRY"}
IMPORTS = {"kernel32.dll", "ws2_32.dll", "user32.dll", "gdi32.dll", "advapi32.dll", "ntdll.dll"}
IMAGE_FILE_DLL = 0x2000


class Problem(ValueError):
    pass


def u16(data, at):
    return struct.unpack_from("<H", data, at)[0]


def u32(data, at):
    return struct.unpack_from("<I", data, at)[0]


def c_string(data, at, limit=256):
    end = data.find(b"\0", at, at + limit)
    if end < 0:
        raise Problem("a name without its end")
    return data[at:end].decode("ascii", "strict")


def sections(data, pe):
    count, optional = u16(data, pe + 6), u16(data, pe + 20)
    first = pe + 24 + optional
    found = []
    for index in range(count):
        at = first + index * 40
        virtual_size, virtual_address, raw_size, raw_pointer = struct.unpack_from("<IIII", data, at + 8)
        found.append((virtual_address, max(virtual_size, raw_size), raw_pointer))
    return found


def offset(table, rva):
    for virtual_address, size, raw_pointer in table:
        if virtual_address <= rva < virtual_address + size:
            return raw_pointer + rva - virtual_address
    raise Problem(f"RVA {rva:#x} is in no section")


def check(data, arch):
    """{"exports", "imports"} of DATA, a plugin for ARCH; Problem when it is not what it must be."""
    if data[:2] != b"MZ":
        raise Problem("not a PE file (no MZ)")
    pe = u32(data, 0x3C)
    if data[pe:pe + 4] != b"PE\0\0":
        raise Problem("not a PE file (no PE signature)")
    machine, characteristics = u16(data, pe + 4), u16(data, pe + 22)
    if machine != MACHINES[arch]:
        raise Problem(f"machine {machine:#06x}, not {arch} ({MACHINES[arch]:#06x})")
    if not characteristics & IMAGE_FILE_DLL:
        raise Problem("not a DLL")
    magic = u16(data, pe + 24)
    directories = pe + 24 + (112 if magic == 0x20B else 96)
    table = sections(data, pe)
    export_rva, import_rva = u32(data, directories), u32(data, directories + 8)
    if not export_rva:
        raise Problem("exports nothing")
    directory = offset(table, export_rva)
    names, names_rva = u32(data, directory + 24), u32(data, directory + 32)
    exports = set()
    for index in range(min(names, 4096)):
        exports.add(c_string(data, offset(table, u32(data, offset(table, names_rva) + 4 * index))))
    missing = EXPORTS - exports
    if missing:
        raise Problem(f"does not export {', '.join(sorted(missing))}")
    imports = set()
    at = offset(table, import_rva) if import_rva else None
    while at is not None:
        name_rva = u32(data, at + 12)
        if not name_rva:
            break
        imports.add(c_string(data, offset(table, name_rva)).lower())
        at += 20
    unexpected = imports - IMPORTS
    if unexpected:
        raise Problem(f"imports from {', '.join(sorted(unexpected))} (only {', '.join(sorted(IMPORTS))})")
    return {"exports": sorted(exports), "imports": sorted(imports)}


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if not argv or len(argv) % 2:
        print("usage: check_plugin.py FILE x64|x86 [FILE x64|x86 ...]", file=sys.stderr)
        return 2
    failed = False
    for path, arch in zip(argv[::2], argv[1::2]):
        if arch not in MACHINES:
            print(f"{path}: {arch} is not x64 or x86", file=sys.stderr)
            return 2
        try:
            with open(path, "rb") as handle:
                found = check(handle.read(), arch)
        except (OSError, Problem, struct.error, UnicodeDecodeError) as exc:
            print(f"{path}: {exc}", file=sys.stderr)
            failed = True
            continue
        print(f"{path}: {arch} DLL, exports {', '.join(found['exports'])}; imports {', '.join(found['imports'])}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
