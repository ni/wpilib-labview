#!/usr/bin/env python3
"""Check repository rules that CI enforces.

- No native binaries or per-machine LabVIEW files are tracked (natives come from natives.json).
- Each add-on has a valid lvaddoninfo.json whose AddonName matches its folder.
- natives.json pins a sha256 for every artifact zip it lists (platforms, link-only platforms, and
  headers), and for every wheel and notice file, so every download is verified before use.
- WPILib's own libraries use "version": "wpilib", so wpilibVersion alone sets the WPILib release
  that a build (and its version, scripts/version.py) tracks.
- Every platform in natives.json has an archive name in scripts/package.py.
- The property node classes (.rc/.rch in resource/objmgr) are consistent: one .rch per generic type,
  every parent class defined, no property twice along a class and its parents (LabVIEW would list it
  twice, not override it), and every property outside the .rch's add-on names its own library.
"""

import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from package import ASSETS  # noqa: E402

FORBIDDEN = re.compile(r"\.(so|dll|dylib|exe|lib|pdb)$|\.so\.\d|\.(aliases|lvlps|lvprojstate)$|\.UserState/", re.I)
WPILIB_GROUP = re.compile(r"org\.wpilib\.")
OWN_VERSIONS = {"org.wpilib.mrclib"}  # WPILib projects versioned apart from the WPILib release


def objmgr_errors():
    """The problems in the add-ons' property node classes (resource/objmgr/*.rc and *.rch)."""
    errors, rch, classes = [], {}, {}
    for path in sorted(ROOT.glob("lvaddons/*/1/resource/objmgr/*.rch")):
        generic = re.search(r"^genericType:\s*(\S+)", path.read_text(encoding="utf-8"), re.M)
        if generic:
            if generic[1] in rch:
                errors.append(f"{path.relative_to(ROOT)}: generic type {generic[1]} is also defined in {rch[generic[1]]}")
            rch[generic[1]] = path.relative_to(ROOT)
    for path in sorted(ROOT.glob("lvaddons/*/1/resource/objmgr/*.rc")):
        label, addon = path.relative_to(ROOT), path.parts[len(ROOT.parts) + 1]
        current = None
        for block in re.split(r"(?m)^\s*(?=(?:class|attribute):)", path.read_text(encoding="utf-8")):
            if block.startswith("class:"):
                name = block.split()[1]
                generic = re.search(r"^genericType:\s*(\S+)", block, re.M)
                parents = re.search(r"^super:\s*(.+)$", block, re.M)
                current = classes.setdefault(name, {"generic": generic and generic[1], "parents": set(), "attributes": [], "rc": label})
                current["parents"] |= {p.strip() for p in parents[1].split(",")} if parents else set()
                if current["generic"] not in rch:
                    errors.append(f"{label}: class {name}'s generic type {current['generic']} has no .rch")
            elif block.startswith("attribute:") and current is not None:
                long_name = re.search(r'"([^"]*)"', block)[1]
                help_line = [line for line in block.strip().splitlines() if line.strip()][-1]
                own_library = len(re.sub(r'"[^"]*"', "", help_line).split()) >= 2
                if not own_library and rch.get(current["generic"]) and rch[current["generic"]].parts[1] != addon:
                    errors.append(f"{label}: {long_name} needs its own library and functions: the generic type's "
                                  f"are in another add-on ({rch[current['generic']]})")
                if not long_name.endswith(":-"):  # a palette separator, which REV's classes repeat
                    current["attributes"].append(long_name)
                current["rc"] = label  # forward declarations of a class are in other .rc files

    def chain(name, seen=()):
        if name in seen:
            return []
        own = classes[name]
        return own["attributes"] + [a for p in sorted(own["parents"]) if p in classes for a in chain(p, seen + (name,))]

    for name, own in classes.items():
        for parent in own["parents"] - set(classes):
            errors.append(f"{own['rc']}: class {name}'s parent {parent} isn't defined")
        names = chain(name)
        twice = sorted({a for a in names if names.count(a) > 1})
        if twice:
            errors.append(f"{own['rc']}: class {name} has {', '.join(twice)} more than once (itself or its parents)")
    return errors


