#!/usr/bin/env python3
"""Report a spec's criteria with the tests citing them, and every gap in those links.

Usage: python3 ws-trace.py <spec-dir> [--task N | --retrofit]

Reads the spec's requirements.md, the Delivers lines in its task file (tasks.md, or tasks-<slice>.md
in a multi-slice spec), and searches the project's files for test comments citing a
criterion as `AC: <spec> AC-n` (several at once: `AC: <spec> AC-1, AC-3`). Prints JSON:

  {"spec": name,
   "criteria": [{"id", "text", "demo", "removed", "tasks", "citations": [{"file", "line", "pending"}]}],
   "gaps": [{"kind", "detail"}]}

Gap kinds: uncited, pending-citation, unknown-citation, removed-citation, duplicate-criterion,
unparsable, undelivered, no-delivers-line, unknown-delivered, unplanned, unplanned-unchecked. A task is its number in tasks.md, or
'<slice> <number>' in tasks-<slice>.md.

Unplanned files: for each finished task, the commits after its `Started at:` commit up to its
finishing commit (the one that ticked its checkbox, or its `Commit:` line where the task file lives in
another repository than the code) are read, and files they changed that the task's `Touches:` line
doesn't name are reported with those commits. Only the task's own commits count, because parallel
sessions interleave on one branch: those whose message ends in a `Task: <spec> <task>` trailer naming
it, or, where no commit in the range carries one (history from before the trailer), those that changed
a file the task names outside specs/. Touches entries are comma-separated paths, directories
ending in '/', or dotted Python modules, each optionally marked "(new)" or "(removed)" (ws-status.py
reads the mark; matching ignores it). Files under specs/ are never unplanned.

With --task N (the completion gate in ws.4-run) the report holds only task N's criteria, plus
"task": {"id", "blocking": [{"criterion", "reason"}], "files", "files_note"?}. "files" lists the files
the task's own commits (by the rule above) changed from its Started at commit up to HEAD, for the
architecture check; without a Started at line it is empty and "files_note" says why. A criterion blocks when no test cites it, when
only placeholder tests cite it, or, for a criterion marked (demo), when no acceptance item of the task
names it with a filled-in Demo. Exit 1 when anything blocks; exit 2 when the task is unknown or has
no Delivers line. Whether the citing tests pass is the verification run's job, which the gate runs first. Exit 0 with a report; exit 2 when the spec can't be read.

With --retrofit (/ws.refine bringing a spec with finished work under traceability) the report adds
"retrofit": {"criteria": [{"id" or null, "text"}], "citations": [{"file", "line", "text"}] for every
'AC:' comment not in numbered form, "tasks": [{"task", "done", "delivers", "touches": {"readable",
"line", "paths", "unresolved": [{"name", "candidates"}]}, "start", "start_recorded",
"first_own_commit", "finish", "unplanned_commits": [{"id", "subject", "files"}], "note"}]}. A Touches
line that isn't comma-separated entries yields its backticked names, each resolved to a tracked file
by exact path or by a file name only one tracked file has. A finished task's start is its Started at
line, else the parent of its first own commit (by the rule above) after the one that created the task
file; its unplanned commits are its own commits up to the ticking commit that changed other files. These are facts and proposals; which criterion a test proves is the agent's judgement.

Python 3 standard library only. It reads files and git's list of tracked files; it never runs tests.
"""
import json
import re
import subprocess
import sys
from pathlib import Path

CRITERION = re.compile(r"^- (AC-\d+)( \(demo\))?:\s*(.*)$")
CITATION = re.compile(r"AC:\s*([\w.-]+)\s+(AC-\d+(?:\s*,\s*AC-\d+)*)")
# Markers of a test that is registered but not written yet (ws.tdd._meta/visibility-patterns.md).
PENDING = re.compile(r"@unittest\.skip|pytest\.mark\.(?:todo|skip)|pytest\.skip\(|\b(?:test|it)\.todo\(|\bxit\(|\[\.\]\[todo\]|\bSKIP\(|\bt\.Skip\(|#\[ignore|@todo\b")
PENDING_REACH = 3  # a marker on the citation's line or up to this many lines above makes it pending
MAX_BYTES = 1_000_000


def fail(message):
    print(f"ws-trace: {message}", file=sys.stderr)
    sys.exit(2)


def project_root(spec_dir):
    """The directory holding specs/, whether the spec is open or under specs/_completed/."""
    for parent in spec_dir.parents:
        if parent.name == "specs":
            return parent.parent
    fail(f"{spec_dir} is not inside a specs/ directory")


