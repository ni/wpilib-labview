#!/usr/bin/env python3
"""Check CTRELib's calls into CTRE's C API: every Call Library Function Node in lvaddons/CTRELib
against the function's declaration in CTRE's phoenix6 Python package (natives.json's "wheels" pins
it), which declares each function of CTRE_PhoenixTools that it calls with its C types and
structures, and the calls into FRC_CTRELibLV against the functions CTRECanPhoenuixPropertyWrappers.cpp
defines and src/FRC_CTRELibLV/FRC_CTRELibLV.exports.

    python3 scripts/check_ctre_wrappers.py [--unwrapped]
        Reads the VIs with lvkit (pip install lvkit), downloads the pinned phoenix6 wheel as
        fetch_natives.py does, and lists each call that doesn't match: a function CTRE or the shim
        doesn't declare, a library given by a path, wired, named for one platform or linked
        elsewhere than by name or in the add-on's <resource> folder, a convention other than C, and
        a parameter or return value of another C type or passed another way. A call is CTRE's or the
        shim's by its library's file name or its function's name. Exits 1 if any doesn't match, or
        if no call was checked. --unwrapped also lists the declared functions no VI calls.

An Adapt to Type parameter is checked as the type wired to it: a cluster against the structure
declared, member by member. Parameters that point at pointers, at a structure phoenix6 doesn't lay
out, or that pass an address the VI got elsewhere can't be checked; run such calls against CTRE's
simulation build. Such a parameter must still be passed as something that can carry an address,
and a structure as a cluster, an address or a buffer. A string CTRE allocated (CTRE_STRINGS) must be
passed back as its address, and a C string must end with a NUL, which a byte array doesn't unless
the function takes its length too (LENGTH_DELIMITED). get_signal and SetUpdateFrequencyForAll, whose structs hold the CAN bus
name as a pointer, go through FRC_CTRELibLV (LV_CTREGetSignal, LV_CTRESetUpdateFrequencyForAll); the
CTRE functions the shim's C++ looks up, with the typedefs and structures it declares for them, are
checked against phoenix6 too, structure fields by name (apart from case) as well as type. A phoenix6
structure with ctypes layout settings (_pack_, ...) is reported, as its fields can't be compared, and
so is a type passed by value that this can't check (c_long, a structure).
"""

import argparse
import ast
import concurrent.futures
import os
import re
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import fetch_natives  # noqa: E402

VI_LIB = ROOT / "lvaddons" / "CTRELib" / "1" / "vi.lib"
SHIM_EXPORTS = ROOT / "src" / "FRC_CTRELibLV" / "FRC_CTRELibLV.exports"
VI_SUFFIXES = (".vi", ".vim", ".vit")

# CTRE's ctypes types and the C element type a Call Library Function Node passes them as
SCALARS = {"c_int": "int32", "c_int32": "int32", "c_uint": "uint32", "c_uint32": "uint32",
           "c_int16": "int16", "c_uint16": "uint16", "c_int8": "int8", "c_uint8": "uint8",
           "c_ubyte": "uint8", "c_int64": "int64", "c_longlong": "int64", "c_uint64": "uint64",
           "c_ulonglong": "uint64", "c_double": "float64", "c_float": "float32"}
BOOLEANS = {"uint8", "int8", "bool"}  # a C bool is one byte; "bool" is a LabVIEW Boolean
POINTER_SIZED = {"uintptr", "intptr", "uint64", "int64"}
ADDRESSES = {"c_size_t", "c_ssize_t", "c_void_p", "c_char_p"}  # passed as pointer-sized integers
# CTRE_PhoenixTools exports these, but phoenix6 doesn't declare them, so only their library and
# convention are checked
UNDECLARED = {"c_Phoenix_Diagnostics_Create", "c_Phoenix_Diagnostics_Create_On_Port",
              "c_Phoenix_Diagnostics_Dispose", "c_Phoenix_Diagnostics_EnableEarlyShutdown",
              "c_Phoenix_Diagnostics_SetSecondsToStart"}

