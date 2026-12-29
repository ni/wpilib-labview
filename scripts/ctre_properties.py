#!/usr/bin/env python3
"""Generate CTRELib's property node classes from the phoenix6 wheel in natives.json.

    python scripts/ctre_properties.py           write lvaddons/CTRELib/1/resource/objmgr/CTREPhoenix.rc
                                                and src/FRC_CTRELibLV/include/ctre_native_props.h
    python scripts/ctre_properties.py --check   exit 1 if either is out of date

Every Phoenix 6 config of a device becomes a read/write property "Configs:<group>:<config>", and
every status signal a read-only property "Signals:<signal>" (faults "Signals:Faults:<fault>" and
"Signals:Sticky Faults:<fault>"), named, typed and documented as phoenix6's Python API has them:
configs from phoenix6/configs (config_groups.py, and each device's configuration for its groups),
signals from the getters in phoenix6/hardware/core, enums from phoenix6/signals/spn_enums.py.

A property's ID (its selector in the .rc file) is 0x10000 plus the SPN that holds its value, so IDs
stay the same from one Phoenix 6 release to the next. A signal phoenix6 reads from one of several SPNs
(a closed-loop value in the units of the active control) lists them all, and the shim returns the one
updated last.

Classes (generic type FRCCANDevice, defined in the wpilib add-on's FRCCANDevice.rch):
  CTREPhoenix     every CTRE device; the properties every device has
  CTRETalon       Talon FX and FXS (parents CTREPhoenix and CANMotor); a property only one of them
                  has reports that it isn't supported on the other
  CTRECANcoder, CTRECANdi, CTRECANdle, CTRECANrange, CTREPigeon2   (parent CTREPhoenix)
"""
import argparse
import ast
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from ctre_spns import spn_values, wheel_sources  # noqa: E402

RC = ROOT / "lvaddons" / "CTRELib" / "1" / "resource" / "objmgr" / "CTREPhoenix.rc"
HEADER = ROOT / "src" / "FRC_CTRELibLV" / "include" / "ctre_native_props.h"
ID_BASE = 0x10000

# device (phoenix6's module names) -> class, and the classes' display names and parents
DEVICES = {"talon_fx": "CTRETalon", "talon_fxs": "CTRETalon", "cancoder": "CTRECANcoder", "candi": "CTRECANdi",
           "candle": "CTRECANdle", "canrange": "CTRECANrange", "pigeon2": "CTREPigeon2"}
CLASSES = {"CTREPhoenix": ("CTREPhoenix", []), "CTRETalon": ("CTRE Talon", ["CTREPhoenix", "CANMotor"]),
           "CTRECANcoder": ("CTRE CANcoder", ["CTREPhoenix"]), "CTRECANdi": ("CTRE CANdi", ["CTREPhoenix"]),
           "CTRECANdle": ("CTRE CANdle", ["CTREPhoenix"]), "CTRECANrange": ("CTRE CANrange", ["CTREPhoenix"]),
           "CTREPigeon2": ("CTRE Pigeon 2", ["CTREPhoenix"])}
DEVICE_ORDER = {d: i for i, d in enumerate(DEVICES)}
DEVICE_NAMES = {"talon_fx": "Talon FX", "talon_fxs": "Talon FXS", "cancoder": "CANcoder", "candi": "CANdi",
                "candle": "CANdle", "canrange": "CANrange", "pigeon2": "Pigeon 2"}
MODELS = {"talon_fx": "talon fx", "talon_fxs": "talon fxs", "cancoder": "cancoder", "candi": "candi", "candle": "candle",
          "canrange": "canrange", "pigeon2": "pigeon 2"}  # as the open VIs name them
CONFIGURATION = {"talon_fx": "TalonFXConfiguration", "talon_fxs": "TalonFXSConfiguration",
                 "cancoder": "CANcoderConfiguration", "candi": "CANdiConfiguration", "candle": "CANdleConfiguration",
                 "canrange": "CANrangeConfiguration", "pigeon2": "Pigeon2Configuration"}


def words(name):
    """PascalCase -> words, keeping gains such as kP and acronyms such as CAN whole."""
    name = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])|(?<=[a-z])(?=[0-9])", " ", name)
    name = re.sub(r"\bk ([A-Z])\b", r"k\1", name).replace("_", " ").strip()
    for pattern, repl in NAME_FIXES:
        name = re.sub(pattern, repl, name)
    return name