def criteria_section(path):
    """The bullets of the Acceptance criteria section, in order, each with its wrapped lines joined.

    The section runs from its heading to the next heading of the same or a higher level; subheadings
    inside it (a long section grouped by theme) don't end it. An indented line after a bullet
    continues it, as long criteria are wrapped.
    """
    out, level = [], None
    for line in path.read_text().splitlines():
        if line.startswith("#"):
            depth = len(line) - len(line.lstrip("#"))
            if line.lstrip("#").strip().lower().startswith("acceptance criteria"):
                level = depth
            elif level is not None and depth <= level:
                level = None
            continue
        if level is not None and line.startswith("- "):
            out.append(line)
        elif level is not None and out and line[:1] in (" ", "\t") and line.strip():
            out[-1] += " " + line.strip()
    return out


def read_criteria(path):
    """Criteria from the Acceptance criteria section, plus gaps for lines that don't parse."""
    criteria, gaps = [], []
    for line in criteria_section(path):
        m = CRITERION.match(line)
        if not m:
            gaps.append({"kind": "unparsable", "detail": {"file": str(path.name), "text": line}})
            continue
        text = m.group(3)
        removed = text.startswith("(removed)")
        criteria.append({"id": m.group(1), "text": text, "demo": bool(m.group(2)), "removed": removed, "tasks": [], "citations": []})
    seen = set()
    for c in criteria:
        if c["id"] in seen:
            gaps.append({"kind": "duplicate-criterion", "detail": {"criterion": c["id"]}})
        seen.add(c["id"])
    return criteria, gaps


TASK = re.compile(r"^### Task (\d+\w*)\b[^:\n]*:", re.M)
# A field's value runs on over indented continuation lines, as long lines are wrapped.
DELIVERS = re.compile(r"^- \*\*Delivers\*\*:\s*(.*(?:\n[ \t]+[^\s-].*)*)", re.M)
TOUCHES = re.compile(r"^- \*\*Touches\*\*:\s*(.*(?:\n[ \t]+[^\s-].*)*)", re.M)
TOUCH_MARK = re.compile(r"\s*\((new|removed)\)$")  # a Touches entry's kind of change; unmarked = changed
STARTED = re.compile(r"^- \*\*Started at\*\*:\s*`?([0-9a-f]{7,40})`?", re.M)
COMMIT = re.compile(r"^- \*\*Commit\*\*:\s*`?([0-9a-f]{7,40})`?", re.M)
GOAL_DONE = re.compile(r"^- \[x\] \*\*Goal\*\*", re.M)
ACCEPTANCE = re.compile(r"^- \*\*Acceptance\*\*:[^\n]*\n((?:[ \t]+\S[^\n]*\n?|[ \t]*\n)*)", re.M)


def demos_recorded(body):
    """Criteria an acceptance item names together with a filled-in Demo."""
    m = ACCEPTANCE.search(body)
    if not m:
        return set()
    items, current = [], None
    for line in m.group(1).splitlines():
        if re.match(r"\s+\d+\.\s", line) or re.match(r"\s+- \[[ x~]\]\s*\d+\.", line):
            current = [line]
            items.append(current)
        elif current is not None and line.strip():
            current.append(line)
    named = set()
    for item in items:
        text = " ".join(x.strip() for x in item)
        demo = text.split("**Demo**:", 1)
        if len(demo) == 2 and demo[1].strip():
            named |= set(re.findall(r"AC-\d+", demo[0]))
    return named


def read_tasks(spec_dir):
    """{task: {"delivers": [criterion ids] or None, "demos": {criterion ids}}}; None when no task file exists yet."""
    files = sorted(spec_dir.glob("tasks*.md"))
    if not files:
        return None
    delivered = {}
    for f in files:
        text = f.read_text()
        slice_name = f.stem[len("tasks-"):] if f.stem.startswith("tasks-") else None
        heads = list(TASK.finditer(text))
        for i, m in enumerate(heads):
            body = text[m.end(): heads[i + 1].start() if i + 1 < len(heads) else len(text)]
            n = m.group(1)
            key = (int(n) if n.isdigit() else n) if slice_name is None else f"{slice_name} {n}"
            line = DELIVERS.search(body)
            touches = TOUCHES.search(body)
            touches_line = " ".join(touches.group(1).split()) if touches else ""
            entries = [t.strip(" `") for t in touches_line.split(",") if t.strip(" `")]
            marks = {TOUCH_MARK.sub("", e).strip(" `"): m.group(1) for e in entries if (m := TOUCH_MARK.search(e))}
            started, finished = STARTED.search(body), COMMIT.search(body)
            delivered[key] = {"delivers": re.findall(r"AC-\d+", line.group(1)) if line else None,
                              "demos": demos_recorded(body), "file": f, "number": n,
                              "done": bool(GOAL_DONE.search(body)),
                              "touches": [TOUCH_MARK.sub("", e).strip(" `") for e in entries],
                              "touch_marks": marks,
                              "touches_line": touches_line,
                              "started": started.group(1) if started else None,
                              "commit": finished.group(1) if finished else None}
    return delivered


