"""Interpreter self-heal, capability probe and input discovery.

The platform sandbox cannot be inspected from outside (which Python has pymupdf, which CLIs exist), so
the skill probes at runtime and degrades honestly instead of assuming. Stdlib only; nothing here is
fatal: every failure is reported and the caller continues on a lower tier.
"""
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REEXEC_FLAG = "READING01_REEXEC"
HEAL_INFO = "READING01_HEAL_INFO"
CANDIDATE_INTERPRETERS = ("python3", "python", "/usr/bin/python3", "/usr/local/bin/python3",
                          "/opt/conda/bin/python", "/opt/conda/bin/python3")
CLI_TOOLS = ("pdftotext", "pdftohtml", "pdftoppm", "pdfinfo", "tesseract", "mutool")
SKIP_DIRS = {"__pycache__", ".git", "node_modules", ".venv", "venv"}
SCAN_LIMIT = 20000
PDF_MAGIC = b"%PDF-"


def read_text(path):
    """utf-8-sig tolerant read: case.json and task.md from the platform carry a BOM now and then."""
    return Path(path).read_text(encoding="utf-8-sig", errors="replace")


def load_json(path):
    return json.loads(read_text(path))


def has_module(name):
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def ensure_pymupdf(work=None):
    """Make `import pymupdf` work in this process, or restart on an interpreter that has it.

    Order: already importable -> nothing to do. A sibling interpreter has it -> os.execv into it,
    once, guarded by an env flag. Otherwise a bounded wheel install into <work>/pylibs (45 s hard
    cap, no retries). Failures are returned, never raised: the caller falls back to Poppler and the
    result reports the real tier. exec restarts this exact command line; the outcome of the earlier
    attempt travels in HEAL_INFO so the restarted process reports it instead of looping.
    """
    previous = os.environ.get(HEAL_INFO)
    if previous:
        try:
            return json.loads(previous)
        except ValueError:
            pass
    if has_module("pymupdf"):
        return {"action": "available"}
    me = os.path.normcase(os.path.abspath(sys.executable))
    tried = []
    for name in CANDIDATE_INTERPRETERS:
        exe = shutil.which(name)
        if not exe or os.path.normcase(os.path.abspath(exe)) == me:
            continue
        tried.append(exe)
        if not _imports_pymupdf(exe):
            continue
        report = {"action": "delegate" if os.name == "nt" else "exec", "interpreter": exe,
                  "replaced": sys.executable, "tried": tried}
        env = dict(os.environ, **{REEXEC_FLAG: "1", HEAL_INFO: json.dumps(report)})
        argv = [exe] + sys.argv  # sys.argv[0] is this script; the sibling runs it unchanged
        try:
            if os.name == "nt":  # os.execve segfaults on Windows; run the sibling and mirror its exit code
                sys.exit(subprocess.run(argv, env=env).returncode)
            os.execve(exe, argv, env)
        except OSError as err:  # keep going; the pip install below is the next resort
            report["exec_error"] = str(err)
            return report
    if os.environ.get(REEXEC_FLAG) == "1":
        return {"action": "failed", "reason": "no sibling interpreter imports pymupdf",
                "tried": tried}
    target = _pylibs_dir(work)
    report = {"action": "failed", "reason": "no sibling interpreter has pymupdf", "tried": tried}
    try:
        target.mkdir(parents=True, exist_ok=True)
        t0 = time.monotonic()
        r = subprocess.run([sys.executable, "-m", "pip", "install", "--only-binary", ":all:",
                            "--target", str(target), "--timeout", "15", "--retries", "0", "--no-input",
                            "--disable-pip-version-check", "pymupdf"],
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=45)
        tail = r.stdout.decode("utf-8", "replace").strip().splitlines()[-3:]
        if r.returncode == 0:
            sys.path.insert(0, str(target))
            importlib.invalidate_caches()
            if has_module("pymupdf"):
                report = {"action": "installed", "target": str(target),
                          "seconds": round(time.monotonic()-t0, 1)}
            else:
                report = {"action": "failed", "reason": "pip succeeded but pymupdf still not importable",
                          "detail": tail}
        else:
            report = {"action": "failed", "reason": f"pip exit {r.returncode}", "detail": tail}
    except (OSError, subprocess.TimeoutExpired) as err:
        report = {"action": "failed", "reason": f"pip install did not finish: {err}"}
    return report


def _imports_pymupdf(exe):
    try:
        r = subprocess.run([str(exe), "-c", "import pymupdf"], stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=10)
        return r.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _pylibs_dir(work):
    base = Path(work) if work else Path(os.environ.get("READING01_WORK", "/app/work"))
    if not work and not (base.is_dir() or _writable_parent(base)):
        return Path(tempfile.gettempdir())/"reading01-pylibs"
    return base/"pylibs"


def _writable_parent(path):
    try:
        path.mkdir(parents=True, exist_ok=True)
        return True
    except OSError:
        return False