# product names and acronyms the PascalCase split breaks apart or lowercases
NAME_FIXES = [(r"\bCA N(coder|di|dle|range|ifier)\b", r"CAN\1"), (r"\bTo F\b", "ToF"), (r"\bFov\b", "FOV"),
              (r"\bLed\b", "LED"), (r"\bV Bat\b", "VBat")]
# enum member words (phoenix6's UPPER_CASE) that aren't just capitalized
ENUM_WORDS = {"CANCODER": "CANcoder", "CANDI": "CANdi", "CANDLE": "CANdle", "CANRANGE": "CANrange",
              "CANIFIER": "CANifier", "FOC": "FOC", "FX": "FX", "FXS": "FXS", "PWM1": "PWM1", "PWM2": "PWM2",
              "LED": "LED", "LEDS": "LEDs", "AB": "AB", "AC": "AC", "BC": "BC", "DC": "DC", "RGB": "RGB",
              "RGBW": "RGBW", "GRB": "GRB", "GRBW": "GRBW", "BRG": "BRG", "BRGW": "BRGW", "JST": "JST", "NEO": "NEO",
              "NEO550": "NEO 550", "FALCON500": "Falcon 500", "RANGE100": "Range 100"}


def enum_label(member):
    return " ".join(ENUM_WORDS.get(w, w if w.isdigit() else w.capitalize()) for w in member.split("_"))


def doc_parts(doc):
    """(description, notes): the first paragraph, and the '- Name: value' lines (units, range)."""
    doc = (doc or "").strip()
    paras = [" ".join(p.split()) for p in re.split(r"\n\s*\n", doc) if p.strip()]
    notes = dict(re.findall(r"^\s*- (Minimum Value|Maximum Value|Default Value|Units): (.+)$", doc, re.M))
    desc = next((p for p in paras if not p.startswith("- ") and not p.startswith(":")), "")
    return desc, notes


def enums(sources):
    tree = ast.parse(sources["phoenix6/signals/spn_enums.py"])
    out = {}
    for c in tree.body:
        if isinstance(c, ast.ClassDef):
            members = [(t.targets[0].id, t.value.value) for t in c.body
                       if isinstance(t, ast.Assign) and isinstance(t.value, ast.Constant) and isinstance(t.value.value, int)]
            if members:
                out[c.name] = members
    return out


def spn_name(node):
    """SpnValue.NAME.value -> NAME"""
    if isinstance(node, ast.Attribute) and node.attr == "value" and isinstance(node.value, ast.Attribute) \
            and isinstance(node.value.value, ast.Name) and node.value.value.id == "SpnValue":
        return node.value.attr
    return None


def config_groups(sources):
    """{group class: (display name, [(field, display name, kind, annotation, spn name, doc)])}"""
    source = sources["phoenix6/configs/config_groups.py"]
    tree = ast.parse(source)
    groups = {}
    for c in tree.body:
        if not isinstance(c, ast.ClassDef) or not c.name.endswith("Configs"):
            continue
        methods = {f.name: f for f in c.body if isinstance(f, ast.FunctionDef)}
        if "serialize" not in methods or "__init__" not in methods:
            continue
        docs = {}
        body = methods["__init__"].body
        for i, st in enumerate(body):
            if isinstance(st, ast.AnnAssign) and isinstance(st.target, ast.Attribute):
                field = st.target.attr
                ann = ast.unparse(st.annotation)
                nxt = body[i + 1] if i + 1 < len(body) else None
                doc = nxt.value.value if isinstance(nxt, ast.Expr) and isinstance(nxt.value, ast.Constant) else ""
                docs[field] = (ann, doc)
        # display names as phoenix6 prints them (__str__: "    StatorCurrentLimit: " + ...)
        text = ast.get_source_segment(source, methods["__str__"]) if "__str__" in methods else ""
        names = re.findall(r'ss\.append\("    (\w+): " \+ str\(self\.(\w+)\)', text)
        display = {field: name for name, field in names}
        title = re.search(r'ss\.append\("Config Group: (\w+)"\)', text)
        fields = []
        for call in ast.walk(methods["serialize"]):
            if isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute) \
                    and call.func.attr.startswith("c_ctre_phoenix6_serialize_"):
                kind = call.func.attr.rsplit("_", 1)[1]
                spn = spn_name(call.args[0])
                value = call.args[1]
                if isinstance(value, ast.Attribute) and value.attr == "value":  # self.x.value (an enum)
                    value = value.value
                field = value.attr if isinstance(value, ast.Attribute) else None
                if spn and field in docs:
                    ann, doc = docs[field]
                    fields.append((field, display.get(field, field), kind, ann, spn, doc))
        groups[c.name] = (title.group(1) if title else c.name[:-len("Configs")], fields)
    return groups


