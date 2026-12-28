#!/usr/bin/env python3
"""Build the VI review of a pull request: before and after views of its VIs and controls, made by lvkit
(https://github.com/pragmatest-dev/lvkit) without LabVIEW, for reviewers to look at in a browser.
.github/workflows/vi-review-publish.yml publishes it to GitHub Pages.

    python3 scripts/vi_review.py changes --base REV --head REV
        Lists the LabVIEW files changed from REV to REV, as Markdown.

    python3 scripts/vi_review.py report --pr N --base SHA --head SHA --base-tree DIR --head-tree DIR --out DIR
                                        [--commits [--reuse DIR]]
        Runs lvkit (installed in this Python) on each changed VI and control: a diff of one that changed, a
        view of one that was added, and its front panels when lvkit can't draw its diagram (a global VI). The
        trees are checkouts of the two commits. DIR gets report.json and the views, views/<id>.lvkit.gz
        (or views/<id>-before.lvkit.gz and -after for front panels). With --commits, it also reviews each
        commit against its parent into DIR/commits/<sha>/, copying the ones in --reuse made the same way.

    python3 scripts/vi_review.py previous --pr N --out DIR
        In GitHub Actions, downloads into DIR the pull request's last review by this workflow, if any.

    python3 scripts/vi_review.py site --reports DIR --out DIR [--repo OWNER/NAME] [--require PR/SHA]
        Builds the site from the reports in DIR's folders: a page for each report (the latest few of each
        pull request) and each of their commits' reviews, an index of them, and a viewer page for each view.
        With gh, it names the pull requests. With --require, it fails unless the site has that review.

    python3 scripts/vi_review.py collect --out DIR
        In GitHub Actions, downloads into DIR the reports of other runs of this workflow that the site keeps.

    python3 scripts/vi_review.py comment --report DIR --url URL [--line]
        Prints the pull request comment for a report published at URL (--line: a one-line summary).

lvkit's pages hold text from the VIs, which a pull request controls, and lvkit doesn't escape all of it. So
the site never serves them as pages: each is stored gzipped, and its viewer page shows it in a sandboxed
frame, an origin of its own that can't reach the site.
"""

import argparse
import ast
import concurrent.futures
import gzip
import hashlib
import html
import io
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "scripts" / "vi-review-site"

VIEWED = {".vi", ".vim", ".vit", ".ctl"}  # what lvkit diffs and renders
LABVIEW = VIEWED | {".ctt", ".lvclass", ".lvlib", ".lvproj", ".xctl", ".xnode", ".lvsc", ".mnu", ".rch", ".llb"}
KEEP_PER_PR = 3                  # reports kept for each pull request, its latest commits
MAX_COMMITS = 50                 # a pull request's commits reviewed one by one; later ones are only listed
SITE_LIMIT = 900 * 1024 * 1024   # a GitHub Pages site can't be over 1 GB
CHANGE_LINES = 200               # changes listed for one file; its view shows all of them
SHA = re.compile(r"[0-9a-f]{40}")
VIEW_ID = re.compile(r"[0-9a-f]{16}")
SYMBOLS = {"added": "+", "removed": "-", "modified": "~"}
# What LabVIEW recorded about a VI when it last saved it. It checks again when it loads the VI, where its
# subVIs and libraries may be different, so the review only reports these, never calls a VI broken.
SAVED_STATE = {"bad_node": "a broken node", "bad_compile": "a compile error", "broken_poly": "a broken polymorphic VI",
               "bad_subvi": "a broken subVI", "bad_subvi_link": "a missing subVI"}
SAVED_NOTE = re.compile(r"(no longer )?saved with [a-zA-Z ,]+")
# lvkit puts each VI's saved state on its picture: the before one's first in a diff
HEALTH = re.compile(rb"data-lv-health='(\{[^']*\})'")
FINDINGS = 20                    # findings kept for one file
# The rules for LabVIEW files the review checks (CONTRIBUTING.md, "Saving LabVIEW files"), as the comment says them
RULES = {"absolute": "Link other files by absolute path or outside the repository",
         "version": "Saved in a newer LabVIEW than .lvversion asks for",
         "compiled": "Keep their compiled code",
         "callers": "Changed the connector pane of a subVI other VIs call"}

# A path in a LabVIEW file's link tables (which aren't compressed): "PTH0", its length, a 16-bit type
# (0 absolute, 1 relative), a 16-bit count and each component as a Pascal string
PATH_RECORD = b"PTH0"

# Appended to each lvkit page: tells the viewer page which change is selected (lvkit keeps its index in
# `sel`), so the viewer page can link to it
TRACK_SELECTION = (b'\n<script>(function(){var last=null;setInterval(function(){try{'
                   b'if(typeof sel==="number"&&sel!==last){last=sel;parent.postMessage({lvkitChange:sel+1},"*");}'
                   b'}catch(e){}},250);})();</script>\n')


@dataclass
class Change:
    change: str    # added, modified, renamed or deleted
    path: str      # the file's path after the change (before, when deleted)
    old_path: str  # its path before the change
    symlink: bool


def git(*args):
    return subprocess.check_output(["git", "-C", str(ROOT), "-c", "core.quotePath=false", *args])


def changed_files(base, head):
    """The LabVIEW files changed from base to head."""
    fields = git("diff", "--raw", "-z", "-M", "--no-ext-diff", base, head).decode("utf-8", "replace").split("\0")
    changes = []
    i = 0
    while i < len(fields) and fields[i].startswith(":"):
        old_mode, new_mode, _, _, status = fields[i][1:].split()
        if status[0] in "RC":
            old, new = fields[i + 1], fields[i + 2]
            i += 3
        else:
            old = new = fields[i + 1]
            i += 2
        change = {"A": "added", "C": "added", "D": "deleted", "R": "renamed"}.get(status[0], "modified")
        if Path(new).suffix.lower() in LABVIEW:
            changes.append(Change(change, new, old, "120000" in (old_mode, new_mode)))
    return sorted(changes, key=lambda c: c.path.lower())


def code(text):
    """text as a Markdown code span, in a table cell too."""
    text = re.sub(r"[\x00-\x1f`]", " ", text).replace("|", "\\|")
    return f"`{text}`"


def cmd_changes(args):
    changes = changed_files(args.base, args.head)
    if not changes:
        print("No LabVIEW files changed.")
        return
    print(f"### {len(changes)} LabVIEW files changed\n")
    print("VI Review Publish publishes before and after views of the VIs and controls and links them from the "
          "pull request.\n")
    for c in changes[:1000]:
        print(f"- {c.change}: {code(c.path)}")
    if len(changes) > 1000:
        print(f"- and {len(changes) - 1000} more")


class Lvkit:
    """Runs lvkit, each thread with a cache of its own."""

    def __init__(self, base_tree, head_tree):
        self.base_tree, self.head_tree = base_tree, head_tree
        self.local = threading.local()
        self.lock = threading.Lock()
        self.head_links = None
        self.caches = Path(tempfile.mkdtemp(prefix="lvkit-"))
        # Each add-on's vi.lib is a vi.lib to its VIs; the head's first, then the base's for what it removed
        self.libraries = ["--no-auto-vilib"]
        for tree in (head_tree, base_tree):
            for vilib in sorted(tree.glob("lvaddons/*/1/vi.lib")):
                self.libraries += ["--vilib", str(vilib)]

    def __call__(self, *args):
        if not hasattr(self.local, "cache"):
            self.local.cache = Path(tempfile.mkdtemp(dir=self.caches))
        env = dict(os.environ, LVKIT_CACHE_DIR=str(self.local.cache))
        try:
            run = subprocess.run([sys.executable, "-m", "lvkit", *map(str, args), *self.libraries], env=env,
                                 capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600)
        except subprocess.TimeoutExpired:
            return 1, "lvkit took more than 10 minutes"
        problem = lvkit_message(run.stderr)
        for tree, name in ((self.head_tree, "head"), (self.base_tree, "base")):
            problem = problem.replace(str(tree) + os.sep, f"{name}/").replace(str(tree), name)
        return run.returncode, problem

    def callers_of(self, path):
        """The head's VIs whose link tables record a path to path (relative to them, or under an add-on's
        vi.lib or resource folder): its callers, not other VIs of the same name."""
        with self.lock:
            if self.head_links is None:
                tree = self.head_tree
                roots = {"<vilib>": sorted(p.relative_to(tree).as_posix() for p in tree.glob("lvaddons/*/1/vi.lib")),
                         "<resource>": sorted(p.relative_to(tree).as_posix()
                                              for p in tree.glob("lvaddons/*/1/resource"))}
                self.head_links = []
                for f in sorted(tree.rglob("*")):
                    if f.suffix.lower() in (".vi", ".vim", ".vit") and f.is_file() and not f.is_symlink():
                        rel = f.relative_to(tree).as_posix()
                        targets = {t.lower() for absolute, parts in link_paths(f.read_bytes())
                                   for t in resolve_link(absolute, parts, rel, roots)}
                        self.head_links.append((rel, targets))
        return [rel for rel, targets in self.head_links if rel != path and path.lower() in targets]