def git(cwd, *args):
    """Output of a git command, or None when git or the repository isn't there."""
    try:
        return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        return None


def ticking_commit(task_file, number):
    """The first commit in which the task's Goal checkbox reads [x], in the task file's own repository."""
    repo = task_file.parent
    log = git(repo, "log", "--reverse", "--format=%H", "--", task_file.name)
    for sha in (log or "").split():
        text = git(repo, "show", f"{sha}:./{task_file.name}")
        if text is None:
            continue
        heads = list(TASK.finditer(text))
        for i, m in enumerate(heads):
            if m.group(1) == number:
                body = text[m.end(): heads[i + 1].start() if i + 1 < len(heads) else len(text)]
                if GOAL_DONE.search(body):
                    return sha
    return None


def planned(root, touches):
    """Paths and directory prefixes a Touches line names; dotted modules resolve to their file."""
    paths, prefixes = set(), []
    for entry in touches:
        if entry.endswith("/"):
            prefixes.append(entry)
        elif "/" in entry or (root / entry).exists() or not re.fullmatch(r"[A-Za-z_]\w*(\.[A-Za-z_]\w*)+", entry):
            paths.add(entry)
        else:
            parts = entry.split(".")
            while parts:
                rel = "/".join(parts)
                for base in ("", "src/"):
                    for cand in (f"{base}{rel}.py", f"{base}{rel}/__init__.py"):
                        if (root / cand).exists() or len(parts) > 1:
                            paths.add(cand)
                    if (root / f"{base}{rel}").is_dir():
                        prefixes.append(f"{base}{rel}/")
                parts = parts[:-1] if len(parts) > 2 else []
            paths.add(entry)
    return paths, prefixes


def unplanned_gaps(root, delivered, spec):
    root_top = (git(root, "rev-parse", "--show-toplevel") or "").strip()
    gaps = []
    for key, t in delivered.items():
        if not t["done"]:
            continue
        spec_top = (git(t["file"].parent, "rev-parse", "--show-toplevel") or "").strip()
        same_repo = bool(root_top) and spec_top == root_top
        finish = ticking_commit(t["file"], t["number"]) if same_repo else t["commit"]
        if not t["started"] or not finish:
            missing = "no recorded start" if not t["started"] else ("no ticking commit found" if same_repo else "no Commit line")
            gaps.append({"kind": "unplanned-unchecked", "detail": {"task": key, "reason": missing}})
            continue
        log = commits_between(root, t["started"], finish)
        if log is None:
            gaps.append({"kind": "unplanned-unchecked", "detail": {"task": key, "reason": "commits not found in this repository"}})
            continue
        paths, prefixes = planned(root, t["touches"])
        changed = {}
        for sha, subject, files, _ in task_commits(log, spec, key, paths, prefixes):
            for f in files:
                changed.setdefault(f, []).append({"id": sha[:12], "subject": subject})
        for f, commits in sorted(changed.items()):
            if not is_planned(f, paths, prefixes):
                gaps.append({"kind": "unplanned", "detail": {"task": key, "file": f, "commits": commits}})
    return gaps


def commits_between(root, start, finish):
    """[(sha, subject, [changed files], [Task trailer values])] after start up to finish, oldest first.

    None when git can't list them.
    """
    log = git(root, "log", "--reverse", "--format=%x00%H%x09%s%x09%(trailers:key=Task,valueonly,separator=%x1f)",
              "--name-only", f"{start}..{finish}")
    if log is None:
        return None
    out = []
    for block in log.split("\0")[1:]:
        head, _, names = block.partition("\n")
        sha, subject, trailers = head.split("\t", 2)
        out.append((sha, subject, [f.strip() for f in names.split("\n") if f.strip()],
                    [v.strip() for v in trailers.split("\x1f") if v.strip()]))
    return out


