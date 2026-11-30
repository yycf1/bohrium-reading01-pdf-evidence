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


def evaluate(root, source, mode, sandbox):
    directory = root/mode
    directory.mkdir(parents=True,exist_ok=False)
    for name in ("task.md","case.json","optics.pdf"):
        shutil.copyfile(source/name,directory/name)
    if mode=="skill":
        shutil.copytree(ROOT/"submission",directory/"skill")
    trace = root/(mode+".jsonl")
    start = time.monotonic()
    with trace.open("wb") as stdout, (root/(mode+".stderr")).open("wb") as stderr:
        result = subprocess.run(["codex","exec","--ephemeral","--skip-git-repo-check","--sandbox",sandbox,
                                 "--json",PROMPT], cwd=directory, stdout=stdout, stderr=stderr,timeout=900)
    if result.returncode or not (directory/"result.json").is_file():
        raise RuntimeError(f"agent run failed: {mode}, see {trace}")
    events=[json.loads(s) for s in trace.read_text(encoding="utf-8-sig").splitlines() if s]
    return {"elapsed_s":round(time.monotonic()-start,2),"command_events":sum(e.get("type")=="item.completed"
            and e.get("item",{}).get("type")=="command_execution" for e in events)}


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("input",type=Path)
    p.add_argument("output",type=Path)
    p.add_argument("--sandbox",default="workspace-write",choices=["workspace-write","danger-full-access"])
    args=p.parse_args()
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs={m:pool.submit(evaluate,args.output.resolve(),args.input.resolve(),m,args.sandbox)
              for m in ("baseline","skill")}
        results={m:job.result() for m,job in jobs.items()}
    (args.output/"timing.json").write_text(json.dumps(results,indent=2),encoding="utf-8")
    print(json.dumps(results))