def lvkit_message(stderr):
    """lvkit's last warning without the file it's about (the review names it), else its last line."""
    lines = [line.strip() for line in stderr.splitlines() if line.strip()]
    for line in reversed(lines):
        if line.startswith("warning: "):
            parts = line[len("warning: "):].split(": ")  # <file>: <stage>: <message>
            return ": ".join(parts[2:] if len(parts) > 2 else parts[-1:])[:300]
    return lines[-1][:300] if lines else ""


# Facts of a change that are only about how the panel looks, by the word that sums them up
LOOK = {"moved": re.compile(r"moved \(-?\d+, -?\d+\) → \(-?\d+, -?\d+\)"),
        "resized": re.compile(r"resized \(-?\d+, -?\d+\) → \(-?\d+, -?\d+\)"),
        "recoloured": re.compile(r".+ colour (default|#[0-9A-Fa-f]{6}) → (default|#[0-9A-Fa-f]{6})"),
        "reshaped": re.compile(r"shape changed")}


def split_detail(detail):
    """A change's facts that matter, and the words for the ones only about how it looks."""
    facts, look = [], []
    for fact in detail.split("; ") if detail else []:
        word = fact if fact in LOOK else next((w for w, pattern in LOOK.items() if pattern.fullmatch(fact)), None)
        if word is None:
            facts.append(fact)
        elif word not in look:
            look.append(word)
    return facts, look


def compact(detail):
    """A change's detail with its facts about how it looks said in a word each ("moved", "recoloured"), and a
    changed value or type said as the parts that changed."""
    facts, look = split_detail(" ".join(detail.split()))
    return "; ".join([part for fact in facts for part in value_changes(fact)] + look)


def shorten(text, limit):
    return text if len(text) <= limit else text[:limit - 1] + "…"


def value_changes(fact, limit=6):
    """The parts of a changed value or type that changed ("Mode: 2 → 0", "items added: Auto"), when lvkit
    wrote out a whole cluster, array, enum or cluster type; else the fact, shortened."""
    parts = fact.split(" → ")
    if len(parts) != 2:
        return [shorten(fact, 300)]
    prefix = "default " if all(p.startswith("default ") for p in parts) else ""
    a, b = (p[len(prefix):] for p in parts)
    if a == b:  # lvkit reports a constant whose type changed, its value the same
        return [f"{prefix}same value, different type"]
    old, new = literal(a), literal(b)
    if isinstance(old, (dict, list, tuple)) and isinstance(new, (dict, list, tuple)):
        changed = list(leaf_changes(old, new, ""))
        if not changed:  # equal once read, like 1 and 1.0
            return [f"{prefix}same value, different type"]
    elif (members_a := type_members(a)) and (members_b := type_members(b)):
        changed = member_changes(members_a, members_b)
    else:
        unread = " (lvkit can't read it)" if "?" in (a, b) else ""
        return [f"{prefix}{shorten(a, 80)} → {shorten(b, 80)}{unread}"]
    more = [f"and {len(changed) - limit} more"] if len(changed) > limit else []
    return [prefix + c for c in changed[:limit]] + more


def literal(text):
    """A value lvkit wrote as a Python literal, else None."""
    try:
        return ast.literal_eval(text)
    except (ValueError, SyntaxError, MemoryError, RecursionError):
        return None


def type_members(text):
    """A type lvkit wrote as name{member, member} (a cluster or enum): its name and members, else None."""
    m = re.fullmatch(r"([^{}]*)\{(.*)\}", text)
    if not m:
        return None
    members, depth, current = [], 0, ""
    for ch in m[2]:
        if ch == "," and depth == 0:
            members.append(current.strip())
            current = ""
            continue
        depth += (ch == "{") - (ch == "}")
        current += ch
    return m[1], [*members, current.strip()]


def member_changes(a, b):
    (name_a, members_a), (name_b, members_b) = a, b
    changed = [f"{shorten(name_a, 60)} → {shorten(name_b, 60)}"] if name_a != name_b else []
    added = [m for m in members_b if m not in members_a]
    removed = [m for m in members_a if m not in members_b]
    if added:
        changed.append("added " + ", ".join(shorten(m, 60) for m in added))
    if removed:
        changed.append("removed " + ", ".join(shorten(m, 60) for m in removed))
    if not added and not removed and members_a != members_b:
        changed.append("reordered")
    return changed or ["same members, different type"]


def leaf_changes(old, new, path):
    def short(value):
        shown = str(value if isinstance(value, (int, float)) else repr(value)).replace("\\n", " ")
        return shorten(" ".join(shown.split()), 60)

    if isinstance(old, dict) and isinstance(new, dict):
        for key in [*old, *(k for k in new if k not in old)]:
            at = f"{path}.{key}" if path else str(key)
            if key not in new:
                yield f"{at} removed"
            elif key not in old:
                yield f"{at} added: {short(new[key])}"
            else:
                yield from leaf_changes(old[key], new[key], at)
    elif isinstance(old, (list, tuple)) and isinstance(new, (list, tuple)) and len(old) == len(new):
        for i, (a, b) in enumerate(zip(old, new)):
            yield from leaf_changes(a, b, f"{path}[{i}]")
    elif old != new:
        yield f"{path or 'value'}: {short(old)} → {short(new)}"


def appearance_only(line):
    """Whether a change line ([symbol, kind, label, detail]) is only about how the panel looks."""
    symbol, kind, _, detail = line
    if kind == "decoration":
        return True
    facts, look = split_detail(detail)
    return symbol == "~" and not facts and bool(look)


def view_id(path):
    return hashlib.sha256(path.encode("utf-8")).hexdigest()[:16]


def saved_state(view, added):
    """A note on the errors LabVIEW recorded when it saved the VI, if any, and how they changed."""
    states = []
    for m in HEALTH.finditer(view):
        try:
            flags = json.loads(m.group(1))
        except ValueError:
            flags = {}
        states.append([text for flag, text in SAVED_STATE.items() if flags.get(flag) is True])
    if added:
        before, after = [], (states or [[]])[0]
    else:
        before, after = (states + [[], []])[:2]
    if after:
        return f"saved with {', '.join(after)}" + (", as before" if after == before else "")
    return f"no longer saved with {', '.join(before)}" if before else ""


def new_entry(c, result, problem=""):
    return {"path": c.path, "old_path": c.old_path, "change": c.change, "view": None, "frames": [],
            "result": result, "health": "", "partial": False, "counts": {"diagram": 0, "panel": 0, "vi": 0, "look": 0},
            "changes": [], "problem": problem, "findings": []}


def rsrc_blocks(data):
    """A LabVIEW file's resources: each block's name (LVSR, LIvi, ...) and the data of its sections. The
    file starts with a header naming where the block list and the data are; each block in the list names
    its sections, each section where its data is (a length, then the bytes). Raises ValueError for a file
    that isn't one."""
    try:
        if data[:6] != b"RSRC\r\n":
            raise ValueError("not a LabVIEW resource file")
        info, _, start, _ = struct.unpack_from(">IIII", data, 16)
        # After a copy of the header: the block list's offset, from info
        listing = info + struct.unpack_from(">I", data, info + 32 + 12)[0]
        blocks = {}
        for i in range(struct.unpack_from(">I", data, listing)[0] + 1):
            name, count, offset = struct.unpack_from(">4sII", data, listing + 4 + 12 * i)
            sections = []
            for j in range(count + 1):
                where = start + struct.unpack_from(">I", data, listing + offset + 20 * j + 12)[0]
                size = struct.unpack_from(">I", data, where)[0]
                sections.append(data[where + 4:where + 4 + size])
            blocks[name.decode("latin-1")] = sections
        return blocks
    except struct.error as e:
        raise ValueError(f"a damaged LabVIEW resource file ({e})") from None


def saved_with(data):
    """The LabVIEW version a VI or control was saved in, (major, minor), and whether it separates its
    compiled code: from LVSR, whose first word is the version (0x23008000 is 23.0) and whose third
    holds SourceOnly (bit 10)."""
    lvsr = rsrc_blocks(data)["LVSR"][0]
    version, _, flags = struct.unpack_from(">III", lvsr)
    return (int(f"{version >> 24:x}"), (version >> 20) & 0xF), bool(flags & 0x400)


def link_paths(data):
    """The paths a LabVIEW file's link tables (LIvi, LIfp, LIbd: its subVIs, typedefs, libraries) record:
    (absolute?, components) for each. Paths elsewhere in the file (path constants and defaults) aren't
    links."""
    try:
        blocks = rsrc_blocks(data)
    except ValueError:
        return []
    paths = []
    for table in [s for name in ("LIvi", "LIfp", "LIbd") for s in blocks.get(name, [])]:
        for m in re.finditer(re.escape(PATH_RECORD), table):
            start = m.end() + 4
            length = int.from_bytes(table[m.end():start], "big")
            body = table[start:start + length]
            if length < 4 or len(body) != length:
                continue
            kind, count = int.from_bytes(body[:2], "big"), int.from_bytes(body[2:4], "big")
            parts, i = [], 4
            while len(parts) < count and i < length and i + 1 + body[i] <= length:
                parts.append(body[i + 1:i + 1 + body[i]].decode("latin-1"))
                i += 1 + body[i]
            if i == length and len(parts) == count:
                paths.append((kind == 0, parts))
    return paths


