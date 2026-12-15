#!/usr/bin/env python3
"""Build the VI review of a pull request: before and after views of its VIs and controls, made by lvkit
(https://github.com/pragmatest-dev/lvkit) without LabVIEW, for reviewers to look at in a browser.
.github/workflows/vi-review-publish.yml publishes it to GitHub Pages.

    python3 scripts/vi_review.py changes --base REV --head REV
        Lists the LabVIEW files changed from REV to REV, as Markdown.

    python3 scripts/vi_review.py report --pr N --base SHA --head SHA --base-tree DIR --head-tree DIR --out DIR
        Runs lvkit (installed in this Python) on each changed VI and control: a diff of one that changed, a
        view of one that was added, and its front panels when lvkit can't draw its diagram (a global VI). The
        trees are checkouts of the two commits. DIR gets report.json and the views, views/<id>.lvkit.gz
        (or views/<id>-before.lvkit.gz and -after for front panels).

    python3 scripts/vi_review.py site --reports DIR --out DIR [--repo OWNER/NAME] [--require PR/SHA]
        Builds the site from the reports in DIR's folders: a page for each report (the latest few of each
        pull request), an index of them, and a viewer page for each view. With gh, it names the pull requests.
        With --require, it fails unless the site has that review.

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
            "changes": [], "problem": problem}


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


def cmd_report(args):
    from importlib.metadata import version

    out = Path(args.out)
    views = out / "views"
    views.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="vi-review-"))
    lvkit = Lvkit(Path(args.base_tree).resolve(), Path(args.head_tree).resolve())
    changes = changed_files(args.base, args.head)
    viewable = [c for c in changes if c.change != "deleted" and Path(c.path).suffix.lower() in VIEWED]
    skipped = {c.path for c in viewable[args.max_views:]}

    def review(c):
        if c.path in skipped:
            return new_entry(c, "not shown", f"Only the first {args.max_views} VIs and controls are shown")
        return review_file(c, lvkit, work, views)

    files = []
    with concurrent.futures.ThreadPoolExecutor(args.workers) as pool:
        for n, entry in enumerate(pool.map(review, changes), 1):
            health_note = f" ({entry['health']})" if entry["health"] else ""
            print(f"[{n}/{len(changes)}] {entry['path']}: {entry['result']}{health_note}", flush=True)
            files.append(entry)
    report = {"format": 1, "pr": args.pr, "base": args.base, "head": args.head, "lvkit": version("lvkit"),
              "made": datetime.now(timezone.utc).isoformat(timespec="seconds"), "files": files}
    (out / "report.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    shutil.rmtree(work, ignore_errors=True)
    shutil.rmtree(lvkit.caches, ignore_errors=True)
    failed = sum(f["result"] == "failed" for f in files)
    print(f"Reviewed {len(files)} LabVIEW files, {failed} failed")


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
                      "counts": counts, "changes": changes, "problem": problem})
    lvkit = str(report.get("lvkit", ""))
    return {"pr": pr, "base": report["base"], "head": report["head"],
            "lvkit": lvkit if re.fullmatch(r"[\w.+-]{1,40}", lvkit) else "",
            "made": made, "files": files, "folder": folder}


def load_reports(folder):
    reports = {}
    for path in sorted(Path(folder).glob("*/report.json")):
        try:
            report = checked(json.loads(path.read_text(encoding="utf-8")), path.parent)
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
            print(f"::warning::Skipping {path}: {e}")
            continue
        key = (report["pr"], report["head"])
        if key not in reports or reports[key]["made"] < report["made"]:
            reports[key] = report
    return list(reports.values())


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


def report_page(report, repo, pr_info, newer):
    pr, head = report["pr"], report["head"]
    title = pr_info.get("title", "")
    pull = f"https://github.com/{repo}/pull/{pr}"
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
    totals = summary(report["files"])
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
<p>{esc(totals) or "No LabVIEW files changed."}</p>
<table>
<thead><tr><th>File</th><th>Result</th>{"".join(f'<th title="{t}">{h}</th>' for h, t in zip(("Diagram", "Panel", "VI", "Look"), COUNT_TITLES))}
<th></th></tr></thead>
<tbody>
{chr(10).join(rows)}
</tbody>
</table>
</main>
</body>"""
    return page(f"VI review of #{pr} at {head[:7]}", body, "../../../assets/")


def view_files(view, frames):
    """A view's lvkit pages: one, or a front panel for each side."""
    return [f"{view}-{side}.lvkit.gz" for side in frames] if frames else [f"{view}.lvkit.gz"]


