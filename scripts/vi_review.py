#!/usr/bin/env python3
"""Build the VI review of a pull request: before and after views of its VIs and controls, made by lvkit
(https://github.com/pragmatest-dev/lvkit) without LabVIEW, for reviewers to look at in a browser.
.github/workflows/vi-review-publish.yml publishes it to GitHub Pages.

    python3 scripts/vi_review.py changes --base REV --head REV
        Lists the LabVIEW files changed from REV to REV, as Markdown.

    python3 scripts/vi_review.py report --pr N --base SHA --head SHA --base-tree DIR --head-tree DIR --out DIR
        Runs lvkit (installed in this Python) on each changed VI and control: a diff of one that changed, a
        view of one that was added. The trees are checkouts of the two commits. DIR gets report.json and the
        views, views/<id>.lvkit.gz.

    python3 scripts/vi_review.py site --reports DIR --out DIR [--repo OWNER/NAME]
        Builds the site from the reports in DIR's folders: a page for each report (the latest few of each
        pull request), an index of them, and a viewer page for each view. With gh, it names the pull requests.

    python3 scripts/vi_review.py collect --out DIR
        In GitHub Actions, downloads into DIR the reports of other runs of this workflow that the site keeps.

    python3 scripts/vi_review.py comment --report DIR --url URL [--line]
        Prints the pull request comment for a report published at URL (--line: a one-line summary).

lvkit's pages hold text from the VIs, which a pull request controls, and lvkit doesn't escape all of it. So
the site never serves them as pages: each is stored gzipped, and its viewer page shows it in a sandboxed
frame, an origin of its own that can't reach the site.
"""

import argparse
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
        problem = "\n".join(line for line in run.stderr.splitlines() if line.strip())
        for tree, name in ((self.head_tree, "head"), (self.base_tree, "base")):
            problem = problem.replace(str(tree) + os.sep, f"{name}/").replace(str(tree), name)
        return run.returncode, problem[-600:]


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
    return {"path": c.path, "old_path": c.old_path, "change": c.change, "view": None, "result": result,
            "health": "", "partial": False, "counts": {"diagram": 0, "panel": 0, "vi": 0}, "changes": [],
            "problem": problem}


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
    if c.change == "added":
        status, problem = lvkit("render", after, "--format", "html", "-o", page)
    else:
        before = lvkit.base_tree / c.old_path
        changes_json = work / f"{vid}.json"
        status, problem = lvkit("diff", before, after, "--format", "json", "-o", changes_json)
        if status in (0, 3) and changes_json.is_file():
            changes = json.loads(changes_json.read_text(encoding="utf-8"))["changes"]
            for ch in changes:
                pictures = ch.get("pictures") or []
                if ch.get("kind") in ("property", "connector_pane"):
                    entry["counts"]["vi"] += 1
                else:
                    entry["counts"]["diagram" if "block-diagram" in pictures else "panel"] += 1
            entry["changes"] = [[SYMBOLS.get(ch.get("change"), "~"), str(ch.get("kind", "")).replace("_", " "),
                                 str(ch.get("label") or ""), str(ch.get("detail") or "")]
                                for ch in changes[:CHANGE_LINES]]
            entry["result"] = "changed" if changes else "no differences found"
            status, problem = lvkit("diff", before, after, "--format", "html", "-o", page)
    if status not in (0, 3) or not page.is_file():
        problem = problem or f"lvkit exited with {status}"
        if entry["result"] in ("changed", "no differences found"):
            # lvkit compared the VIs but couldn't draw them (a global VI has no diagram to draw, for one)
            entry["problem"] = f"lvkit couldn't draw it, so it has no view: {problem}"
        else:
            entry["result"], entry["problem"] = "failed", problem
        return entry
    entry["partial"] = status == 3
    entry["problem"] = problem if status == 3 else ""
    view = page.read_bytes()
    entry["health"] = saved_state(view, c.change == "added")
    (views / f"{vid}.lvkit.gz").write_bytes(gzip.compress(view + TRACK_SELECTION, 9, mtime=0))
    entry["view"] = vid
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
        if view is not None and not (isinstance(view, str) and VIEW_ID.fullmatch(view)
                                     and (folder / "views" / f"{view}.lvkit.gz").is_file()):
            raise ValueError(f"bad view {view!r}")
        counts = {k: int(f["counts"].get(k, 0)) for k in ("diagram", "panel", "vi")}
        changes = [[text(x, 500) for x in line[:4]] for line in f.get("changes", [])[:CHANGE_LINES]]
        files.append({"path": text(f["path"]), "old_path": text(f.get("old_path", "")), "change": text(f["change"]),
                      "view": view, "result": f["result"] if f["result"] in ORDER else "unknown",
                      "health": f.get("health") if SAVED_NOTE.fullmatch(str(f.get("health"))) else "",
                      "partial": f.get("partial") is True,
                      "counts": counts, "changes": changes, "problem": text(f.get("problem", ""))})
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