def resolve_link(absolute, parts, caller, roots):
    """The repository paths a link recorded in caller can name: under each add-on's folder for a symbolic
    one (<vilib>: roots["<vilib>"]), else from caller, each leading empty component a level up (the first
    one to caller's folder). None for an absolute path, a symbolic folder the repository doesn't have, or a
    relative path that leaves the repository."""
    if not parts:
        return []
    if parts[0].startswith("<"):
        return ["/".join([root, *parts[1:]]) for root in roots.get(parts[0], [])]
    if absolute:
        return []
    folder, ups = caller.split("/"), leading_ups(parts)
    if ups > len(folder):
        return []
    return ["/".join(folder[:len(folder) - ups] + parts[ups:])]


def leading_ups(parts):
    """How many levels up a relative link goes before naming folders: its leading empty components."""
    ups = 0
    while ups < len(parts) and parts[ups] == "":
        ups += 1
    return ups


def links_elsewhere(path, rel):
    """What path (rel in the repository) links to by an absolute path, rather than through a symbolic folder
    (<vilib>, ...), or by a relative one that leaves the repository, as LabVIEW writes it (/ on Linux is a
    first component "host"; .. for each level up)."""
    found = []
    for absolute, parts in link_paths(path.read_bytes()):
        if not parts or parts[0].startswith("<"):
            continue
        if absolute:
            shown = "/" + "/".join(parts[1:]) if parts[0] == "host" else "/".join(parts)
        elif leading_ups(parts) > len(rel.split("/")):
            shown = "/".join(".." if p == "" else p for p in parts)
        else:
            continue
        if shown not in found:
            found.append(shown)
    return found


def requested_version(path, tree):
    """The LabVIEW version the .lvversion file nearest path (up to tree) asks for, and that file."""
    for folder in path.parents:
        wanted = folder / ".lvversion"
        if wanted.is_file():
            return wanted.read_text(encoding="utf-8", errors="replace").strip(), wanted.relative_to(tree).as_posix()
        if folder == tree:
            break
    return None


def version_key(version):
    return tuple(int(n) for n in re.findall(r"\d+", version)[:2])


def findings(c, lvkit, changes):
    """What the file, as the pull request leaves it, does against the repository's rules for LabVIEW files
    (CONTRIBUTING.md): [rule, sentence] for each rule it breaks (RULES)."""
    after = lvkit.head_tree / c.path
    notes = []
    links = links_elsewhere(after, c.path)
    if links:
        notes.append(["absolute", f"links {len(links)} file{'s' if len(links) > 1 else ''} by absolute path or "
                                  f"outside the repository ({links[0]}{', ...' if len(links) > 1 else ''}), which "
                                  f"other machines don't have: save it where LabVIEW loads the add-on from, so it "
                                  f"links them through <vilib>"])
    try:
        version, separate = saved_with(after.read_bytes())
    except (ValueError, KeyError, IndexError, struct.error):
        version, separate = None, None
    wanted = requested_version(after, lvkit.head_tree)
    if version and wanted and version > version_key(wanted[0]):
        notes.append(["version", f"saved in LabVIEW {version[0]}.{version[1]}, newer than the "
                                 f"{wanted[0]} {wanted[1]} asks for"])
    if separate is False:
        notes.append(["compiled", "keeps its compiled code: separate it from the source (VI Properties » General) "
                                  "so LabVIEW saves it in the version .lvversion asks for"])
    if c.change != "added" and any(ch.get("kind") == "connector_pane" for ch in changes):
        callers = lvkit.callers_of(c.path)
        if callers:
            listed = ", ".join(Path(p).name for p in callers[:3]) + (", ..." if len(callers) > 3 else "")
            notes.append(["callers", f"its connector pane changed, and {len(callers)} "
                                     f"VI{'s call' if len(callers) > 1 else ' calls'} it ({listed}): check they "
                                     f"still wire it as meant"])
    return notes


def review_file(c, lvkit, work, views):
    """The report entry for a changed file, writing its view to views/."""
    entry = new_entry(c, c.change)
    if c.symlink:
        entry["result"], entry["problem"] = "not shown", "A symbolic link"
        return entry
    if Path(c.path).suffix.lower() not in VIEWED:
        entry["result"], entry["problem"] = "not shown", "lvkit doesn't show this kind of file"
        return entry
    if c.change == "deleted":
        return entry

    vid = view_id(c.path)
    page = work / f"{vid}.html"
    after = lvkit.head_tree / c.path
    additions = TRACK_SELECTION
    changes = []
    if c.change == "added":
        status, problem = lvkit("render", after, "--format", "html", "-o", page)
    else:
        before = lvkit.base_tree / c.old_path
        changes_json = work / f"{vid}.json"
        status, problem = lvkit("diff", before, after, "--format", "json", "-o", changes_json)
        if status in (0, 3) and changes_json.is_file():
            changes = json.loads(changes_json.read_text(encoding="utf-8"))["changes"]
            additions += concise_list(changes)
            lines = [[SYMBOLS.get(ch.get("change"), "~"), str(ch.get("kind", "")).replace("_", " "),
                      " ".join(str(ch.get("label") or "").split()), compact(str(ch.get("detail") or ""))]
                     for ch in changes]
            for ch, line in zip(changes, lines):
                if appearance_only(line):
                    entry["counts"]["look"] += 1
                elif ch.get("kind") in ("property", "connector_pane"):
                    entry["counts"]["vi"] += 1
                else:
                    entry["counts"]["diagram" if "block-diagram" in (ch.get("pictures") or []) else "panel"] += 1
            # The changes that matter first, so they're the ones kept
            entry["changes"] = sorted(lines, key=appearance_only)[:CHANGE_LINES]
            look = entry["counts"]["look"]
            entry["result"] = ("no differences found" if not changes else
                               "appearance only" if look == len(changes) else "changed")
            status, problem = lvkit("diff", before, after, "--format", "html", "-o", page)
    entry["findings"] = findings(c, lvkit, changes)
    if status not in (0, 3) or not page.is_file():
        if entry["result"] in ("changed", "appearance only", "no differences found", "added"):
            # lvkit read the VI but couldn't draw its diagram (a global VI has none): show its front panels
            sides = [("after", after)] if c.change == "added" else [("before", before), ("after", after)]
            return panels_view(entry, sides, lvkit, work, views, vid)
        entry["result"], entry["problem"] = "failed", problem or f"lvkit exited with {status}"
        return entry
    entry["partial"] = status == 3
    view = page.read_bytes()
    entry["health"] = saved_state(view, c.change == "added")
    (views / f"{vid}.lvkit.gz").write_bytes(gzip.compress(view + additions, 9, mtime=0))
    entry["view"] = vid
    return entry


def concise_list(changes):
    """Appended to lvkit's diff page: its change list shows each change's detail as the review says it
    (compact), wrapped, where lvkit cuts it to 32 characters; hovering still shows lvkit's. lvkit's page
    keeps its changes in CHANGES and numbers each row with its index (data-i)."""
    details = {}
    for ch in changes:
        if ch.get("detail"):
            details.setdefault(f"{ch.get('kind')}|{ch.get('change')}|{ch.get('uid')}", compact(str(ch["detail"])))
    data = json.dumps(details).replace("<", "\\u003c")  # can't end the script
    return ("<style>#list:not(.tree) .detail{white-space:normal;overflow:visible;text-overflow:clip}</style>\n"
            "<script>(function(){var D=" + data + ";\n"
            "function fix(){var list=document.getElementById('list');if(!list||typeof CHANGES==='undefined')return;"
            "list.querySelectorAll('.item[data-i]').forEach(function(el){"
            "var c=CHANGES[+el.dataset.i],d=el.querySelector('.detail');"
            "if(!c||!d||d.dataset.review)return;d.dataset.review='1';"
            "var t=D[c.kind+'|'+c.change+'|'+c.uid];"
            "d.textContent=t!==undefined&&c.detail&&d.title.indexOf(c.detail)>=0?"
            "d.title.replace(c.detail,function(){return t;}):d.title;});}\n"
            "fix();var l=document.getElementById('list');"
            "if(l)new MutationObserver(fix).observe(l,{childList:true,subtree:true});})();</script>\n").encode()


