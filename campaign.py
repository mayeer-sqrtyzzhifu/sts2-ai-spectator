"""Measure a frozen first-fight skill against the same continuation policy through the end of each run."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
import sys

from prepare import ROOT
from rsi import fingerprint, read, save, seeds


def trial(seed, library):
    args = [sys.executable, str(ROOT/"run.py"), "play", "--policy","baseline",
            "--seed",seed,"--max-steps","900"]
    if library:
        args.extend(["--library",str(library)])
    result = subprocess.run(args,cwd=ROOT,stdout=subprocess.PIPE,encoding="utf8")
    directory = Path(result.stdout.splitlines()[0])
    summary = read(directory/"summary.json")
    opening = None
    encounters = set()
    with (directory/"events.jsonl").open(encoding="utf8") as f:
        for e in map(json.loads,f):
            s = e.get("observation",{})
            if s.get("decision") == "combat_play":
                if opening is None:
                    opening = fingerprint(s)
                encounters.add((s["context"]["act"],s["context"]["floor"]))
    return dict(**summary,run=directory.name,opening=opening,encounters_entered=len(encounters))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("library",type=Path)
    cli.add_argument("destination",type=Path)
    cli.add_argument("--cohort",required=True)
    args = cli.parse_args()
    args.destination.mkdir(parents=True,exist_ok=False)
    group = seeds(args.cohort,"campaign",8)
    learned = args.library.resolve()
    save(args.destination/"plan.json",dict(seeds=group,library=read(learned/"library.json"),
         endpoints=["terminal outcome","act","floor","encounters entered"],budget=900))
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [(pool.submit(trial,s,None),pool.submit(trial,s,learned)) for s in group]
        rows = []
        for a,b in futures:
            left,right=a.result(),b.result()
            ok = bool(left["opening"] and left["opening"]==right["opening"] and
                      {left["outcome"],right["outcome"]} <= {"victory","defeat"})
            rows.append(dict(baseline=left,skill=right,complete_pair=ok))
            save(args.destination/"campaign.json",rows)
    print(json.dumps([(r["complete_pair"],r["baseline"]["floor"],r["skill"]["floor"]) for r in rows]))