def viewer_page(report, f, repo):
    pr = report["pr"]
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
<a href="./">#{pr} VI review</a>
<span class="path" title="{esc(f["path"])}">{esc(f["path"])}</span>
<span id="status">Loading…</span>
{tools}<a href="https://github.com/{repo}/pull/{pr}/files">Files changed</a>
</header>
{frames}
</body>"""
    return page(f"{name}: VI review of #{pr}", body, "../../../assets/", scripts=True)


def cmd_site(args):
    out = Path(args.out)
    if out.exists():
        shutil.rmtree(out)
    site = out / "vi-review"
    shutil.copytree(ASSETS, site / "assets")
    (out / "index.html").write_text(redirect("vi-review/"), encoding="utf-8")

    reports = load_reports(args.reports)
    info = pull_requests(args.repo, sorted({r["pr"] for r in reports}))
    required = tuple(args.require.split("/")) if args.require else None
    # This run's review first, so the site never leaves it out; then each pull request's review of its head
    # commit (a slow review of an older one can finish after it), then the newest
    reports.sort(key=lambda r: ((str(r["pr"]), r["head"]) != required,
                                r["head"] != info.get(r["pr"], {}).get("head"), -r["made"].timestamp()))
    kept, per_pr, size = [], {}, 0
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
    if required and not any((str(r["pr"]), r["head"]) == required for r in kept):
        sys.exit(f"::error::The site leaves out the review of #{required[0]} at {required[1][:7]}, so it can't be "
                 f"linked; is it valid, and under the size limit?")

    latest = {}
    for report in kept:  # each pull request's latest first
        pr, head = report["pr"], report["head"]
        latest.setdefault(pr, head)
        folder = site / "pr" / str(pr) / head
        folder.mkdir(parents=True)
        newer = latest[pr] if latest[pr] != head else None
        (folder / "index.html").write_text(report_page(report, args.repo, info.get(pr, {}), newer), encoding="utf-8")
        for f in report["files"]:
            if f["view"]:
                for name in view_files(f["view"], f["frames"]):
                    shutil.copyfile(report["folder"] / "views" / name, folder / name)
                (folder / f"{f['view']}.html").write_text(viewer_page(report, f, args.repo), encoding="utf-8")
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
    print(f"Site: {len(kept)} reviews of {len(latest)} pull requests, {size / 1024 / 1024:.1f} MB of views")


def cmd_collect(args):
    """Downloads the reviews the site keeps, each pull request's latest few, from this workflow's runs."""
    repo, this_run = args.repo, os.environ["GITHUB_RUN_ID"]

    def gh(*call, raw=False):
        out = subprocess.run(["gh", "api", *call], capture_output=True, check=True, timeout=300).stdout
        return out if raw else json.loads(out)

    workflow = gh(f"repos/{repo}/actions/runs/{this_run}")["workflow_id"]
    lines = subprocess.run(["gh", "api", "--paginate", f"repos/{repo}/actions/artifacts?per_page=100", "--jq",
                            '.artifacts[] | select((.expired | not) and (.name | startswith("vi-review-")))'],
                           capture_output=True, text=True, check=True, timeout=600).stdout.splitlines()
    newest = {}  # each pull request's artifacts by commit, newest first, from runs on this repository
    for artifact in sorted(map(json.loads, lines), key=lambda a: a["created_at"], reverse=True):
        m = re.fullmatch(r"vi-review-([0-9]+)-([0-9a-f]{40})", artifact["name"])
        run = artifact["workflow_run"]
        if m and str(run["id"]) != this_run and run.get("head_repository_id") == run.get("repository_id"):
            newest.setdefault(int(m[1]), {}).setdefault(m[2], []).append(artifact)

    verdicts = {}

    def ours(run_id):
        """Whether a run is this workflow's: a pull request's own runs can upload an artifact of any name."""
        if run_id not in verdicts:
            run = gh(f"repos/{repo}/actions/runs/{run_id}")
            verdicts[run_id] = (run["workflow_id"] == workflow and run["event"] in ("workflow_run", "workflow_dispatch")
                                and run["head_repository"]["full_name"] == repo)
            if not verdicts[run_id]:
                print(f"::warning::Skipping the artifacts of run {run_id}: it isn't this workflow's")
        return verdicts[run_id]

    for pr, heads in sorted(newest.items()):
        try:
            current = gh(f"repos/{repo}/pulls/{pr}")["head"]["sha"]
        except (subprocess.SubprocessError, KeyError, ValueError):
            current = None
        # The pull request's head commit first, however late its review finished, then the newest
        order = sorted(heads, key=lambda h: heads[h][0]["created_at"], reverse=True)
        order.sort(key=lambda h: h != current)
        kept = 0
        for head in order:
            artifact = next((a for a in heads[head] if ours(a["workflow_run"]["id"])), None)
            if artifact is None:
                continue
            folder = Path(args.out) / str(artifact["id"])
            with zipfile.ZipFile(io.BytesIO(gh(f"repos/{repo}/actions/artifacts/{artifact['id']}/zip", raw=True))) as z:
                z.extractall(folder)
            print(f"#{pr} at {head[:7]}: run {artifact['workflow_run']['id']}")
            kept += 1
            if kept == KEEP_PER_PR:
                break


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
    print(f"\n<sub>{CAVEAT}</sub>")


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
    p.set_defaults(run=cmd_report)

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
    p.set_defaults(run=cmd_comment)

    args = parser.parse_args()
    if getattr(args, "base", None) and args.command == "report":
        for key in ("base", "head"):
            if not SHA.fullmatch(getattr(args, key)):
                parser.error(f"--{key} must be a full commit hash")
    args.run(args)


if __name__ == "__main__":
    main()