def task_commits(log, spec, key, paths, prefixes):
    """The commits in a range that are the task's own work.

    Commits whose 'Task:' trailer names this spec and task, when any in the range does. Without such
    trailers (history from before them), every commit that changed a file the task names outside specs/;
    a commit that changed none of them is taken for other work.
    """
    tag = f"{spec} {key}"
    tagged = [c for c in log if tag in c[3]]
    if tagged:
        return tagged
    return [c for c in log if any(not f.startswith("specs/") and is_planned(f, paths, prefixes) for f in c[2])]


def is_planned(f, paths, prefixes):
    """Whether a changed file is one a task planned: named, under a named directory, or part of a spec."""
    return f.startswith("specs/") or f in paths or any(f.startswith(pre) for pre in prefixes)


def searched_files(root):
    """Files git tracks, minus specs and Markdown; without git, every file outside hidden directories."""
    try:
        out = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                             cwd=root, capture_output=True, text=True, check=True).stdout
        files = [f for f in out.split("\0") if f]
    except (OSError, subprocess.CalledProcessError):
        files = [str(p.relative_to(root)) for p in root.rglob("*")
                 if p.is_file() and not any(part.startswith(".") for part in p.relative_to(root).parts)]
    return sorted(f for f in files if not f.startswith("specs/") and not f.endswith(".md"))


def searchable_text(path):
    """A file's text, or None when it is too large, unreadable or binary (a NUL byte near its start).

    Recorded artefacts such as git bundles and compressed data contain 'AC:' by chance.
    """
    try:
        if path.stat().st_size > MAX_BYTES:
            return None
        data = path.read_bytes()
    except OSError:
        return None
    if b"\0" in data[:8192]:
        return None
    return data.decode(errors="ignore")


def citations(root):
    """Every citation in the project: (file, line, spec, criterion, pending)."""
    for rel in searched_files(root):
        text = searchable_text(root / rel)
        if text is None or "AC:" not in text:
            continue
        lines = text.splitlines()
        for i, line in enumerate(lines):
            for m in CITATION.finditer(line):
                window = lines[max(0, i - PENDING_REACH): i + 1]
                pending = any(PENDING.search(w) for w in window)
                for cid in re.findall(r"AC-\d+", m.group(2)):
                    yield rel, i + 1, m.group(1), cid, pending


def known_specs(root):
    specs = root / "specs"
    names = {p.name for p in specs.iterdir() if p.is_dir()}
    done = specs / "_completed"
    if done.is_dir():
        names |= {p.name for p in done.iterdir() if p.is_dir()}
    return names


READABLE_ENTRY = re.compile(r"[^\s()\[\];]+")
BACKTICKED = re.compile(r"`([^`]+)`")


def list_criteria(path):
    """Every line of the Acceptance criteria section, in order, with its number or None when it has none."""
    out = []
    for line in criteria_section(path):
        m = CRITERION.match(line)
        out.append({"id": m.group(1), "text": m.group(3)} if m else {"id": None, "text": line[2:].strip()})
    return out


def prose_citations(root):
    """Lines mentioning 'AC:' that are not a numbered citation: (file, line, text)."""
    out = []
    for rel in searched_files(root):
        text = searchable_text(root / rel)
        if text is None or "AC:" not in text:
            continue
        for i, line in enumerate(text.splitlines()):
            if "AC:" in line and not CITATION.search(line):
                out.append({"file": rel, "line": i + 1, "text": line.strip()})
    return out


def resolve_touches(root, entry, tracked):
    """A task's Touches line as paths ws-trace.py can read.

    A readable line (comma-separated entries without spaces or brackets) is kept as written. A prose
    line yields its backticked names, each resolved to a tracked file by exact path, a tracked
    directory, or else the one tracked file or directory it names from the right (`util.py`,
    `cards/bme280`, a module `pkg.mod` or a function in it, `pkg.mod.func`); the rest are unresolved,
    with the files it could name as candidates.
    """
    line = entry["touches_line"]
    if line and all(READABLE_ENTRY.fullmatch(e) for e in entry["touches"]):
        return {"readable": True, "line": line, "paths": entry["touches"], "unresolved": []}
    dirs = {f.rsplit("/", i)[0] + "/" for f in tracked for i in range(1, f.count("/") + 1)}
    paths, unresolved = [], []
    for name in dict.fromkeys(BACKTICKED.findall(line)):
        if name in tracked or (name.endswith("/") and name in dirs):
            paths.append(name)
            continue
        candidates = named_from_the_right(name, tracked, dirs)
        if len(candidates) == 1:
            paths.append(candidates[0])
        else:
            unresolved.append({"name": name, "candidates": candidates})
    return {"readable": False, "line": line, "paths": paths, "unresolved": unresolved}