def device_groups(sources, device):
    """[(attribute, group class)] of a device's configuration, in order."""
    tree = ast.parse(sources[f"phoenix6/configs/{device}_configs.py"])
    cls = next(c for c in tree.body if isinstance(c, ast.ClassDef) and c.name == CONFIGURATION[device])
    init = next(f for f in cls.body if isinstance(f, ast.FunctionDef) and f.name == "__init__")
    out = []
    for st in init.body:
        if isinstance(st, ast.AnnAssign) and isinstance(st.target, ast.Attribute):
            ann = ast.unparse(st.annotation)
            if ann.endswith("Configs"):
                out.append((st.target.attr, ann))
    return out


def device_signals(sources, device):
    """[(display name, spn names, annotation, doc)] of a device's status signal getters."""
    tree = ast.parse(sources[f"phoenix6/hardware/core/core_{device}.py"])
    out = []
    for c in tree.body:
        if not isinstance(c, ast.ClassDef):
            continue
        for f in c.body:
            if not (isinstance(f, ast.FunctionDef) and f.name.startswith("get_")):
                continue
            args = [a.arg for a in f.args.args]
            if args != ["self", "refresh"] or not f.returns or not ast.unparse(f.returns).startswith("StatusSignal["):
                continue
            ann = ast.unparse(f.returns)[len("StatusSignal["):-1]
            doc = ast.get_docstring(f) or ""
            ret = next((s for s in f.body if isinstance(s, ast.Return)), None)
            if not ret or not isinstance(ret.value, ast.Call):
                continue
            spns = [spn_name(ret.value.args[0])]
            filler = next((s for s in f.body if isinstance(s, ast.Assign) and s.targets[0].id == "map_filler"), None)
            if filler is not None:
                spns = [spn_name(k) for k in filler.value.body.keys]
            m = re.search(r":returns: (\w+) Status Signal", doc)
            name = m.group(1) if m else "".join(w.capitalize() for w in f.name[4:].split("_"))
            if None in spns:
                continue
            out.append((name, spns, ann, doc, f.name[len("get_"):]))
    return out


def device_setters(sources, device):
    """{signal getter name without get_: SPN name} of the values a device's configurator sets, such as
    set_position (sent with override, so setting the same position again works)."""
    tree = ast.parse(sources[f"phoenix6/configs/{device}_configs.py"])
    out = {}
    for c in tree.body:
        if not (isinstance(c, ast.ClassDef) and c.name.endswith("Configurator")):
            continue
        for f in c.body:
            if isinstance(f, ast.FunctionDef) and f.name.startswith("set_") \
                    and [a.arg for a in f.args.args][:2] == ["self", "new_value"]:
                for call in ast.walk(f):
                    if isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute) \
                            and call.func.attr.startswith("c_ctre_phoenix6_serialize_") and spn_name(call.args[0]):
                        out[f.name[len("set_"):]] = spn_name(call.args[0])
    return out


ASCII = {"\u2103": "C", "\u00b0": " deg", "\u00ae": "", "\u2122": "", "\u00b5": "u", "\u2013": "-", "\u2014": "-",
         "\u2019": "'", "\u2018": "'", "\u201c": "'", "\u201d": "'", "\u00b2": "^2", "\u00b3": "^3", "\u03bc": "u"}


def ascii_text(text):
    text = "".join(ASCII.get(ch, ch) for ch in text).replace('"', "'")
    return text.encode("ascii", "ignore").decode()


def lv_type(kind, ann, enum_defs):
    """The .rc data type of a config (kind int/double/bool) or a signal (kind None)."""
    if ann in enum_defs:
        members = enum_defs[ann]
        base = "iL" if any(v < 0 for _, v in members) else "uL"
        items = ", ".join(f'"{enum_label(n)}"={v}' for n, v in members)
        return f"{base}\tenum\t{{{items}}}", "enum32" if base == "iL" else "uenum32"
    if kind == "bool" or ann == "bool":
        return "bool", "bool"
    if kind == "int" or ann == "int":
        return "iL", "i32"
    return "fD", "f64"


def needs_rate(doc):
    """A signal phoenix6 says has no data until its update frequency is set (default 0 Hz)."""
    return "must have its update frequency configured" in " ".join((doc or "").split())


