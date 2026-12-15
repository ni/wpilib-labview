#!/usr/bin/env python3
"""List CTRELib's getter VIs and the devices each one reads a signal of, for the LabVIEW tests.

    python scripts/ctre_test_getters.py           write tests/CTRELib/getters.csv
    python scripts/ctre_test_getters.py --check   exit 1 if it's out of date

tests/CTRELib/helpers/Test Getters.vi calls every getter of a device from getters.csv, so a getter
added to or removed from CTRELib, or a Phoenix 6 release that moves a signal to other devices, only
needs this run again. A getter belongs to a device when phoenix6/hardware/core/core_<device>.py in
the pinned phoenix6 wheel (natives.json) reads every signal (SPN) the getter reads. Reads the VIs
with lvkit (pip install lvkit).
"""

import argparse
import csv
import io
import os
import re
import sys

import ctre_spns
import fetch_natives as fn

GETTERS = fn.ROOT / "lvaddons" / "CTRELib" / "1" / "vi.lib" / "CTRELibDriver" / "VIs" / "getters"
LIST = fn.ROOT / "tests" / "CTRELib" / "getters.csv"
# A Talon's differential and averaged signals report CTRE's RX timeout until a differential
# mechanism is configured, which the tests don't
RX_TIMEOUT = -1003
NEEDS_DIFFERENTIAL = re.compile(r"Diff|AvgPosAndVel")


def device_spns(sources, spns):
    """Device (talon_fx, cancoder, ...) -> the SPNs its phoenix6 class reads."""
    devices = {}
    for name, text in sources.items():
        if m := re.fullmatch(r"phoenix6/hardware/core/core_(\w+)\.py", name):
            devices[m[1]] = {spns[s] for s in re.findall(r"SpnValue\.(\w+)", text) if s in spns}
    return devices


def getter_spns(vi):
    """The SPNs a getter VI reads: its constants labelled spn_value."""
    from lvkit.graph import InMemoryVIGraph
    from lvkit.graph.loading import LoadMode

    graph = InMemoryVIGraph()
    key = graph.load_vi(vi, mode=LoadMode.NONE)
    return [int(node.value) for node in graph.iter_nodes(key)
            if getattr(node, "label", None) == "spn_value" and str(getattr(node, "value", "")).lstrip("-").isdigit()]


def listing(devices):
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(["getter", "devices", "allowed error"])
    for vi in sorted(GETTERS.glob("*.vi"), key=lambda p: p.name.lower()):
        spns = getter_spns(vi)
        owners = sorted(d for d, read in devices.items() if spns and all(s in read for s in spns))
        allowed = RX_TIMEOUT if owners and NEEDS_DIFFERENTIAL.search(vi.stem) else ""
        writer.writerow([vi.stem, " ".join(owners), allowed])
    return out.getvalue()


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--check", action="store_true", help="only check that getters.csv is current")
    args = parser.parse_args()

    os.environ.setdefault("LVKIT_CACHE_DIR", str(fn.ROOT / "build" / "lvkit-cache"))
    version, sources = ctre_spns.wheel_sources()
    text = listing(device_spns(sources, ctre_spns.spn_values(sources)))
    rel = LIST.relative_to(fn.ROOT).as_posix()
    if LIST.exists() and LIST.read_text(encoding="utf-8") == text:
        return
    if args.check:
        print(f"{rel} is out of date with CTRELib's getters and phoenix6 {version}; run scripts/ctre_test_getters.py")
        sys.exit(1)
    LIST.write_text(text, encoding="utf-8", newline="\n")
    print(f"updated {rel}")


if __name__ == "__main__":
    main()