ORDER = {"changed": 0, "added": 1, "renamed": 1, "failed": 2, "no differences found": 3, "deleted": 4,
         "not shown": 5}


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
        link = f'<a href="{f["view"]}.html">View</a>' if f["view"] else ""
        notes = []
        if f["partial"]:
            notes.append("lvkit couldn't find some of its subVIs")
        if f["problem"]:
            notes.append(f["problem"])
        note = "".join(f'<div class="problem">{esc(n)}</div>' for n in notes)
        listed = ""
        if f["changes"]:
            items = "".join(f'<li><span class="sym">{esc(s)}</span> {esc(k)} <b>{esc(label)}</b>'
                            f'{": " + esc(detail) if detail else ""}</li>' for s, k, label, detail in f["changes"])
            more = sum(f["counts"].values()) - len(f["changes"])
            more = f"<li>and {more} more in the view</li>" if more > 0 else ""
            listed = f"<details><summary>Changes</summary><ul>{items}{more}</ul></details>"
        counts = (f'<td class="n">{f["counts"]["diagram"]}</td><td class="n">{f["counts"]["panel"]}</td>'
                  f'<td class="n">{f["counts"]["vi"]}</td>' if f["result"] == "changed" else '<td colspan="3"></td>')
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
<thead><tr><th>File</th><th>Result</th><th title="Changes on the block diagram">Diagram</th>
<th title="Changes only on the front panel">Panel</th><th title="Changes to the VI's properties and connector pane">VI</th>
<th></th></tr></thead>
<tbody>
{chr(10).join(rows)}
</tbody>
</table>
</main>
</body>"""
    return page(f"VI review of #{pr} at {head[:7]}", body, "../../../assets/")


def viewer_page(report, f, repo):
    pr = report["pr"]
    name = f["path"].rsplit("/", 1)[-1]
    download = re.sub(r"[^\w.-]+", "_", Path(name).stem) + (".diff.html" if f["result"] != "added" else ".html")
    body = f"""<body class="viewer" data-view="{f["view"]}.lvkit.gz">
<header>
<a href="./">#{pr} VI review</a>
<span class="path" title="{esc(f["path"])}">{esc(f["path"])}</span>
<span id="status">Loading…</span>
<button id="copy" type="button">Copy link</button>
<a id="download" download="{esc(download)}" hidden>Download</a>
<a href="https://github.com/{repo}/pull/{pr}/files">Files changed</a>
</header>
<iframe id="viewer" sandbox="allow-scripts" title="lvkit view of {esc(name)}"></iframe>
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
    # Each pull request's review of its head commit first (a slow review of an older one can finish after it),
    # then the newest
    reports.sort(key=lambda r: (r["head"] != info.get(r["pr"], {}).get("head"), -r["made"].timestamp()))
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
                shutil.copyfile(report["folder"] / "views" / f"{f['view']}.lvkit.gz", folder / f"{f['view']}.lvkit.gz")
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
    newest = {}
    for artifact in sorted(map(json.loads, lines), key=lambda a: a["created_at"], reverse=True):
        m = re.fullmatch(r"vi-review-([0-9]+)-([0-9a-f]{40})", artifact["name"])
        if not m or str(artifact["workflow_run"]["id"]) == this_run:
            continue
        heads = newest.setdefault(int(m[1]), {})
        if len(heads) < KEEP_PER_PR and m[2] not in heads:
            heads[m[2]] = artifact
    for pr, heads in sorted(newest.items()):
        for head, artifact in heads.items():
            # Only reviews this workflow made: a pull request's own runs can upload an artifact of any name
            run = gh(f"repos/{repo}/actions/runs/{artifact['workflow_run']['id']}")
            if not (run["workflow_id"] == workflow and run["event"] in ("workflow_run", "workflow_dispatch")
                    and run["head_repository"]["full_name"] == repo):
                print(f"::warning::Skipping {artifact['name']}: run {run['id']} isn't this workflow's")
                continue
            folder = Path(args.out) / str(artifact["id"])
            with zipfile.ZipFile(io.BytesIO(gh(f"repos/{repo}/actions/artifacts/{artifact['id']}/zip", raw=True))) as z:
                z.extractall(folder)
            print(f"#{pr} at {head[:7]}: run {run['id']}")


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
        print("| File | Result | Diagram | Panel | VI |")
        print("|---|---|--:|--:|--:|")
        for f in viewed[:args.rows]:
            counts = f["counts"]
            numbers = (f"{counts['diagram']} | {counts['panel']} | {counts['vi']}" if f["result"] == "changed"
                       else "  |  |  ")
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