MODULE = re.compile(r"[A-Za-z_]\w*(\.[A-Za-z_]\w*)+")


def named_from_the_right(name, tracked, dirs):
    """Tracked files and directories whose path ends with the name, or with it plus '.py'.

    A dotted name that matches nothing as written is read as a Python module, `pkg.mod` as
    `pkg/mod.py` or `pkg/mod/`, dropping trailing parts (a function or class in the module) down to
    two.
    """
    def ending(form):
        form = form.rstrip("/")
        files = {f for f in tracked if f == form or f.endswith("/" + form) or f == form + ".py"
                 or f.endswith("/" + form + ".py")}
        return sorted(files | {d for d in dirs if d == form + "/" or d.endswith("/" + form + "/")})
    found = ending(name)
    if found or not MODULE.fullmatch(name):
        return found
    parts = name.split(".")
    for n in range(len(parts), 1, -1):
        found = ending("/".join(parts[:n]))
        if found:
            return found
    return []


def retrofit_task(root, spec, key, entry, tracked):
    """What a task needs written: resolved Touches paths, and for a finished task its start and finish."""
    touches = resolve_touches(root, entry, tracked)
    facts = {"task": key, "done": entry["done"], "delivers": entry["delivers"], "touches": touches,
             "start": None, "start_recorded": False, "first_own_commit": None, "finish": None,
             "unplanned_commits": [], "note": None}
    if not entry["done"]:
        return facts
    root_top = (git(root, "rev-parse", "--show-toplevel") or "").strip()
    spec_top = (git(entry["file"].parent, "rev-parse", "--show-toplevel") or "").strip()
    if not root_top or spec_top != root_top:
        facts["note"] = "the task file lives in another repository than the code"
        return facts
    finish = ticking_commit(entry["file"], entry["number"])
    if not finish:
        facts["note"] = "no commit ticked the task's checkbox"
        return facts
    facts["finish"] = finish
    paths, prefixes = planned(root, touches["paths"])
    if entry["started"]:
        facts.update(start=entry["started"], start_recorded=True)
    else:
        created = (git(entry["file"].parent, "log", "--diff-filter=A", "--format=%H", "--", entry["file"].name) or "").split()
        log = commits_between(root, created[-1], finish) if created else None
        mine = task_commits(log or [], spec, key, paths, prefixes)
        first = (mine[0][0], mine[0][1]) if mine else None
        if first is None:
            facts["note"] = "no commit after the task file was created changed a file its Touches line names"
            return facts
        facts["first_own_commit"] = {"id": first[0][:12], "subject": first[1]}
        facts["start"] = (git(root, "rev-parse", f"{first[0]}^") or "").strip() or None
    for sha, subject, files, _ in task_commits(commits_between(root, facts["start"], finish) or [], spec, key, paths, prefixes):
        stray = [f for f in files if not is_planned(f, paths, prefixes)]
        if stray:
            facts["unplanned_commits"].append({"id": sha[:12], "subject": subject, "files": stray})
    return facts


def retrofit(spec_dir, root):
    """The facts /ws.refine writes from when it brings a spec with finished work under traceability."""
    tracked = set(searched_files(root)) | set((git(root, "ls-files") or "").split("\n")) - {""}
    delivered = read_tasks(spec_dir) or {}
    return {"criteria": list_criteria(spec_dir / "requirements.md"),
            "citations": prose_citations(root),
            "tasks": [retrofit_task(root, spec_dir.name, key, entry, tracked) for key, entry in delivered.items()]}