def panels_view(entry, sides, lvkit, work, views, vid):
    """The entry of a VI whose diagram lvkit can't draw, with a view of its front panels, a frame for each
    side (views/<id>-before.lvkit.gz and -after), when lvkit can draw those."""
    drawn = []
    for side, path in sides:
        page = work / f"{vid}-{side}.html"
        status, _ = lvkit("render", path, "--view", "front-panel", "--format", "html", "-o", page)
        if status in (0, 3) and page.is_file():
            drawn.append((side, page.read_bytes()))
    if not drawn:
        if entry["result"] == "added":
            entry["result"] = "failed"
        entry["problem"] = "lvkit couldn't draw it, so it has no view"
        return entry
    for side, view in drawn:
        (views / f"{vid}-{side}.lvkit.gz").write_bytes(gzip.compress(view, 9, mtime=0))
    sides_drawn = [side for side, _ in drawn]
    # The saved state is what the after side says (compared with the before side's, when there's one)
    entry["health"] = (saved_state(b"".join(view for _, view in drawn), sides_drawn == ["after"])
                       if "after" in sides_drawn else "")
    entry["view"], entry["frames"] = vid, [side for side, _ in drawn]
    return entry


def make_report(pr, base, head, base_tree, head_tree, out, max_views, workers, kind="pr", subject=""):
    """Reviews the LabVIEW files changed from base to head into out (report.json and views/)."""
    views = out / "views"
    views.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="vi-review-"))
    lvkit = Lvkit(Path(base_tree).resolve(), Path(head_tree).resolve())
    changes = changed_files(base, head)
    viewable = [c for c in changes if c.change != "deleted" and Path(c.path).suffix.lower() in VIEWED]
    skipped = {c.path for c in viewable[max_views:]}

    def review(c):
        if c.path in skipped:
            return new_entry(c, "not shown", f"Only the first {max_views} VIs and controls are shown")
        return review_file(c, lvkit, work, views)

    files = []
    with concurrent.futures.ThreadPoolExecutor(workers) as pool:
        for n, entry in enumerate(pool.map(review, changes), 1):
            health_note = f" ({entry['health']})" if entry["health"] else ""
            print(f"[{n}/{len(changes)}] {entry['path']}: {entry['result']}{health_note}", flush=True)
            files.append(entry)
    report = {"format": 1, "kind": kind, "pr": pr, "base": base, "head": head, "subject": subject,
              "lvkit": lvkit_version(), "generator": generator(),
              "made": datetime.now(timezone.utc).isoformat(timespec="seconds"), "files": files}
    shutil.rmtree(work, ignore_errors=True)
    shutil.rmtree(lvkit.caches, ignore_errors=True)
    return report


def lvkit_version():
    from importlib.metadata import version
    return version("lvkit")


def generator():
    """What makes a report, this script and lvkit with the fixes VI Review Publish applies to it
    (scripts/lvkit-patches): a commit's review is reused only from the same."""
    fixes = hashlib.sha256(b"".join(p.read_bytes()
                                    for p in sorted((ROOT / "scripts" / "lvkit-patches").glob("*.patch"))))
    return (f"{hashlib.sha256(Path(__file__).read_bytes()).hexdigest()[:12]}-lvkit-{lvkit_version()}"
            f"-fixes-{fixes.hexdigest()[:12]}")


def pr_commits(base, head):
    """The commits from base to head, oldest first: (sha, parent shas, subject)."""
    log = git("log", "--topo-order", "--reverse", "--format=%H %P%x00%s%x00", f"{base}..{head}")
    fields = log.decode("utf-8", "replace").split("\x00")
    return [(ids.split()[0], ids.split()[1:], subject) for ids, subject in zip(fields[0::2], fields[1::2])
            if ids.strip()]


def checkout(tree, sha):
    """Checks out sha in the worktree tree, only to read: no symbolic links (they could point lvkit at the
    runner's own files), no LFS downloads."""
    env = dict(os.environ, GIT_LFS_SKIP_SMUDGE="1")
    config = ["-c", "core.symlinks=false", "-c", "core.longpaths=true"]
    if tree.exists():
        subprocess.run(["git", "-C", str(tree), *config, "checkout", "-q", "--detach", "-f", sha], check=True, env=env)
        subprocess.run(["git", "-C", str(tree), "clean", "-qfdx"], check=True)
    else:
        subprocess.run(["git", "-C", str(ROOT), *config, "worktree", "add", "-q", "--detach", str(tree), sha],
                       check=True, env=env)