def help_text(leaf, doc, config):
    desc, notes = doc_parts(doc)
    parts = [f"{leaf}: {desc}" if desc else leaf]
    if not config and needs_rate(doc):
        parts.append("It has no data until its update frequency is set (Set Update Frequency); until then it reports a timeout.")
    if "Units" in notes:
        parts.append(f"Units: {notes['Units']}.")
    if "Minimum Value" in notes and "Maximum Value" in notes:
        parts.append(f"Range: {notes['Minimum Value']} to {notes['Maximum Value']}.")
    if config and "Default Value" in notes:
        default = notes["Default Value"]
        m = re.match(r"\w+Value\.(\w+)$", default)
        parts.append(f"Default: {enum_label(m.group(1)) if m else default}.")
    return ascii_text(" ".join(parts))


def properties(sources):
    """[{id, name, ident, rctype, ctype, access, kind, spns, help, devices}] for every device's configs and signals."""
    spns = spn_values(sources)
    enum_defs = enums(sources)
    groups = config_groups(sources)
    props = {}

    def add(device, key, prop):
        # the same name can be another signal on another kind of device (a CANcoder's Velocity isn't a
        # Talon's), which is fine in another class
        p = props.setdefault((key, tuple(prop["spns"]), prop["rctype"]), dict(prop, devices=set()))
        p["devices"].add(device)

    for device in DEVICES:
        for _, group_class in device_groups(sources, device):
            group_name, fields = groups[group_class]
            for field, display, kind, ann, spn, doc in fields:
                rctype, ctype = lv_type(kind, ann, enum_defs)
                leaf = words(display)
                name = f"Configs:{words(group_name)}:{leaf}"
                add(device, name, {"id": ID_BASE + spns[spn], "name": name, "ident": f"Cfg{group_name}{display}",
                                   "rctype": rctype, "ctype": ctype, "access": "readwrite", "kind": "config",
                                   "spns": [spns[spn]], "spn_names": [spn], "set_spn": 0, "help": help_text(leaf, doc, True),
                                   "notes": doc_parts(doc)[1], "enum": enum_defs.get(ann)})
        setters = device_setters(sources, device)
        for display, spn_list, ann, doc, method in device_signals(sources, device):
            rctype, ctype = lv_type(None, ann, enum_defs)
            m = re.match(r"(Sticky)?Fault_(\w+)$", display)
            if m:
                leaf = words(m.group(2))
                name = f"Signals:{'Sticky Faults' if m.group(1) else 'Faults'}:{leaf}"
            elif display.startswith("Version"):
                leaf = words(display[len("Version"):]) or "Full"
                name = f"Signals:Version:{leaf}"
            else:
                leaf = words(display)
                name = f"Signals:{leaf}"
            setter = setters.get(method)
            add(device, name, {"id": ID_BASE + spns[spn_list[0]], "name": name, "ident": f"Sig{display}",
                               "rctype": rctype, "ctype": ctype, "access": "readwrite" if setter else "readonly",
                               "kind": "signal", "set_spn": spns[setter] if setter else 0,
                               "spns": [spns[s] for s in spn_list], "spn_names": spn_list,
                               "help": help_text(leaf, doc, False), "notes": doc_parts(doc)[1], "needs_rate": needs_rate(doc),
                               "enum": enum_defs.get(ann)})
    # one property per value in a class: a Talon FXS has some of a Talon FX's configs in other groups
    # (External Feedback for Feedback), which become the Talon FX's, with the other name in the help
    merged = {}
    for p in sorted(props.values(), key=lambda p: (p["id"], min(DEVICE_ORDER[d] for d in p["devices"]))):
        key = (tuple(classes_of(p)), tuple(p["spns"]))
        if key in merged:
            first = merged[key]
            first["devices"] |= p["devices"]
            first["help"] += f" (On a {' and '.join(DEVICE_NAMES[d] for d in sorted(p['devices']))}: {p['name']}.)"
            continue
        merged[key] = p
    out = sorted(merged.values(), key=lambda p: (p["id"], classes_of(p)))
    names = {}
    for p in out:
        for cls in classes_of(p):
            if (cls, p["name"]) in names:
                raise SystemExit(f"{cls}: {p['name']} is two different values ({names[cls, p['name']]} and {p['spn_names']})")
            names[cls, p["name"]] = p["spn_names"]
    return out

def classes_of(prop):
    devices = prop["devices"]
    if devices >= set(DEVICES):
        return ["CTREPhoenix"]
    return sorted({DEVICES[d] for d in devices})