# Parameters (function -> 1-based indexes) that take a string CTRE allocated (c_ctre_phoenix6_serialize_*),
# so they must pass its address by value: a LabVIEW string there would be LabVIEW's copy, which
# free_memory would free.
CTRE_STRINGS = {"c_ctre_phoenix6_free_memory": {1}, "LV_CTRECopyString": {1}}
# char * parameters (function -> 1-based indexes) whose length the function takes too, so they can be
# a byte array: elsewhere a string must end with a NUL, which LabVIEW doesn't add to array data
LENGTH_DELIMITED = {"c_ctre_phoenix6_set_configs": {5}, "c_ctre_phoenix6_deserialize_double": {2},
                    "c_ctre_phoenix6_deserialize_int": {2}, "c_ctre_phoenix6_deserialize_bool": {2},
                    "c_ctre_phoenix6_deserialize_pgn": {2}}
# The shim's structures that its functions only pass on, whose fields the check doesn't need
OPAQUE = {"CTREDevice"}
# ctypes settings that move a structure's fields, which the check can't compare
LAYOUT_SETTINGS = {"_pack_", "_align_", "_layout_", "_anonymous_"}
LAYOUTS = {}  # phoenix6's structures that use them -> which
FIELD_NAMES = {}  # phoenix6's and the shim's structures -> their fields' names

# FRC_CTRELibLV's source, from which the check reads its exported functions (which VIs call), the
# CTRE functions it looks up (Symbol() through CTREApi's typedefs) and its structures, as phoenix6
# writes its declarations. LStrHandle is a LabVIEW string handle.
SHIM_SOURCE = SHIM_EXPORTS.with_name("CTRECanPhoenuixPropertyWrappers.cpp")
C_TYPES = {"int": "c_int", "int32": "c_int32", "int32_t": "c_int32", "uint32": "c_uint32", "uint32_t": "c_uint32",
           "int16_t": "c_int16", "uint16_t": "c_uint16", "int8_t": "c_int8", "uint8_t": "c_uint8",
           "uInt8": "c_uint8", "int64_t": "c_int64", "uint64_t": "c_uint64", "double": "c_double",
           "float": "c_float", "bool": "c_bool", "char": "c_char", "size_t": "c_size_t", "uintptr_t": "c_size_t",
           "intptr_t": "c_ssize_t", "void": "None", "LStrHandle": "LStrHandle"}
# CTRE functions the shim looks up that phoenix6 doesn't declare, so they can't be compared (none: a
# function phoenix6 doesn't declare can disappear from CTRE's library unnoticed)
SHIM_UNDECLARED = set()
UNCHECKED = "unchecked"


def declarations():
    """phoenix6's version, its declarations (function -> (return type, [argument types])) and its
    structures (name -> [field types])."""
    manifest = fetch_natives.load_manifest()
    wheel = next(w for w in manifest["wheels"] if w["name"] == "phoenix6")
    platform = sorted(wheel["files"])[0]  # every platform's wheel has the same Python
    info = wheel["files"][platform]
    path = fetch_natives.verified_file(info["url"], fetch_natives.wheel_cache(wheel, info["url"]),
                                       info.get("sha256"), f"phoenix6 {wheel['version']} {platform}")
    with zipfile.ZipFile(path) as z:
        name = next(n for n in z.namelist() if n.endswith("phoenix6/phoenix_native.py"))
        tree = ast.parse(z.read(name).decode("utf-8"))
    found, structs = {}, {}
    for node in ast.walk(tree):
        if (isinstance(node, ast.Tuple) and len(node.elts) == 3 and isinstance(node.elts[2], ast.List)
                and isinstance(node.elts[0], ast.Constant) and str(node.elts[0].value).startswith("c_ctre")):
            found[node.elts[0].value] = (ctype(node.elts[1]), [ctype(a) for a in node.elts[2].elts])
        elif isinstance(node, ast.ClassDef):
            for stmt in node.body:
                targets = {t.id for t in getattr(stmt, "targets", []) if isinstance(t, ast.Name)}
                if isinstance(stmt, ast.Assign) and isinstance(stmt.value, ast.List) and "_fields_" in targets:
                    structs[node.name] = [ctype(f.elts[1]) for f in stmt.value.elts]
                    FIELD_NAMES[node.name] = [f.elts[0].value for f in stmt.value.elts]
                    if any(len(f.elts) > 2 for f in stmt.value.elts):  # (name, type, width): a bit field
                        LAYOUTS.setdefault(node.name, set()).add("bit fields")
                if targets & LAYOUT_SETTINGS:
                    LAYOUTS.setdefault(node.name, set()).update(targets & LAYOUT_SETTINGS)
    return wheel["version"], found, structs