def main():
    errors = []
    tracked = subprocess.check_output(["git", "-C", str(ROOT), "ls-files", "-z"]).decode("utf-8").split("\0")
    for path in filter(None, tracked):
        if FORBIDDEN.search(path):
            errors.append(f"{path}: native binaries and per-machine LabVIEW files must not be committed")

    addons = sorted(p for p in (ROOT / "lvaddons").iterdir() if p.is_dir())
    if not addons:
        errors.append("lvaddons/ has no add-ons")
    for addon in addons:
        info = addon / "1" / "lvaddoninfo.json"
        try:
            data = json.loads(info.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            errors.append(f"{info.relative_to(ROOT)}: {e}")
            continue
        if data.get("AddonName") != addon.name:
            errors.append(f"{info.relative_to(ROOT)}: AddonName {data.get('AddonName')!r} isn't {addon.name!r}")
        for key in ("ApiVersion", "MinimumSupportedLVVersion"):
            if not data.get(key):
                errors.append(f"{info.relative_to(ROOT)}: missing {key}")

    manifest = json.loads((ROOT / "natives.json").read_text(encoding="utf-8"))
    if not re.fullmatch(r"\d{4}\.\d+(\.\d+)?(-[0-9A-Za-z.-]+)?", manifest.get("wpilibVersion", "")):
        errors.append(f"natives.json: wpilibVersion {manifest.get('wpilibVersion')!r} isn't a WPILib version")
    for platform in manifest["platforms"]:
        if platform not in ASSETS:
            errors.append(f"natives.json: platform {platform!r} has no archive name in scripts/package.py")
    names = {a.name for a in addons}
    for art in manifest["artifacts"]:
        label = f"natives.json {art['name']}"
        if WPILIB_GROUP.match(art["group"]) and art["group"] not in OWN_VERSIONS and art["version"] != "wpilib":
            errors.append(f"{label}: WPILib libraries use \"version\": \"wpilib\" (natives.json's wpilibVersion)")
        if art["addon"] not in names:
            errors.append(f"{label}: add-on {art['addon']!r} doesn't exist")
        if art["repository"] not in manifest["repositories"]:
            errors.append(f"{label}: unknown repository {art['repository']!r}")
        platforms = art["platforms"] + art.get("link_platforms", [])
        for platform in platforms:
            if platform not in manifest["platforms"]:
                errors.append(f"{label}: unknown platform {platform!r}")
        pinned = platforms + (["headers"] if art.get("headers") else [])
        for classifier in pinned:
            if not re.fullmatch(r"[0-9a-f]{64}", art["sha256"].get(classifier, "")):
                errors.append(f"{label}: no sha256 for {classifier}")
        extra = set(art["sha256"]) - set(pinned)
        if extra:
            errors.append(f"{label}: sha256 for unlisted classifier(s) {sorted(extra)}")
    for wheel in manifest.get("wheels", []):
        label = f"natives.json wheel {wheel['name']}"
        if wheel["addon"] not in names:
            errors.append(f"{label}: add-on {wheel['addon']!r} doesn't exist")
        for platform in list(wheel["files"]) + list(wheel.get("platform_libraries", {})):
            if platform not in manifest["platforms"]:
                errors.append(f"{label}: unknown platform {platform!r}")
        pinned = [(p, f) for p, f in wheel["files"].items()] + list(wheel.get("notices", {}).items())
        for what, entry in pinned:
            if not entry.get("url", "").startswith("https://"):
                errors.append(f"{label} {what}: the url must be https")
            if not re.fullmatch(r"[0-9a-f]{64}", entry.get("sha256", "")):
                errors.append(f"{label} {what}: no sha256")
    errors += objmgr_errors()

    for e in errors:
        print(f"::error::{e}")
    if errors:
        sys.exit(1)
    print(f"OK: {len(addons)} add-ons, {len(manifest['artifacts'])} pinned native artifacts, "
          f"{len(manifest.get('wheels', []))} pinned wheels")


if __name__ == "__main__":
    main()