def reusable(folder, sha):
    """Whether folder has a review of commit sha made the way this run would make it."""
    try:
        report = json.loads((folder / "report.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return report.get("kind") == "commit" and report.get("head") == sha and report.get("generator") == generator()


def cmd_report(args):
    out = Path(args.out)
    report = make_report(args.pr, args.base, args.head, args.base_tree, args.head_tree, out, args.max_views,
                         args.workers)
    failed = sum(f["result"] == "failed" for f in report["files"])
    print(f"Reviewed {len(report['files'])} LabVIEW files, {failed} failed")
    if args.commits:
        report["commits"] = review_commits(args, out)
    (out / "report.json").write_text(json.dumps(report, indent=1), encoding="utf-8")


def review_commits(args, out):
    """Reviews each of the pull request's commits against its parent into out/commits/<sha>/, reusing the
    reviews in --reuse (the pull request's last review) of the commits it still has; a list of them."""
    trees = Path(tempfile.mkdtemp(prefix="vi-review-trees-"))
    commits, reused = [], 0
    for i, (sha, parents, subject) in enumerate(pr_commits(args.base, args.head)):
        entry = {"sha": sha, "subject": subject, "merge": len(parents) > 1, "reviewed": False}
        commits.append(entry)
        if len(parents) != 1 or i >= MAX_COMMITS:
            continue
        dest = out / "commits" / sha
        previous = Path(args.reuse) / "commits" / sha if args.reuse else None
        if previous and reusable(previous, sha):
            shutil.copytree(previous, dest)
            reused += 1
        else:
            print(f"Commit {sha[:7]} {subject}", flush=True)
            if any(Path(c.path).suffix.lower() in VIEWED and c.change != "deleted"
                   for c in changed_files(parents[0], sha)):
                checkout(trees / "a", parents[0])
                checkout(trees / "b", sha)
            report = make_report(args.pr, parents[0], sha, trees / "a", trees / "b", dest, args.max_views,
                                 args.workers, kind="commit", subject=subject)
            (dest / "report.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
        entry["reviewed"] = True
    for tree in (trees / "a", trees / "b"):
        if tree.exists():
            subprocess.run(["git", "-C", str(ROOT), "worktree", "remove", "--force", str(tree)], check=False)
    shutil.rmtree(trees, ignore_errors=True)
    print(f"Reviewed {sum(c['reviewed'] for c in commits)} of {len(commits)} commits, {reused} from the last review")
    return commits


# Site

def text(value, limit=2000):
    return str(value)[:limit] if isinstance(value, (str, int, float)) else ""


def checked(report, folder):
    """A report from an artifact, with only the fields and types the site uses."""
    if report.get("format") != 1:
        raise ValueError("not a format 1 report")
    pr = report["pr"]
    if not isinstance(pr, int) or isinstance(pr, bool) or pr <= 0:
        raise ValueError(f"bad pull request {pr!r}")
    if not (SHA.fullmatch(str(report["base"])) and SHA.fullmatch(str(report["head"]))):
        raise ValueError("bad commit")
    made = datetime.fromisoformat(report["made"])
    files = []
    for f in report["files"]:
        view = f.get("view")
        frames = f.get("frames") or []
        if not (isinstance(frames, list) and frames in ([], ["before"], ["after"], ["before", "after"])):
            raise ValueError(f"bad frames {frames!r}")
        if view is not None and not (isinstance(view, str) and VIEW_ID.fullmatch(view)
                                     and all((folder / "views" / name).is_file() for name in view_files(view, frames))):
            raise ValueError(f"bad view {view!r}")
        counts = {k: int(f["counts"].get(k, 0)) for k in COUNTS}
        rows = f.get("changes", [])[:CHANGE_LINES]
        if not all(isinstance(line, list) and len(line) == 4 for line in rows):
            raise ValueError("bad change row")
        changes = [[text(x, 500) for x in line] for line in rows]
        problem = text(f.get("problem", ""), 300)
        if problem.startswith("lvkit couldn't draw it, so it has no view:"):  # reports made before it left out lvkit's message
            problem = "lvkit couldn't draw it, so it has no view"
        if frames and problem.startswith("lvkit couldn't draw its diagram"):  # the note on its view, said by the site now
            problem = ""
        files.append({"path": text(f["path"]), "old_path": text(f.get("old_path", "")), "change": text(f["change"]),
                      "view": view, "frames": frames, "result": f["result"] if f["result"] in ORDER else "unknown",
                      "health": f.get("health") if SAVED_NOTE.fullmatch(str(f.get("health"))) else "",
                      "partial": f.get("partial") is True,
                      "counts": counts, "changes": changes, "problem": problem,
                      "findings": [[line[0], text(line[1], 400)] for line in (f.get("findings") or [])[:FINDINGS]
                                   if isinstance(line, list) and len(line) == 2 and line[0] in RULES]})
    lvkit = str(report.get("lvkit", ""))
    kind = report.get("kind", "pr")
    if kind not in ("pr", "commit"):
        raise ValueError(f"bad kind {kind!r}")
    commits = []
    for c in (report.get("commits") or [])[:500]:
        if not (isinstance(c, dict) and SHA.fullmatch(str(c.get("sha")))):
            raise ValueError("bad commit entry")
        commits.append({"sha": c["sha"], "subject": text(c.get("subject", ""), 300),
                        "merge": c.get("merge") is True, "reviewed": c.get("reviewed") is True})
    return {"kind": kind, "pr": pr, "base": report["base"], "head": report["head"],
            "subject": text(report.get("subject", ""), 300),
            "lvkit": lvkit if re.fullmatch(r"[\w.+-]{1,40}", lvkit) else "",
            "made": made, "files": files, "commits": commits, "folder": folder}


def load_reports(folder):
    """The pull request reviews in folder's folders, and their commits' reviews by commit."""
    reports, commits = {}, {}
    for path in sorted([*Path(folder).glob("*/report.json"), *Path(folder).glob("*/commits/*/report.json")]):
        try:
            report = checked(json.loads(path.read_text(encoding="utf-8")), path.parent)
            if (report["kind"] == "commit") != (path.parent.parent.name == "commits"):
                raise ValueError(f"a {report['kind']} review in the wrong place")
            if report["kind"] == "commit" and path.parent.name != report["head"]:
                raise ValueError("a commit's review in another commit's folder")
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
            print(f"::warning::Skipping {path}: {e}")
            continue
        found, key = (commits, report["head"]) if report["kind"] == "commit" else (reports, (report["pr"], report["head"]))
        if key not in found or found[key]["made"] < report["made"]:
            found[key] = report
    return list(reports.values()), commits


def pull_requests(repo, numbers):
    """Each pull request's title, state and head commit, from GitHub when gh is available."""
    info = {}
    if not shutil.which("gh"):
        return info
    for n in numbers:
        try:
            out = subprocess.run(["gh", "api", f"repos/{repo}/pulls/{n}", "--jq", "{title, state, merged, head: .head.sha}"],
                                 capture_output=True, text=True, check=True, timeout=60).stdout
            data = json.loads(out)
            info[n] = {"title": text(data.get("title"), 300),
                       "state": "merged" if data.get("merged") else text(data.get("state"), 20),
                       "head": data.get("head") if SHA.fullmatch(str(data.get("head"))) else ""}
        except (subprocess.SubprocessError, OSError, ValueError):
            pass
    return info


def esc(value):
    return html.escape(str(value), quote=True)


def page(title, body, assets, scripts=False):
    # Pages that run no scripts forbid them, and everything else they don't use
    policy = "" if scripts else ('<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; '
                                 'style-src \'self\'; img-src \'self\'; base-uri \'none\'; form-action \'none\'">\n')
    script = f'<script src="{assets}viewer.js" defer></script>\n' if scripts else ""
    return (f'<!DOCTYPE html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n{policy}'
            f'<meta name="viewport" content="width=device-width, initial-scale=1">\n'
            f'<meta name="robots" content="noindex">\n<title>{esc(title)}</title>\n'
            f'<link rel="stylesheet" href="{assets}style.css">\n{script}</head>\n{body}\n</html>\n')


def redirect(target):
    return (f'<!DOCTYPE html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n'
            f'<meta http-equiv="refresh" content="0; url={esc(target)}">\n<meta name="robots" content="noindex">\n'
            f'<title>VI review</title>\n</head>\n<body><a href="{esc(target)}">VI review</a></body>\n</html>\n')


ORDER = {"changed": 0, "added": 1, "appearance only": 2, "failed": 3, "no differences found": 4, "deleted": 5,
         "not shown": 6}
# A changed file's counts of changes: on the diagram, only on the panel, to the VI, and only to how things look
COUNTS = ("diagram", "panel", "vi", "look")
COUNT_TITLES = ("Changes on the block diagram", "Changes on the front panel",
                "Changes to the VI's properties and connector pane",
                "Changes only to how things look: moved, resized, recoloured or reshaped")


def sorted_files(files):
    return sorted(files, key=lambda f: (ORDER.get(f["result"], 6), f["path"].lower()))


def summary(files):
    """Counts of the files by result, in report order."""
    counts = {}
    for f in sorted_files(files):
        counts[f["result"]] = counts.get(f["result"], 0) + 1
    return ", ".join(f"{n} {result}" for result, n in counts.items())


def result_text(f):
    return f"{f['result']}; {f['health']}" if f["health"] else f["result"]


CAVEAT = ("lvkit reads VIs without LabVIEW, and it can miss changes: “no differences found” means lvkit "
          "found none, not that the file is the same (it doesn't see some data type changes, for one). "
          "“Saved with a broken subVI” and the like are what LabVIEW recorded when it last saved a VI, "
          "with the subVIs and libraries it had then; it checks again when it loads the VI, so they don't "
          "mean the VI is broken. Open a VI in LabVIEW to be sure.")


def files_table(report):
    """A review's summary line and table of files."""
    rows = []
    for f in sorted_files(report["files"]):
        path = esc(f["path"])
        if f["change"] == "renamed" and f["old_path"] != f["path"]:
            path = f'{path}<br><span class="old">was {esc(f["old_path"])}</span>'
        link = (f'<a href="{f["view"]}.html">{"Panels" if f["frames"] else "View"}</a>' if f["view"] else "")
        notes = []
        if f["partial"]:
            notes.append("lvkit couldn't find some of its subVIs")
        if f["problem"]:
            notes.append(f["problem"])
        note = "".join(f'<div class="problem">{esc(n)}</div>' for n in notes)
        note += "".join(f'<div class="finding">{esc(n)}</div>' for _, n in f["findings"])
        if f["frames"]:
            panels = "front panels" if len(f["frames"]) > 1 else "front panel"
            note += f'<div class="look">View: {panels} only, without the changes marked</div>'
        listed = ""
        if f["changes"]:
            items, look_only = [], 0
            # A cluster's added and removed fields, which its own change names ("added X, Y")
            members = {(label, fact.split(" ", 1)[0]): fact.split(" ", 1)[1].split(", ")
                       for s, _, label, detail in f["changes"] if s == "~"
                       for fact in detail.split("; ") if fact.startswith(("added ", "removed "))}
            for s, k, label, detail in f["changes"]:
                if appearance_only([s, k, label, detail]):
                    look_only += 1
                    continue
                parent, _, leaf = label.rpartition(".")
                if s in "+-" and leaf in members.get((parent, "added" if s == "+" else "removed"), ()):
                    continue
                facts, look = split_detail(detail)
                also = f' <span class="look">(also {", ".join(look)})</span>' if look else ""
                items.append(f'<li><span class="sym">{esc(s)}</span> {esc(k)} <b>{esc(label)}</b>'
                             f'{": " + esc("; ".join(facts)) if facts else ""}{also}</li>')
            shown = len(items)
            if look_only:
                items.append(f'<li class="look">{look_only} only moved, resized, recoloured or reshaped</li>')
            more = sum(f["counts"].values()) - len(f["changes"])
            if more > 0:
                items.append(f"<li>and {more} more in the view</li>")
            label = f"{shown} change{'s' if shown != 1 else ''}" if shown else "Changes"
            listed = f"<details><summary>{label}</summary><ul>{''.join(items)}</ul></details>"
        counted = f["result"] in ("changed", "appearance only")
        counts = ("".join(f'<td class="n">{f["counts"][k]}</td>' for k in COUNTS) if counted
                  else f'<td colspan="{len(COUNTS)}"></td>')
        health_note = f'<div class="health">{esc(f["health"])}</div>' if f["health"] else ""
        rows.append(f'<tr class="{esc(f["result"].replace(" ", "-"))}"><td class="path">{path}{note}{listed}</td>'
                    f'<td>{esc(f["result"])}{health_note}</td>{counts}<td>{link}</td></tr>')
    heads = "".join(f'<th title="{t}">{h}</th>' for h, t in zip(("Diagram", "Panel", "VI", "Look"), COUNT_TITLES))
    table = (f'<table>\n<thead><tr><th>File</th><th>Result</th>{heads}<th></th></tr></thead>\n<tbody>\n'
             f'{chr(10).join(rows)}\n</tbody>\n</table>' if rows else "")
    return f'<p>{esc(summary(report["files"])) or "No LabVIEW files changed."}</p>\n{table}'


def commits_table(report, commit_reviews, root):
    """A pull request review's list of its commits, each with its own review."""
    rows = []
    for n, c in enumerate(report["commits"], 1):
        review = commit_reviews.get(c["sha"])
        if c["merge"]:
            result, link = "a merge, not reviewed", ""
        elif review:
            result = summary(review["files"]) or "no LabVIEW files changed"
            link = f'<a href="{root}commit/{c["sha"]}/">Review</a>'
        else:
            result = "not reviewed" if not c["reviewed"] else "its review isn't on the site"
            link = ""
        rows.append(f'<tr><td class="n">{n}</td><td class="path">{c["sha"][:7]}</td><td>{esc(c["subject"])}</td>'
                    f'<td>{esc(result)}</td><td>{link}</td></tr>')
    if not rows:
        return ""
    return ('<h2>By commit</h2>\n<p>Each commit compared with its parent.</p>\n<table>\n<thead><tr><th></th>'
            '<th>Commit</th><th>Subject</th><th>LabVIEW files</th><th></th></tr></thead>\n<tbody>\n'
            f'{chr(10).join(rows)}\n</tbody>\n</table>')


def report_page(report, repo, pr_info, newer, commit_reviews):
    pr, head = report["pr"], report["head"]
    title = pr_info.get("title", "")
    pull = f"https://github.com/{repo}/pull/{pr}"
    newer_note = (f'<p class="note">This is an older commit of the pull request. '
                  f'<a href="../{newer}/">The latest review</a></p>' if newer else "")
    body = f"""<body>
<main>
<nav><a href="../../../">VI reviews</a> › <a href="{pull}">#{pr}</a> {esc(title)}</nav>
<h1>VI review of <a href="{pull}/commits/{head}">{head[:7]}</a></h1>
<p class="meta">#{pr} at {head[:7]} compared with {report["base"][:7]}, where it branched, by lvkit
{esc(report["lvkit"])} on {report["made"]:%Y-%m-%d %H:%M} UTC. To comment on a change, open its view, select the change,
copy the link to it and put it in a comment on the file in the pull request's
<a href="{pull}/files">Files changed</a>.</p>
{newer_note}<p class="note">{esc(CAVEAT)}</p>
{commits_table(report, commit_reviews, "../../../")}
{"<h2>The whole pull request</h2>" if report["commits"] else ""}
{files_table(report)}
</main>
</body>"""
    return page(f"VI review of #{pr} at {head[:7]}", body, "../../../assets/")


def commit_page(report, repo, pr_info):
    pr, sha = report["pr"], report["head"]
    commit = f"https://github.com/{repo}/pull/{pr}/commits/{sha}"
    body = f"""<body>
<main>
<nav><a href="../../">VI reviews</a> › <a href="../../pr/{pr}/">#{pr}</a> {esc(pr_info.get("title", ""))}</nav>
<h1>VI review of commit <a href="{commit}">{sha[:7]}</a></h1>
<p><b>{esc(report["subject"])}</b></p>
<p class="meta">{sha[:7]} compared with its parent, {report["base"][:7]}, by lvkit {esc(report["lvkit"])} on
{report["made"]:%Y-%m-%d %H:%M} UTC. To comment on a change, open its view, select the change, copy the link to it
and put it in a comment on the file in <a href="{commit}">the commit</a> in the pull request.</p>
<p class="note">{esc(CAVEAT)}</p>
{files_table(report)}
</main>
</body>"""
    return page(f"VI review of {sha[:7]} ({shorten(report['subject'], 60)})", body, "../../assets/")


def view_files(view, frames):
    """A view's lvkit pages: one, or a front panel for each side."""
    return [f"{view}-{side}.lvkit.gz" for side in frames] if frames else [f"{view}.lvkit.gz"]


def viewer_page(report, f, repo):
    pr = report["pr"]
    if report["kind"] == "commit":
        root, back = "../../", f"{report['head'][:7]} VI review"
        files = f"https://github.com/{repo}/pull/{pr}/commits/{report['head']}"
    else:
        root, back, files = "../../../", f"#{pr} VI review", f"https://github.com/{repo}/pull/{pr}/files"
    name = f["path"].rsplit("/", 1)[-1]
    stem = re.sub(r"[^\w.-]+", "_", Path(name).stem)
    if f["frames"]:
        frames = "\n".join(
            f'<section><h2>{side.capitalize()}'
            f' <a id="download-{i}" download="{esc(stem)}.{side}.html" hidden>Download</a></h2>\n'
            f'<iframe class="lvkit" data-view="{f["view"]}-{side}.lvkit.gz" data-download="download-{i}" '
            f'sandbox="allow-scripts" title="lvkit view of {esc(name)}, {side}"></iframe></section>'
            for i, side in enumerate(f["frames"]))
        tools = ""
    else:
        frames = (f'<section><iframe class="lvkit" data-view="{f["view"]}.lvkit.gz" data-download="download-0" '
                  f'sandbox="allow-scripts" title="lvkit view of {esc(name)}"></iframe></section>')
        download = f"{stem}.diff.html" if f["result"] != "added" else f"{stem}.html"
        tools = (f'<button id="copy" type="button">Copy link</button>\n'
                 f'<a id="download-0" download="{esc(download)}" hidden>Download</a>\n')
    body = f"""<body class="viewer">
<header>
<a href="./">{esc(back)}</a>
<span class="path" title="{esc(f["path"])}">{esc(f["path"])}</span>
<span id="status">Loading…</span>
{tools}<a href="{files}">{"Commit" if report["kind"] == "commit" else "Files changed"}</a>
</header>
{frames}
</body>"""
    return page(f"{name}: VI review of #{pr}", body, f"{root}assets/", scripts=True)


def cmd_site(args):
    out = Path(args.out)
    if out.exists():
        shutil.rmtree(out)
    site = out / "vi-review"
    shutil.copytree(ASSETS, site / "assets")
    (out / "index.html").write_text(redirect("vi-review/"), encoding="utf-8")

    reports, commit_reviews = load_reports(args.reports)
    info = pull_requests(args.repo, sorted({r["pr"] for r in reports}))
    required = tuple(args.require.split("/")) if args.require else None

    def is_required(report):
        return (str(report["pr"]), report["head"]) == required

    def by_recency(report):
        """Each pull request's review of its head commit first (a slow review of an older one can finish after
        it), then the newest."""
        return report["head"] != info.get(report["pr"], {}).get("head"), -report["made"].timestamp()

    # What's on the site: this run's review and its commits' first, so they're never left out (Link links them)
    reports.sort(key=lambda r: (not is_required(r), *by_recency(r)))
    kept, per_pr, commits, size = [], {}, {}, 0

    def admit_commits(report):
        nonlocal size
        for c in report["commits"]:
            review = commit_reviews.get(c["sha"])
            if review and c["sha"] not in commits:
                views = sum(p.stat().st_size for p in (review["folder"] / "views").glob("*.lvkit.gz"))
                if size + views <= SITE_LIMIT:
                    size += views
                    commits[c["sha"]] = review

    for report in reports:
        if per_pr.get(report["pr"], 0) >= KEEP_PER_PR:
            continue
        views = sum(p.stat().st_size for p in (report["folder"] / "views").glob("*.lvkit.gz"))
        if size + views > SITE_LIMIT:
            print(f"::warning::Leaving out the review of #{report['pr']} at {report['head'][:7]}: the site is full")
            continue
        size += views
        per_pr[report["pr"]] = per_pr.get(report["pr"], 0) + 1
        kept.append(report)
        if is_required(report):
            admit_commits(report)
            if any(c["reviewed"] and c["sha"] not in commits for c in report["commits"]):
                sys.exit(f"::error::The site leaves out reviews of #{required[0]}'s commits, so they can't be "
                         f"linked; are they under the size limit?")
    if required and not any(is_required(r) for r in kept):
        sys.exit(f"::error::The site leaves out the review of #{required[0]} at {required[1][:7]}, so it can't be "
                 f"linked; is it valid, and under the size limit?")
    # The other reviews' commits, while there's room
    for report in kept:
        admit_commits(report)
    # Which review of each pull request is its latest doesn't depend on which run built the site
    kept.sort(key=by_recency)

    def write_review(review, folder, page_html):
        folder.mkdir(parents=True)
        (folder / "index.html").write_text(page_html, encoding="utf-8")
        for f in review["files"]:
            if f["view"]:
                for name in view_files(f["view"], f["frames"]):
                    shutil.copyfile(review["folder"] / "views" / name, folder / name)
                (folder / f"{f['view']}.html").write_text(viewer_page(review, f, args.repo), encoding="utf-8")

    latest = {}
    for report in kept:  # each pull request's latest first
        pr, head = report["pr"], report["head"]
        latest.setdefault(pr, head)
        newer = latest[pr] if latest[pr] != head else None
        write_review(report, site / "pr" / str(pr) / head,
                     report_page(report, args.repo, info.get(pr, {}), newer, commits))
    for sha, review in commits.items():
        write_review(review, site / "commit" / sha, commit_page(review, args.repo, info.get(review["pr"], {})))
    for pr, head in latest.items():
        (site / "pr" / str(pr) / "index.html").write_text(redirect(f"{head}/"), encoding="utf-8")

    rows = []
    for pr in sorted(latest, reverse=True):
        reports = [r for r in kept if r["pr"] == pr]
        links = " ".join(f'<a href="pr/{pr}/{r["head"]}/">{r["head"][:7]}</a>' for r in reports)
        pr_info = info.get(pr, {})
        rows.append(f'<tr><td><a href="https://github.com/{args.repo}/pull/{pr}">#{pr}</a></td>'
                    f'<td>{esc(pr_info.get("title", ""))}</td><td>{esc(pr_info.get("state", ""))}</td>'
                    f'<td>{links}</td></tr>')
    body = f"""<body>
<main>
<h1>VI reviews of <a href="https://github.com/{args.repo}/pulls">{esc(args.repo)}</a> pull requests</h1>
<p>Before and after views of the VIs and controls each pull request changes, made by
<a href="https://github.com/pragmatest-dev/lvkit">lvkit</a> without LabVIEW. Reviews stay for 30 days.</p>
<p class="note">{esc(CAVEAT)}</p>
<table>
<thead><tr><th>Pull request</th><th>Title</th><th>State</th><th>Reviews, latest first</th></tr></thead>
<tbody>
{chr(10).join(rows) or '<tr><td colspan="4">No reviews yet.</td></tr>'}
</tbody>
</table>
</main>
</body>"""
    (site / "index.html").write_text(page("VI reviews", body, "assets/"), encoding="utf-8")
    print(f"Site: {len(kept)} reviews of {len(latest)} pull requests and {len(commits)} of their commits, "
          f"{size / 1024 / 1024:.1f} MB of views")


class Reviews:
    """The reviews other runs of this workflow made, as artifacts (in GitHub Actions, with gh)."""

    def __init__(self, repo):
        self.repo, self.this_run = repo, os.environ["GITHUB_RUN_ID"]
        self.workflow = self.gh(f"repos/{repo}/actions/runs/{self.this_run}")["workflow_id"]
        self.verdicts = {}

    def gh(self, *call, raw=False):
        out = subprocess.run(["gh", "api", *call], capture_output=True, check=True, timeout=300).stdout
        return out if raw else json.loads(out)

    def by_pr(self):
        """Each pull request's artifacts by commit, newest first, from runs on this repository but this one
        (a run of a pull request from a fork is never this workflow's)."""
        lines = subprocess.run(["gh", "api", "--paginate", f"repos/{self.repo}/actions/artifacts?per_page=100", "--jq",
                                '.artifacts[] | select((.expired | not) and (.name | startswith("vi-review-")))'],
                               capture_output=True, text=True, check=True, timeout=600).stdout.splitlines()
        found = {}
        for artifact in sorted(map(json.loads, lines), key=lambda a: a["created_at"], reverse=True):
            m = re.fullmatch(r"vi-review-([0-9]+)-([0-9a-f]{40})", artifact["name"])
            run = artifact["workflow_run"]
            if m and str(run["id"]) != self.this_run and run.get("head_repository_id") == run.get("repository_id"):
                found.setdefault(int(m[1]), {}).setdefault(m[2], []).append(artifact)
        return found

    def ours(self, artifact):
        """Whether this workflow made an artifact: a pull request's own runs can upload one of any name."""
        run_id = artifact["workflow_run"]["id"]
        if run_id not in self.verdicts:
            run = self.gh(f"repos/{self.repo}/actions/runs/{run_id}")
            self.verdicts[run_id] = (run["workflow_id"] == self.workflow
                                     and run["event"] in ("workflow_run", "workflow_dispatch")
                                     and run["head_repository"]["full_name"] == self.repo)
            if not self.verdicts[run_id]:
                print(f"::warning::Skipping the artifacts of run {run_id}: it isn't this workflow's")
        return self.verdicts[run_id]

    def download(self, artifact, folder):
        data = self.gh(f"repos/{self.repo}/actions/artifacts/{artifact['id']}/zip", raw=True)
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            z.extractall(folder)


def cmd_collect(args):
    """Downloads the reviews the site keeps, each pull request's latest few, from this workflow's runs."""
    reviews = Reviews(args.repo)
    for pr, heads in sorted(reviews.by_pr().items()):
        try:
            current = reviews.gh(f"repos/{args.repo}/pulls/{pr}")["head"]["sha"]
        except (subprocess.SubprocessError, KeyError, ValueError):
            current = None
        # The pull request's head commit first, however late its review finished, then the newest
        order = sorted(heads, key=lambda h: heads[h][0]["created_at"], reverse=True)
        order.sort(key=lambda h: h != current)
        kept = 0
        for head in order:
            artifact = next((a for a in heads[head] if reviews.ours(a)), None)
            if artifact is None:
                continue
            reviews.download(artifact, Path(args.out) / str(artifact["id"]))
            print(f"#{pr} at {head[:7]}: run {artifact['workflow_run']['id']}")
            kept += 1
            if kept == KEEP_PER_PR:
                break


def cmd_previous(args):
    """Downloads the pull request's last review, if any, for its commits' reviews to be reused."""
    try:
        reviews = Reviews(args.repo)
        artifacts = sorted((a for arts in reviews.by_pr().get(args.pr, {}).values() for a in arts),
                           key=lambda a: a["created_at"], reverse=True)
        artifact = next((a for a in artifacts if reviews.ours(a)), None)
        if artifact:
            reviews.download(artifact, Path(args.out))
            print(f"The last review of #{args.pr}: {artifact['name']}, run {artifact['workflow_run']['id']}")
        else:
            print(f"#{args.pr} has no earlier review")
    except (subprocess.SubprocessError, OSError, ValueError, KeyError, zipfile.BadZipFile) as e:
        print(f"::warning::Couldn't get the last review of #{args.pr}, so every commit is reviewed again: {e}")


def cmd_comment(args):
    report = checked(json.loads((Path(args.report) / "report.json").read_text(encoding="utf-8")), Path(args.report))
    url = args.url if args.url.endswith("/") else args.url + "/"
    totals = summary(report["files"]) or "no LabVIEW files"
    if args.line:
        print(totals[:140])
        return
    viewed = [f for f in sorted_files(report["files"]) if f["view"]]
    print("<!-- vi-review -->")
    print(f"### [VI review of {report['head'][:7]}]({url})\n")
    print(f"Before and after views of the VIs and controls this pull request changes, made by "
          f"[lvkit](https://github.com/pragmatest-dev/lvkit) {report['lvkit']} without LabVIEW: {totals}. "
          f"To comment on a change, open its view, select the change, copy the link to it and put it in a "
          f"comment on the file in **Files changed**.\n")
    if viewed:
        print("| File | Result | Diagram | Panel | VI | Look |")
        print("|---|---|--:|--:|--:|--:|")
        for f in viewed[:args.rows]:
            numbers = (" | ".join(str(f["counts"][k]) for k in COUNTS) if f["result"] in ("changed", "appearance only")
                       else "  |  |  |  ")
            print(f"| [{code(f['path'])}]({url}{f['view']}.html) | {result_text(f)} | {numbers} |")
        if len(viewed) > args.rows:
            print(f"\nand [{len(viewed) - args.rows} more]({url}).")
    if report["commits"]:
        # The commits' reviews are beside the pull request's: <site>/vi-review/commit/<sha>/
        site = re.sub(r"pr/[0-9]+/[0-9a-f]{40}/$", "", url)
        print("\n**By commit**, each compared with its parent:\n")
        for n, c in enumerate(report["commits"][:args.rows], 1):
            folder = Path(args.report) / "commits" / c["sha"]
            try:
                review = checked(json.loads((folder / "report.json").read_text(encoding="utf-8")), folder)
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                review = None
            if c["merge"]:
                result = "a merge, not reviewed"
            elif review:
                result = f"[{summary(review['files']) or 'no LabVIEW files changed'}]({site}commit/{c['sha']}/)"
            else:
                result = "not reviewed"
            print(f"{n}. {c['sha'][:7]} {code(c['subject'])}: {result}")
        if len(report["commits"]) > args.rows:
            print(f"\nand {len(report['commits']) - args.rows} more commits in [the review]({url}).")
    found = [f for f in sorted_files(report["files"]) if f["findings"]]
    if found:
        print(f"\n**Checks**: {len(found)} file{'s don' if len(found) > 1 else ' doesn'}'t follow [the rules for "
              f"LabVIEW files](https://github.com/{args.repo}/blob/HEAD/CONTRIBUTING.md#saving-labview-files); "
              f"the review says how, for each:\n")
        for rule, title in RULES.items():
            broken = [f for f in found if any(r == rule for r, _ in f["findings"])]
            if broken:
                listed = ", ".join(f"[{code(Path(f['path']).name)}]({url}{f['view'] + '.html' if f['view'] else ''})"
                                   for f in broken[:args.rows])
                more = f" and {len(broken) - args.rows} more" if len(broken) > args.rows else ""
                print(f"- {title} ({len(broken)}): {listed}{more}")
    if args.notes:
        copilot_notes(args.notes, report, url)
    print(f"\n<sub>{CAVEAT}</sub>")


def untrusted(text, limit=1500):
    """Text Copilot wrote about the pull request, as Markdown that can format (bullets, bold, code spans) but
    not link, mention, embed, hide or head anything: the pull request could have steered what it wrote."""
    text = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", str(text)).strip()
    if len(text) > limit:
        text = text[:limit].rstrip() + " …"
    parts = []
    # A code span as GitHub reads one: single backticks with none next to them and no backslash before the
    # first (\` is a literal backtick, and `a`` opens a span that never closes), and no pipe (GitHub splits a
    # table row at its pipes before it finds code spans); anything else is plain text, its pipes escaped, so no
    # pipe is left to make a table of
    for i, part in enumerate(re.split(r"((?<![\\`])`[^`\n|]+`(?!`))", text)):
        if i % 2:  # a code span: GitHub neither links nor mentions in one
            parts.append(part)
            continue
        # GitHub finds mentions, issue references and e-mail addresses in the text after decoding entities, so
        # @ and # also get an (invisible) word joiner after them, as do GH- references
        part = (part.replace("&", "&amp;").replace("#", "&#35;&#8288;").replace("\\", "&#92;").replace("<", "&lt;")
                .replace(">", "&gt;").replace("`", "&#96;").replace("@", "&#64;&#8288;")
                .replace("[", "&#91;").replace("]", "&#93;").replace("|", "&#124;")
                .replace("://", ":&#47;&#47;").replace("www.", "www&#46;"))
        parts.append(re.sub(r"(?i)\bGH-", r"\g<0>&#8288;", part))
    return "".join(parts)


def clean_answer(text):
    """Whether Copilot's answer about a VI is its "found nothing": its first line (vi_ai_review.py asks for
    "Problems:" or "No problems found."), else its last line apart from Check: lines."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if lines and lines[0].rstrip(".:") in ("Problems", "No problems found"):
        return lines[0].startswith("No problems found")
    lines = [line for line in lines if not line.startswith("Check:")]
    return not lines or lines[-1].rstrip(".") == "No problems found"


def copilot_notes(path, report, url):
    """The comment's section of Copilot's notes (vi_ai_review.py), when they're about the reviewed commit."""
    try:
        notes = json.loads(Path(path).read_text(encoding="utf-8"))
        if notes.get("format") not in (1, 2) or notes.get("head") != report["head"]:
            return
        vis = [v for v in notes.get("vis") or [] if isinstance(v, dict) and isinstance(v.get("path"), str)]
        left_out = [p for p in notes.get("left_out") or [] if isinstance(p, str)]
        limit = int(notes.get("max") or 0)
    except (OSError, ValueError, TypeError, AttributeError):
        return
    if not vis and not notes.get("untranslated"):
        return
    views = {f["path"]: f["view"] for f in report["files"]}

    def name(p):
        return f"[{code(Path(p).name)}]({url}{views[p]}.html)" if views.get(p) else code(Path(p).name)

    def same(v, named=True):
        """The VIs a reviewed VI stands for, which changed the same way (format 2): named when it has notes,
        which likely apply to them too."""
        alike = [p for p in v.get("same") or [] if isinstance(p, str)]
        if not alike:
            return ""
        if not named:
            return f" (and {len(alike)} more that changed the same way)"
        shown = ", ".join(name(p) for p in alike[:10])
        return f" and {len(alike)} more that changed the same way ({shown}{', ...' if len(alike) > 10 else ''})"

    patterns = notes.get("patterns") if notes.get("format") == 2 and isinstance(notes.get("patterns"), int) else None
    if patterns is None:
        read = f"{len(vis)} of the VIs this pull request changes"
    else:
        covered = len(vis) + sum(len(v.get("same") or []) for v in vis)
        read = (f"{len(vis)} VIs, one of each way this pull request changes its VIs ({covered} VIs changed one of "
                f"those {len(vis)} ways)")
    print(f"\n**Copilot's notes (advisory)**: Copilot read lvkit's Python translation of {read}"
          f"{', with its description,' if notes.get('intent') is True else ''} and points out what may be bugs. "
          f"It can be wrong and miss things: check a note in the VI before acting on it.\n")
    clean, failed = [], []
    for v in vis:
        text = v.get("notes") if isinstance(v.get("notes"), str) else None
        if text is None:
            failed.append(v["path"])
        elif clean_answer(text):
            clean.append(v)
            check = re.search(r"(?m)^Check:.*$", text)
            if check and not re.fullmatch(r"Check:\s*(none|n/a)?\.?\s*", check.group(0), re.I):
                print(f"{name(v['path'])}: {untrusted(check.group(0), 400)}\n")
        else:
            print(f"{name(v['path'])}{same(v)}\n\n{untrusted(re.sub(r'^\s*Problems:\s*', '', text))}\n")
    cross = notes.get("cross")
    if clean:
        print(f"No notes on {', '.join(name(v['path']) + same(v, named=False) for v in clean)} "
              f"{'by itself' if len(clean) == 1 else 'each by itself'}.\n")
    if isinstance(cross, str) and cross.strip() and "No cross-VI problems found" not in cross:
        print(f"**Across VIs**\n\n{untrusted(cross, 3000)}\n")
    if failed:
        print(f"Copilot didn't answer for {', '.join(name(p) for p in failed)}.\n")
    untranslated = [p for p in notes.get("untranslated") or [] if isinstance(p, str)]
    if untranslated:
        print(f"lvkit couldn't translate {', '.join(name(p) for p in untranslated[:20])}"
              f"{', ...' if len(untranslated) > 20 else ''}, so Copilot didn't read "
              f"{'them' if len(untranslated) > 1 else 'it'}.\n")
    if left_out:
        if patterns is None:
            why = f"it reads the {limit} most changed"
        else:
            reasons = []
            if notes.get("unread_patterns"):
                n = notes["unread_patterns"]
                reasons.append(f"they changed in {n} more way{'s' if n != 1 else ''}, and it reads one VI of each of at "
                               f"most {limit}")
            if notes.get("over_translation_limit"):
                reasons.append(f"{notes['over_translation_limit']} past the {notes.get('max_translated')} VIs it "
                               f"translates to find how they changed")
            why = "; ".join(reasons) or "left out"
        print(f"Not read ({len(left_out)}; {why}): "
              f"{', '.join(name(p) for p in left_out[:20])}{', ...' if len(left_out) > 20 else ''}\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)

    p = commands.add_parser("changes", help="list the changed LabVIEW files")
    p.add_argument("--base", required=True)
    p.add_argument("--head", required=True)
    p.set_defaults(run=cmd_changes)

    p = commands.add_parser("report", help="review a pull request's VIs")
    p.add_argument("--pr", type=int, required=True)
    p.add_argument("--base", required=True, help="the commit to compare with, the pull request's merge base")
    p.add_argument("--head", required=True, help="the pull request's commit")
    p.add_argument("--base-tree", required=True, help="a checkout of --base")
    p.add_argument("--head-tree", required=True, help="a checkout of --head")
    p.add_argument("--out", required=True)
    p.add_argument("--max-views", type=int, default=500, help="the most VIs and controls to view")
    p.add_argument("--workers", type=int, default=os.cpu_count() or 4)
    p.add_argument("--commits", action="store_true", help="also review each commit against its parent")
    p.add_argument("--reuse", metavar="DIR", help="an earlier review of the pull request, with its commits' reviews")
    p.set_defaults(run=cmd_report)

    p = commands.add_parser("previous", help="download a pull request's last review (in GitHub Actions)")
    p.add_argument("--pr", type=int, required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", "ni/wpilib-labview"))
    p.set_defaults(run=cmd_previous)

    p = commands.add_parser("site", help="build the site from reports")
    p.add_argument("--reports", required=True, help="a folder of report folders")
    p.add_argument("--require", metavar="PR/SHA", help="fail unless the site has this review (this run's)")
    p.add_argument("--out", required=True)
    p.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", "ni/wpilib-labview"))
    p.set_defaults(run=cmd_site)

    p = commands.add_parser("collect", help="download the reviews the site keeps (in GitHub Actions)")
    p.add_argument("--out", required=True, help="where to put the report folders")
    p.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", "ni/wpilib-labview"))
    p.set_defaults(run=cmd_collect)

    p = commands.add_parser("comment", help="print the pull request comment for a report")
    p.add_argument("--report", required=True)
    p.add_argument("--url", required=True, help="where the report is published")
    p.add_argument("--rows", type=int, default=30, help="the most files to list")
    p.add_argument("--line", action="store_true", help="print a one-line summary instead")
    p.add_argument("--notes", help="Copilot's notes (vi_ai_review.py) to add, when there are some")
    p.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", "ni/wpilib-labview"))
    p.set_defaults(run=cmd_comment)

    args = parser.parse_args()
    if getattr(args, "base", None) and args.command == "report":
        for key in ("base", "head"):
            if not SHA.fullmatch(getattr(args, key)):
                parser.error(f"--{key} must be a full commit hash")
    args.run(args)


if __name__ == "__main__":
    main()