def c_type(text, structs):
    """A C declaration ("const char *network", "uintptr_t", "uint8_t units[10]") as phoenix6 writes its
    type: c_char_p, c_size_t, c_uint8 * 10, ..."""
    return c_declaration(text, structs)[0]


def c_declaration(text, structs):
    """A C declaration's type, as c_type gives it, and its name ("" for none)."""
    m = re.fullmatch(r"\s*(?:const\s+)?(\w+)\s*(\**)\s*(?:const\s+)?(\w*)\s*(?:\[(\d+)\])?\s*", text)
    if not m or (m[1] not in C_TYPES and m[1] not in structs):
        raise ValueError(f"can't read the C declaration {' '.join(text.split())!r}")
    base, stars, name, count = m[1], len(m[2]), m[3], m[4]
    t = C_TYPES.get(base, base)
    if stars and base in ("char", "void"):
        t, stars = ("c_char_p" if base == "char" else "c_void_p"), stars - 1
    for _ in range(stars):
        t = f"POINTER({t})"
    return (f"{t} * {count}" if count else t), name


def shim_declarations():
    """FRC_CTRELibLV's exported functions and the CTRE functions it looks up, as declarations() gives
    phoenix6's (name -> (return type, [argument types])), its plain C structures, and what of it
    can't be read."""
    src = re.sub(r"//[^\n]*", "", SHIM_SOURCE.read_text(encoding="utf-8"))
    # Windows arm64's stubs, which take void pointers and call nothing
    src = re.sub(r"#if defined\(_WIN32\) && defined\(_M_ARM64\)\n.*?\n#else\n", "", src, flags=re.S)
    names = set(re.findall(r"^struct (\w+) \{", src, re.M))
    structs, unread = {}, {}
    for name, body in re.findall(r"^struct (\w+) \{\n(.*?)\n\};", src, re.M | re.S):
        try:
            fields = [c_declaration(f, names) for f in body.split(";") if f.strip()]
            structs[name] = [t for t, _ in fields]
            FIELD_NAMES[name] = [n for _, n in fields]
        except ValueError as e:
            unread[name] = str(e)  # not a plain C structure (CTREDevice, ...)

    def prototype(ret, params):
        params = [] if params.strip() in ("", "void") else params.split(",")
        return c_type(ret, names), [c_type(p, names) for p in params]

    exports = {n: prototype(r, p) for r, n, p in
               re.findall(r'extern "C" ([\w\s*]+?)\s*\b(LV_\w+)\(([^)]*)\)\s*\{', src)}
    typedefs = {n: prototype(r, p) for r, n, p in re.findall(r"typedef ([\w\s*]+?)\s*\(\*(\w+)\)\(([^)]*)\);", src)}
    fields = re.search(r"struct CTREApi \{(.*?)\};", src, re.S)[1]
    api = {f: t for t, f in re.findall(r"^\s*(\w+)\s+(\w+);", fields, re.M)}
    # Symbol(lib, "name", a.field), or need("name", a.field) for the functions the property nodes need
    lookups = re.findall(r'\b(?:Symbol\s*\(\s*lib\s*,|need\s*\()\s*"(\w+)"\s*,\s*a\.(\w+)\s*\)', src)
    looked_up = {s: typedefs[api[f]] for s, f in lookups}
    problems = []
    calls = re.findall(r"\bSymbol\s*\(\s*lib\b[^)]*\)|\bneed\s*\([^)]*\)", src)
    if len(lookups) != len([c for c in calls if not re.fullmatch(r"Symbol\s*\(\s*lib\s*,\s*name\s*,\s*fn\s*\)", c)]):
        problems.append('a lookup isn\'t Symbol(lib, "name", a.field) or need("name", a.field), so it can\'t be checked')
    used = {m for decl in [*exports.values(), *looked_up.values()] for t in [decl[0], *decl[1]]
            for m in re.findall(r"\w+", t) if m in names}
    for name in sorted(used - set(structs) - OPAQUE):
        problems.append(f"struct {name}: {unread.get(name, 'not found')}, so its layout can't be checked")
    return exports, looked_up, structs, problems