def main(argv):
    args = argv[1:]
    task_arg = None
    retrofit_mode = "--retrofit" in args
    if retrofit_mode:
        args.remove("--retrofit")
    if len(args) == 3 and args[1] == "--task" and not retrofit_mode:
        task_arg = args[2]
        args = args[:1]
    if len(args) != 1:
        fail("usage: python3 ws-trace.py <spec-dir> [--task N | --retrofit]")
    # Not resolve(): specs/ may be a link into another repository, and the tests live in this one.
    spec_dir = Path(args[0]).absolute()
    req = spec_dir / "requirements.md"
    if not req.is_file():
        fail(f"no requirements.md in {spec_dir}")
    root = project_root(spec_dir)
    name = spec_dir.name
    criteria, gaps = read_criteria(req)
    by_id = {c["id"]: c for c in criteria}
    specs = known_specs(root)

    for rel, line, spec, cid, pending in citations(root):
        if spec not in specs:
            gaps.append({"kind": "unknown-citation", "detail": {"file": rel, "line": line, "spec": spec, "criterion": cid}})
            continue
        if spec != name:
            continue
        c = by_id.get(cid)
        if c is None:
            gaps.append({"kind": "unknown-citation", "detail": {"file": rel, "line": line, "spec": spec, "criterion": cid}})
            continue
        c["citations"].append({"file": rel, "line": line, "pending": pending})
        if c["removed"]:
            gaps.append({"kind": "removed-citation", "detail": {"file": rel, "line": line, "criterion": cid}})
        elif pending:
            gaps.append({"kind": "pending-citation", "detail": {"file": rel, "line": line, "criterion": cid}})

    delivered = read_tasks(spec_dir)
    if delivered is not None:
        for task, entry in delivered.items():
            ids = entry["delivers"]
            if ids is None:
                gaps.append({"kind": "no-delivers-line", "detail": {"task": task}})
                continue
            for cid in ids:
                if cid in by_id:
                    if task not in by_id[cid]["tasks"]:
                        by_id[cid]["tasks"].append(task)
                else:
                    gaps.append({"kind": "unknown-delivered", "detail": {"task": task, "criterion": cid}})
        for c in criteria:
            if not c["removed"] and not c["tasks"]:
                gaps.append({"kind": "undelivered", "detail": {"criterion": c["id"]}})
        gaps += unplanned_gaps(root, delivered, name)

    for c in criteria:
        if not c["removed"] and not c["demo"] and not any(not x["pending"] for x in c["citations"]):
            gaps.append({"kind": "uncited", "detail": {"criterion": c["id"]}})

    report = {"spec": name, "criteria": criteria, "gaps": gaps}
    if retrofit_mode:
        report["retrofit"] = retrofit(spec_dir, root)
    if task_arg is not None:
        report = gate(report, delivered or {}, task_arg, root)
    json.dump(report, sys.stdout, indent=1)
    print()
    if task_arg is not None and report["task"]["blocking"]:
        sys.exit(1)


def gate(report, delivered, task_arg, root):
    """The report narrowed to one task, with what blocks its completion."""
    key = int(task_arg) if task_arg.isdigit() else task_arg
    if key not in delivered:
        fail(f"no task {task_arg} in the task file")
    entry = delivered[key]
    if entry["delivers"] is None:
        fail(f"task {task_arg} has no Delivers line, so its criteria can't be checked")
    mine = [c for c in report["criteria"] if c["id"] in entry["delivers"]]
    blocking = []
    for c in mine:
        if c["demo"]:
            if c["id"] not in entry["demos"]:
                blocking.append({"criterion": c["id"], "reason": "no recorded demo"})
        elif not c["citations"]:
            blocking.append({"criterion": c["id"], "reason": "no citing test"})
        elif all(x["pending"] for x in c["citations"]):
            blocking.append({"criterion": c["id"], "reason": "only placeholder tests cite it"})
    ids = {c["id"] for c in mine}
    gaps = [g for g in report["gaps"] if g["detail"].get("criterion") in ids or g["detail"].get("task") == key]
    task = {"id": key, "blocking": blocking, **own_files(root, report["spec"], key, entry)}
    return {"spec": report["spec"], "criteria": mine, "gaps": gaps, "task": task}


def own_files(root, spec, key, entry):
    """{"files": [...]} the task's own commits changed since its start, or an empty list and a note."""
    if not entry["started"]:
        return {"files": [], "files_note": "the task has no Started at line, so its own commits can't be found"}
    log = commits_between(root, entry["started"], "HEAD")
    if log is None:
        return {"files": [], "files_note": f"commit {entry['started']} not found in this repository"}
    paths, prefixes = planned(root, entry["touches"])
    return {"files": sorted({f for _, _, files, _ in task_commits(log, spec, key, paths, prefixes) for f in files})}


if __name__ == "__main__":
    main(sys.argv)
