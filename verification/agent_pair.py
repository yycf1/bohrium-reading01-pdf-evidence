"""Run one pair with the same prompt and local Codex CLI configuration."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shutil
import subprocess
import time

ROOT = Path(__file__).resolve().parents[1]
PROMPT = ("Complete the PDF reading task in task.md using case.json. Save result.json in this folder. "
          "Use only the files here and local PDF tools. If a submitted Skill is present in skill/, "
          "follow its SKILL.md. Verify the actual evidence. Report your result briefly.")


def evaluate(root, source, mode, sandbox, model=None, timeout=900):
    directory = root/mode
    directory.mkdir(parents=True,exist_ok=False)
    materials = [source/"task.md", source/"case.json", *sorted(source.glob("*.pdf"))]
    if len(materials) < 3:
        raise ValueError(f"no PDF in {source}")
    for material in materials:
        shutil.copyfile(material, directory/material.name)
    if mode=="skill":
        shutil.copytree(ROOT/"submission", directory/"skill", ignore=shutil.ignore_patterns("__pycache__"))
    trace = root/(mode+".jsonl")
    start = time.monotonic()
    command = ["codex", "exec", "--ephemeral", "--skip-git-repo-check", "--sandbox", sandbox, "--json"]
    if model:
        command.extend(["--model", model])
    with trace.open("wb") as stdout, (root/(mode+".stderr")).open("wb") as stderr:
        try:
            exit_code = subprocess.run([*command, PROMPT], cwd=directory, stdout=stdout, stderr=stderr,
                                       timeout=timeout).returncode
        except subprocess.TimeoutExpired:
            exit_code = None
    events=[json.loads(s) for s in trace.read_text(encoding="utf-8-sig").splitlines() if s]
    final = next((e for e in reversed(events) if e.get("type") in ("turn.completed", "turn.failed")), {})
    return {"elapsed_s": round(time.monotonic()-start, 2), "exit_code": exit_code,
            "finished": exit_code == 0 and final.get("type") == "turn.completed" and (directory/"result.json").is_file(),
            "termination": final.get("type", "timeout" if exit_code is None else "no terminal event"),
            "usage": final.get("usage"), "reason": (final.get("error") or {}).get("message"),
            "command_events": sum(e.get("type")=="item.completed"
                                  and e.get("item",{}).get("type")=="command_execution" for e in events)}


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("input",type=Path)
    p.add_argument("output",type=Path)
    p.add_argument("--sandbox",default="workspace-write",choices=["workspace-write","danger-full-access"])
    p.add_argument("--model", help="optional common model override")
    p.add_argument("--timeout", type=int, default=900, help="wall-clock limit in seconds for each run")
    args=p.parse_args()
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs={m:pool.submit(evaluate,args.output.resolve(),args.input.resolve(),m,args.sandbox,args.model,args.timeout)
              for m in ("baseline","skill")}
        results={m:job.result() for m,job in jobs.items()}
    (args.output/"timing.json").write_text(json.dumps(results,indent=2),encoding="utf-8")
    print(json.dumps(results))