def ctype(expr):
    """A declared type without the module name: c_int, POINTER(c_double), c_uint8 * 10, ..."""
    return re.sub(r"\bc\.", "", ast.unparse(expr))


def scalar_types(declared):
    """The C types a Call Library Function Node can pass the declared scalar type as, or None when
    it isn't a scalar."""
    if declared == "c_bool":
        return BOOLEANS
    if declared == "c_char":
        return {"uint8", "int8"}
    if declared in SCALARS:
        return {SCALARS[declared]}
    if declared in ADDRESSES or declared.startswith(("CFUNCTYPE(", "POINTER(")):
        return POINTER_SIZED
    return None


def fits(declared, shape, structs):
    """Whether a member of a cluster that LabVIEW passes (its shape) lays out as the declared type."""
    if declared in structs:
        fields = structs[declared]
        return (isinstance(shape, tuple) and len(shape) == len(fields)
                and all(fits(f, s, structs) for f, s in zip(fields, shape)))
    if m := re.fullmatch(r"(\w+) \* (\d+)", declared):
        return (isinstance(shape, tuple) and len(shape) == int(m[2])
                and all(fits(m[1], s, structs) for s in shape))
    if declared == "LStrHandle":
        return shape == "LStrHandle"
    types = scalar_types(declared)
    return types is not None and isinstance(shape, str) and shape in types


def describe(shape):
    if isinstance(shape, tuple):
        return "{" + ", ".join(describe(s) for s in shape) + "}"
    return shape


def check(declared, param, structs, is_return):
    """None when a parameter (kind, C type, shape of what an Adapt to Type parameter is wired to)
    passes the declared type, UNCHECKED when that can't be told, else how it doesn't."""
    kind, c_type, shape = param
    passed = f"{kind} {c_type}" if c_type else kind
    if declared == "None":
        return None if is_return and kind == "no_value" else passed
    types = scalar_types(declared)
    if is_return:  # a type this can't pass (c_long, a structure, ...) isn't one LabVIEW can either
        return None if types is not None and kind == "value" and c_type in types else passed
    if declared == "c_void_p" and kind == "c_string":  # a string the function only passes on
        return None
    if declared == "c_char_p" and kind == "c_string":
        return None
    m = re.fullmatch(r"POINTER\((.+)\)", declared)
    if not m:
        # by value: a type this can't pass (c_long, a structure, ...) isn't one LabVIEW can either
        return None if types is not None and kind == "value" and c_type in types else passed
    target = m[1]
    if kind == "value" and c_type in POINTER_SIZED:
        return UNCHECKED  # an address the VI got elsewhere
    if kind in ("value", "no_value", "unsupported"):
        return passed  # can't carry a pointer
    if target in structs:
        if found := layout_settings(target, structs):
            return f"{passed} for a structure with {', '.join(sorted(found))}, which this can't compare"
        if kind == "array_data":
            return UNCHECKED  # a buffer, whose size can't be told
        if kind != "adapt_to_type":
            return passed  # a pointer to one number, a string, or a handle (a pointer to a pointer)
        if shape is None:
            return UNCHECKED
        return None if fits(target, shape, structs) else f"a cluster {describe(shape)}"
    elements = scalar_types(target) if not target.startswith("POINTER(") else None
    if elements is None:
        return UNCHECKED  # a pointer to pointers, or a structure phoenix6 doesn't lay out
    if kind in ("pointer", "array_data"):
        return None if c_type in elements else passed
    if kind == "adapt_to_type":
        if shape is None:
            return UNCHECKED
        return None if shape in elements else f"adapt_to_type wired to {describe(shape)}"
    return passed