def rc_text(props, version):
    lines = ["RCversion: 3", 'include: "FRCCANDevice.rch"', "",
             f"// Generated by scripts/ctre_properties.py from phoenix6 {version}; don't edit.", "",
             "///// CANMotor Forward Declaration /////", "class: CANMotor", "genericType: FRCCANDevice",
             "passAttributeError: none", 'className: "CAN Motor"', "flags: 0", ""]
    idents = set()
    for cls, (display, parents) in CLASSES.items():
        lines += [f"///// {cls} Class Definition /////", f"class: {cls}", "genericType: FRCCANDevice",
                  "passAttributeError: none", f'className: "{display}"']
        if parents:
            lines.append(f"super: {', '.join(parents)}")
        lines += ["flags: 0", ""]
        for p in props:
            if cls not in classes_of(p):
                continue
            ident = p["ident"]
            if ident in idents:
                ident = f"{ident}_{p['id']:X}"
            idents.add(ident)
            lines += [f"attribute:  {ident}\t", f'    "{p["name"]}"', f"\t{p['rctype']}\t{p['access']}\t29\t  {p['id']:X}",
                      f'\t"{p["help"]}"\t""\t""\tFRC_CTRELibLV.*\tLV_CTREPhoenixGetAttribute\tLV_CTREPhoenixSetAttribute\t@NoReset',
                      ""]
    return "\n".join(lines) + "\n"


def header_text(props, version):
    rows, seen = [], set()
    for p in props:
        if p["id"] in seen:
            continue
        seen.add(p["id"])
        spns = ", ".join(str(s) for s in p["spns"])
        kind = "kNativeConfig" if p["kind"] == "config" else "kNativeSignal"
        ctype = {"f64": "kNativeF64", "i32": "kNativeI32", "bool": "kNativeBool", "uenum32": "kNativeU32",
                 "enum32": "kNativeI32"}[p["ctype"]]
        mask = sum(1 << list(DEVICES).index(d) for d in p["devices"])
        rows.append(f"\t{{0x{p['id']:X}, {kind}, {ctype}, {len(p['spns'])}, 0x{mask:02X}, {{{spns}}}, {p['set_spn']}}}, // {p['name']}")
    return "\n".join([
        f"// Generated by scripts/ctre_properties.py from phoenix6 {version}; don't edit.",
        "// CTRELib's native Phoenix 6 properties (CTREPhoenix.rc): a property's ID is kCTRENativeBase plus the",
        "// SPN of its value; a signal phoenix6 reads from one of several SPNs lists them all.",
        "#pragma once", "", "#include <stdint.h>", "",
        f"static const int32_t kCTRENativeBase = 0x{ID_BASE:X};",
        "enum CTRENativeKind { kNativeConfig, kNativeSignal };",
        "enum CTRENativeType { kNativeF64, kNativeI32, kNativeU32, kNativeBool };",
        "// The models the open VIs name their devices with (\"talon fx (rio)\"); a property's devices mask has bit n",
        "// for kCTREModels[n]",
        "static const char *const kCTREModels[] = {" + ", ".join(f"\"{MODELS[d]}\"" for d in DEVICES) + "};", "",
        "struct CTRENativeProp {", "\tint32_t id;", "\tuint8_t kind;", "\tuint8_t type;", "\tuint8_t count;", "\tuint8_t devices;",
        "\tuint32_t spns[3];", "\tuint32_t setSpn; // a signal a configurator sets (set_position): written with override, or 0", "};", "",
        "// sorted by id", "static const CTRENativeProp kCTRENativeProps[] = {", *rows, "};", ""])


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="exit 1 if the generated files are out of date")
    args = parser.parse_args()
    version, sources = wheel_sources()
    props = properties(sources)
    outputs = {RC: rc_text(props, version), HEADER: header_text(props, version)}
    stale = []
    for path, text in outputs.items():
        current = path.read_bytes().decode("utf-8") if path.exists() else None
        # git stores LF; a Windows checkout (core.autocrlf) has CRLF, so keep the file's line endings
        if current is None or current.replace("\r\n", "\n") != text:
            stale.append(path.relative_to(ROOT))
            if not args.check:
                if current and "\r\n" in current:
                    text = text.replace("\n", "\r\n")
                path.write_bytes(text.encode("utf-8"))
    if args.check and stale:
        for path in stale:
            print(f"::error::{path} is out of date; run python scripts/ctre_properties.py")
        sys.exit(1)
    print(f"{len(props)} properties from phoenix6 {version}" + (f"; wrote {', '.join(map(str, stale))}" if stale and not args.check else ""))


if __name__ == "__main__":
    main()