def probe(work=None, heal=False):
    """Capability snapshot for result.json's runtime section. Tier: pymupdf > poppler > basic."""
    if heal:
        self_heal = ensure_pymupdf(work)
    else:
        self_heal = {"action": "available"} if has_module("pymupdf") else {"action": "skipped"}
    version = None
    if has_module("pymupdf"):
        try:
            import pymupdf
            version = getattr(pymupdf, "__version__", None) or getattr(pymupdf, "VersionBind", None)
        except Exception as err:  # a broken install must not pass as the pymupdf tier
            version = None
            self_heal["import_error"] = str(err)
    tools = {name: shutil.which(name) for name in CLI_TOOLS}
    tier = "pymupdf" if version else ("poppler" if tools["pdftotext"] or tools["pdftohtml"] else "basic")
    return {"tier": tier, "python": {"version": sys.version.split()[0], "executable": sys.executable},
            "pymupdf_version": version, "cli": tools, "self_heal": self_heal}


def is_pdf(path):
    try:
        with open(path, "rb") as f:
            return PDF_MAGIC in f.read(2048)
    except OSError:
        return False


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from _strings(v)
    elif isinstance(value, list):
        for v in value:
            yield from _strings(v)


def task_named_pdfs(task, found):
    """PDFs the task text itself names (file.pdf tokens, or `quoted` stems), in order of appearance."""
    hits, by_name, by_stem = [], {p.name.lower(): p for p in found}, {p.stem.lower(): p for p in found}
    for token in re.findall(r"[\w.\-]+\.pdf", task or "", re.I):
        p = by_name.get(token.lower())
        if p and p not in hits:
            hits.append(p)
    for stem in re.findall(r"[`\"]([\w.\- ]+)[`\"]", task or ""):
        p = by_stem.get(stem.strip().lower())
        if p and p not in hits:
            hits.append(p)
    return hits


def discover_inputs(case_path, task="", roots=()):
    """Every real PDF near the case: recursive, case-insensitive, magic-byte checked.

    The old lookup saw only `*.pdf` directly next to case.json, so materials/ subfolders, .PDF
    spellings and files named only inside case.json were missed. Order: task-named, named in
    case.json, then the rest (path-sorted, deterministic). Non-PDFs wearing a .pdf name are
    rejected with a reason instead of poisoning the index.
    """
    case_path = Path(case_path)
    case, warnings = {}, []
    if case_path.is_file():
        try:
            case = load_json(case_path)
        except (OSError, ValueError) as err:
            warnings.append(f"case file unreadable: {err}")
    base = case_path.parent if case_path.is_file() else case_path
    scan_roots = [base] + [Path(r) for r in roots]
    for default in (Path("/input"),):
        if default.is_dir() and default != base and default not in scan_roots:
            scan_roots.append(default)
    found, rejected, seen, scanned, hit_limit = [], [], set(), 0, False
    for root in scan_roots:
        if hit_limit or not root.is_dir():
            continue
        for cur, dirs, files in os.walk(root):
            dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
            for name in sorted(files):
                scanned += 1
                if scanned > SCAN_LIMIT:
                    warnings.append(f"scan stopped at {SCAN_LIMIT} files under {root}")
                    hit_limit = True
                    break
                path = Path(cur)/name
                key = os.path.normcase(str(path))
                if key in seen or not name.lower().endswith(".pdf"):
                    continue
                seen.add(key)
                if is_pdf(path):
                    found.append(path)
                else:
                    rejected.append({"path": str(path), "reason": ".pdf name but no %PDF- magic bytes"})
            if hit_limit:
                break
    case_named = []
    for value in _strings(case):
        text_value = (value or "").strip()
        if not text_value or len(text_value) > 400:
            continue
        looks_path = text_value.lower().endswith(".pdf") or "/" in text_value or "\\" in text_value
        if not looks_path:
            continue
        resolved = None
        for base_dir in [base] + scan_roots:
            candidate = base_dir/text_value
            if candidate.is_file() and is_pdf(candidate):
                resolved = candidate
                break
        if resolved:
            if resolved not in case_named and resolved not in found:
                found.append(resolved)  # named in case.json but outside the scanned roots
            if resolved not in case_named:
                case_named.append(resolved)
        elif text_value.lower().endswith(".pdf"):
            warnings.append(f"case.json names {text_value!r} but no such PDF was found")
    named = task_named_pdfs(task, found)
    rest = sorted((p for p in found if p not in named and p not in case_named), key=lambda p: str(p).lower())
    return {"pdfs": named + [p for p in case_named if p not in named] + rest,
            "task_named": [p.name for p in named], "case_named": [p.name for p in case_named],
            "rejected": rejected, "warnings": warnings, "scanned_files": scanned,
            "roots": [str(r) for r in scan_roots]}


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    import argparse
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)
    pp = sub.add_parser("probe", help="capability snapshot; --heal also fixes the interpreter")
    pp.add_argument("--work", type=Path, help="work dir for the pip --target fallback (default /app/work)")
    pp.add_argument("--heal", action="store_true", help="find or install pymupdf (may re-exec this command)")
    pd = sub.add_parser("discover", help="find every real PDF around the case file")
    pd.add_argument("case", type=Path, help="case.json (or a directory to scan)")
    pd.add_argument("--task", type=Path, help="task.md to honour for task-named PDFs")
    pd.add_argument("--root", type=Path, action="append", default=[], help="extra directory to scan")
    args = p.parse_args()
    if args.cmd == "probe":
        print(json.dumps(probe(args.work, args.heal), ensure_ascii=False, indent=1))
    else:
        task = read_text(args.task) if args.task and args.task.is_file() else ""
        print(json.dumps(discover_inputs(args.case, task, args.root), ensure_ascii=False, indent=1, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main() or 0)