def layout_settings(name, structs):
    """The ctypes layout settings of a structure and of the structures in it."""
    found = set(LAYOUTS.get(name, ()))
    for field in structs.get(name, ()):
        inner = re.sub(r" \* \d+$", "", field)
        if inner != name:
            found |= layout_settings(inner, structs)
    return found


def shape_of(layout):
    """The shape of an lvkit layout: its C type, "LStrHandle", or a tuple of its members' shapes."""
    from lvkit.codegen.nodes.ext_func_layout import ArrayHandle, Cluster, Scalar, StringHandle

    if isinstance(layout, Scalar):
        return layout.element
    if isinstance(layout, StringHandle):
        return "LStrHandle"
    if isinstance(layout, ArrayHandle):
        return f"array handle of {layout.element}"
    if isinstance(layout, Cluster):
        return tuple(shape_of(m.layout) for m in layout.members)
    return None


def calls_in(vi):
    """The Call Library Function Nodes of a VI, as lvkit reads them."""
    from lvkit.codegen.nodes.ext_func_layout import parameter_layout
    from lvkit.graph import InMemoryVIGraph
    from lvkit.graph.loading import LoadMode

    graph = InMemoryVIGraph()
    key = graph.load_vi(vi, mode=LoadMode.NONE)
    calls = []
    for node in graph.iter_nodes(key):
        call = getattr(node, "ext_func", None)
        if call:
            params = []
            for i, p in enumerate(call.params):
                shape = None
                if p.kind.value == "adapt_to_type" and i < len(call.row_terminal_ids):
                    # passed as a pointer to the wired value, so it has the wire's type
                    output = call.row_terminal_ids[i][1]
                    terminal = next((t for t in node.terminals if t.id == output), None)
                    if terminal is not None:
                        shape = shape_of(parameter_layout(terminal.lv_type, "")[0])
                params.append((p.kind.value, p.c_type, shape))
            path_in = call.path_in_terminal_id
            calls.append({"library": call.library, "function": call.function,
                          "convention": call.calling_convention, "cut": call.cut_name, "params": params,
                          "path_wired": bool(path_in and graph.incoming_edges(path_in)),
                          "link": tuple(call.library_path_tokens)})
    return calls


def library_stem(library):
    """A library's file name without its folder, lib prefix and extensions: ctre_phoenixtools for
    CTRE_PhoenixTools.*, libCTRE_PhoenixTools.so and C:\\...\\CTRE_PhoenixTools.dll."""
    name = re.split(r"[\\/:]", library)[-1].lower()
    return re.sub(r"^lib", "", name).split(".")[0]


