#!/usr/bin/env python3
"""Report a spec's criteria with the tests citing them, and every gap in those links.

Usage: python3 ws-trace.py <spec-dir>

Reads the spec's requirements.md, the Delivers lines in its task file (tasks.md, or tasks-<slice>.md
in a multi-slice spec), and searches the project's files for test comments citing a
criterion as `AC: <spec> AC-n` (several at once: `AC: <spec> AC-1, AC-3`). Prints JSON:

  {"spec": name,
   "criteria": [{"id", "text", "demo", "removed", "tasks", "citations": [{"file", "line", "pending"}]}],
   "gaps": [{"kind", "detail"}]}

Gap kinds: uncited, pending-citation, unknown-citation, removed-citation, duplicate-criterion,
unparsable, undelivered, no-delivers-line, unknown-delivered. A task is its number in tasks.md, or
'<slice> <number>' in tasks-<slice>.md. Exit 0 with a report; exit 2 when the spec can't be read.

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


def read_criteria(path):
    """Criteria from the Acceptance criteria section, plus gaps for lines that don't parse."""
    criteria, gaps, inside = [], [], False
    for line in path.read_text().splitlines():
        if line.startswith("#"):
            inside = line.lstrip("#").strip().lower().startswith("acceptance criteria")
            continue
        if not inside or not line.startswith("- "):
            continue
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
DELIVERS = re.compile(r"^- \*\*Delivers\*\*:\s*(.*)$", re.M)


def read_tasks(spec_dir):
    """{task: [criterion ids]} from the Delivers lines; None when no task file exists yet."""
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
            delivered[key] = re.findall(r"AC-\d+", line.group(1)) if line else None
    return delivered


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


def citations(root):
    """Every citation in the project: (file, line, spec, criterion, pending)."""
    for rel in searched_files(root):
        path = root / rel
        try:
            if path.stat().st_size > MAX_BYTES:
                continue
            text = path.read_text(errors="ignore")
        except OSError:
            continue
        if "AC:" not in text:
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


def main(argv):
    if len(argv) != 2:
        fail("usage: python3 ws-trace.py <spec-dir>")
    # Not resolve(): specs/ may be a link into another repository, and the tests live in this one.
    spec_dir = Path(argv[1]).absolute()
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
        for task, ids in delivered.items():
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

    for c in criteria:
        if not c["removed"] and not c["demo"] and not any(not x["pending"] for x in c["citations"]):
            gaps.append({"kind": "uncited", "detail": {"criterion": c["id"]}})

    json.dump({"spec": name, "criteria": criteria, "gaps": gaps}, sys.stdout, indent=1)
    print()


if __name__ == "__main__":
    main(sys.argv)