def problems_of(call, decls, structs, shim, shim_exports):
    """What's wrong with a call, how many of its parameters can't be checked, and whether its
    prototype was checked."""
    library, function = call["library"], call["function"]
    stem = library_stem(library) if library is not None else None
    if stem == "frc_ctreliblv" or function.startswith("LV_CTRE"):
        expected, who = "FRC_CTRELibLV.*", "FRC_CTRELibLV declares"
    elif stem == "ctre_phoenixtools" or function.startswith(("c_ctre", "c_Phoenix")):
        expected, who = "CTRE_PhoenixTools.*", "phoenix6 declares"
    else:
        return [], 0, False  # another library: not this check's
    if library is None or call.get("path_wired"):
        return [f"{function}: the library's path is wired, so the library it loads can't be checked"], 0, False
    if call["cut"]:
        return [f"{function}: LabVIEW cut the name to 31 characters ({call['cut']})"], 0, False
    problems = []
    if library != expected:
        problems.append(f"{function}: library {library}, not {expected} (found on every platform)")
    # the path LabVIEW saved: the library's file name, or that name in the add-on's resource folder
    link = call.get("link", ())
    if link and not ((len(link) == 1 or (len(link) == 2 and link[0] == "<resource>"))
                     and library_stem(link[-1]) == library_stem(expected)):
        problems.append(f"{function}: LabVIEW links it to {'/'.join(link)}, not the add-on's {expected}")
    if call["convention"] != "c":
        problems.append(f"{function}: {call['convention']} convention, not C")
    if expected == "FRC_CTRELibLV.*":
        if function not in shim_exports:
            problems.append(f"{function}: FRC_CTRELibLV doesn't export it")
        declared = shim.get(function)
        if declared is None:
            return problems + [f"{function}: {SHIM_SOURCE.name} doesn't define it"], 0, False
    else:
        declared = decls.get(function)
        if declared is None:
            return problems + ([] if function in UNDECLARED else [f"{function}: phoenix6 doesn't declare it"]), 0, False
    if not call["params"]:
        return problems + [f"{function}: lvkit can't read its prototype"], 0, False
    returns, arguments = declared
    (ret, *params) = call["params"]
    if len(params) != len(arguments):
        return problems + [f"{function}: {len(params)} parameters, {who} {len(arguments)}"], 0, True
    unchecked = 0
    rows = [("return value", ret, returns, True)] + [
        (f"parameter {i}", p, a, False) for i, (p, a) in enumerate(zip(params, arguments), 1)]
    for index, (name, param, declared_type, is_return) in enumerate(rows):
        if (declared_type == "c_char_p" and index in LENGTH_DELIMITED.get(function, ())
                and param[:2] in {("array_data", "uint8"), ("array_data", "int8")}):
            found = None
        elif index in CTRE_STRINGS.get(function, ()):
            kind, c_type, _ = param
            # the declared type must still be an address for the value passed to be one
            address = declared_type in ("c_char_p", "c_void_p") and kind == "value" and c_type in POINTER_SIZED
            found = None if address else (
                f"{kind} {c_type}" if c_type else kind) + " (it must be the address CTRE returned, by value)"
        else:
            found = check(declared_type, param, structs, is_return)
        if found == UNCHECKED:
            unchecked += 1
        elif found:
            problems.append(f"{function}: {name} is {found}, {who} {declared_type}")
    return problems, unchecked, True


def canonical(t, structs):
    """A declared type with C's equivalent names made the same, and structures spelled out by field,
    with the fields' names apart from case."""
    if t in SCALARS:
        return SCALARS[t]
    if m := re.fullmatch(r"POINTER\((.+)\)", t):
        return "*" + canonical(m[1], structs)
    if m := re.fullmatch(r"(\w+) \* (\d+)", t):
        return f"{canonical(m[1], structs)}[{m[2]}]"
    if t in structs:
        names = FIELD_NAMES.get(t) or [""] * len(structs[t])
        return "{" + ", ".join(f"{n.lower()}: {canonical(f, structs)}" for n, f in zip(names, structs[t])) + "}"
    return t


def shim_ctre_problems(looked_up, shim_structs, decls, structs):
    """How the CTRE functions FRC_CTRELibLV looks up, and the structures it passes them, differ from
    phoenix6's declarations."""
    problems = []
    for function, (ret, args) in sorted(looked_up.items()):
        theirs = decls.get(function)
        if theirs is None:
            if function not in SHIM_UNDECLARED:
                problems.append(f"{function}: FRC_CTRELibLV looks it up, but phoenix6 doesn't declare it")
            continue
        mine = [canonical(t, shim_structs) for t in [ret, *args]]
        their = [canonical(t, structs) for t in [theirs[0], *theirs[1]]]
        if len(mine) != len(their):
            problems.append(f"{function}: FRC_CTRELibLV declares {ret} ({', '.join(args)}), phoenix6 declares "
                            f"{theirs[0]} ({', '.join(theirs[1])})")
        else:
            for i, (a, b) in enumerate(zip(mine, their)):
                if a != b:
                    what = "the return value" if i == 0 else f"parameter {i}"
                    problems.append(f"{function}: {what} is {a} in FRC_CTRELibLV, {b} in phoenix6")
        for t in [theirs[0], *theirs[1]]:
            name = re.sub(r"^(POINTER\()+|\)+$", "", t)
            if found := layout_settings(name, structs):
                problems.append(f"{function}: phoenix6 sets {', '.join(sorted(found))} on {name}, which this "
                                "can't compare")
    return problems


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--unwrapped", action="store_true", help="list the declared functions no VI calls")
    args = parser.parse_args()

    version, decls, phoenix_structs = declarations()
    shim, looked_up, shim_structs, shim_problems = shim_declarations()
    structs = {**phoenix_structs, **shim_structs}
    shim_exports = {line.strip() for line in SHIM_EXPORTS.read_text(encoding="utf-8").splitlines()[1:]
                    if line.strip()}
    vis = sorted(p for p in VI_LIB.rglob("*") if p.suffix.lower() in VI_SUFFIXES)
    if not vis:
        print(f"no VIs in {VI_LIB}")
        return 1
    os.environ.setdefault("LVKIT_CACHE_DIR", str(ROOT / "build" / "lvkit-cache"))
    failed, called, unchecked, problems, count, checked = [], set(), 0, {}, 0, 0
    if shim_problems:
        problems[SHIM_SOURCE.name] = list(shim_problems)
    for function in sorted(set(shim) ^ shim_exports):
        problems.setdefault(SHIM_EXPORTS.name, []).append(
            f"{function}: {'defined' if function in shim else 'exported'}, but not "
            f"{'exported' if function in shim else 'defined'}")
    if found := shim_ctre_problems(looked_up, shim_structs, decls, phoenix_structs):
        problems.setdefault(SHIM_SOURCE.name, []).extend(found)
    with concurrent.futures.ProcessPoolExecutor() as pool:
        for vi, result in zip(vis, pool.map(_calls_or_error, vis, chunksize=8)):
            name = vi.relative_to(VI_LIB).as_posix()
            if isinstance(result, str):
                failed.append(f"{name}: {result}")
                continue
            for call in result:
                count += 1
                called.add(call["function"])
                found, n, prototype_checked = problems_of(call, decls, structs, shim, shim_exports)
                unchecked += n
                checked += prototype_checked
                if found:
                    problems.setdefault(name, []).extend(found)

    if not checked:
        problems.setdefault(VI_LIB.name, []).append("no call into CTRE_PhoenixTools or FRC_CTRELibLV was checked")
    for name, found in sorted(problems.items()):
        print(name)
        for problem in found:
            print(f"  {problem}")
    for line in failed:
        print(f"couldn't read {line}")
    declared = sorted(f for f in decls if f not in called)
    if args.unwrapped:
        print(f"\nphoenix6 functions no VI calls ({len(declared)}):")
        for function in declared:
            print(f"  {function}")
    print(f"\n{count} calls in {len(vis)} VIs ({checked} checked) against phoenix6 {version}: "
          f"{sum(map(len, problems.values()))} "
          f"problems in {len(problems)} files, {unchecked} parameters whose layout can't be checked, "
          f"{len(failed)} VIs unread, {len(declared)} declared functions not called")
    return 1 if problems or failed else 0


def _calls_or_error(vi):
    try:
        return calls_in(vi)
    except Exception as e:  # one unreadable VI doesn't stop the check
        return f"{type(e).__name__}: {e}"


if __name__ == "__main__":
    sys.exit(main())
