"""Learn a bounded game skill by paired experiments on separate discovery, gate and audit seeds."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import gzip
import hashlib
import json
from pathlib import Path
from statistics import mean
from time import monotonic
from uuid import uuid4

from game_skills import RULES, FirstEncounter, choose, library, offers, validate, version
from prepare import CACHE, ROOT
from run import api_config, api_decision, dump, observation
from spire import Spire, actions, baseline, command_for


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def save(path, value):
    tmp = path.with_name(path.name + "." + uuid4().hex + ".tmp")
    tmp.write_text(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf8")
    tmp.replace(path)


def fingerprint(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def seeds(cohort, group, n):
    return [fingerprint([cohort, group, i])[:12].upper() for i in range(n)]


def simulate(root, seed, rules):
    vid = version(rules)
    dest = root / "trials" / vid
    dest.mkdir(exist_ok=True, parents=True)
    scope = FirstEncounter()
    opportunities = Counter()
    switched = Counter()
    result = dict(seed=seed, version=vid, steps=0, result="limit", opportunities=opportunities,
                  changed=switched, skill_hits=0, start_hash=None, hp=None)
    with gzip.open(dest / (seed + ".jsonl.gz"), "xt", encoding="utf8") as log, (
            dest / (seed + ".log")).open("x", encoding="utf8") as err:
        try:
            with Spire(err) as game:
                cmd = {"cmd":"start_run", "seed":seed, "character":"Ironclad", "ascension":0}
                rule = None
                for step in range(101):
                    t = monotonic()
                    log.write(dump({"step":step, "send":cmd, "skill":rule}) + "\n")
                    state = game.call(cmd)
                    log.write(dump({"step":step, "receipt":observation(state), "type":state.get("type"),
                                    "ms":round((monotonic()-t)*1000, 2)}) + "\n")
                    if state.get("type") != "decision":
                        raise ValueError(str(state.get("message", "Unexpected engine reply")))
                    result.update(steps=step, hp=state["player"]["hp"])
                    phase = state["decision"]
                    scoped = scope.observe(state)
                    if scoped and result["start_hash"] is None:
                        result["start_hash"] = fingerprint(observation(state))
                    if phase == "game_over" or (scope.closed and phase in {"map_select", "card_reward"}):
                        result["result"] = "defeat" if phase == "game_over" and not state.get("victory") else "won"
                        break
                    choices = actions(state)
                    default = baseline(state, choices)
                    possible = offers(state, choices) if scoped else {}
                    opportunities.update(k for k, i in possible.items() if i != default["choice"])
                    rule, reply = choose(rules, possible)
                    if rule:
                        result["skill_hits"] += 1
                        if reply != default:
                            switched[rule] += 1
                    cmd = command_for(reply or default, choices, state)
        except (OSError, RuntimeError, ValueError, TypeError, KeyError, IndexError) as exc:
            result.update(result="error", error=str(exc))
    save(dest / (seed + ".json"), result)
    return result


def paired(before, after):
    if not before or len(after) != len(before):
        raise ValueError("Incomplete comparison")
    for a,b in zip(before, after):
        if (a["seed"] != b["seed"] or not a["start_hash"] or a["start_hash"] != b["start_hash"]
                or {a["result"], b["result"]} - {"won", "defeat"}):
            raise ValueError("Incomplete or unmatched seed " + a["seed"])
    delta = [b["hp"]-a["hp"] for a,b in zip(before, after)]
    return dict(n=len(delta), hp_delta=delta, mean_hp=mean(delta), better=sum(d>0 for d in delta),
                worse=sum(d<0 for d in delta), worst=min(delta),
                lost_wins=sum(a["result"]=="won" and b["result"]!="won" for a,b in zip(before,after)),
                changed_seeds=sum(bool(b["changed"]) for b in after))


def passes(p):
    return (p["n"] >= 8 and not p["lost_wins"] and p["mean_hp"] >= 1
            and p["better"] > p["worse"] and p["worst"] >= -12 and p["changed_seeds"] >= 4)


def propose(parent, data, config, root, number, archive, feedback):
    counts = Counter()
    for row in data:
        counts.update(row["opportunities"])
    extensions = [r for r in counts if r not in parent and counts[r] > 0]
    candidates = [[r, *parent] for r in sorted(extensions)]
    if parent:
        for k in range(len(parent)):
            if counts[parent[k]]:
                candidates.append(parent[:k] + parent[k+1:])
    if config or archive:
        prompt = ('Propose one priority list for the first encounter from the supplied observations. '
                  'Use only the supplied rule names, at most once each. Return JSON {"rules":[...]}.')
        payload = dict(incumbent=parent, opportunities=counts, rules=RULES,
                       trials=[{k:v for k,v in t.items() if k not in {"seed","start_hash"}} for t in data])
        if archive:
            previous = read(archive / f"proposal-{number}.json")
            if "earlier_rounds" in previous["payload"]:
                payload["earlier_rounds"] = feedback
            if previous["payload"] != payload:
                raise ValueError("Archived proposal used different discovery evidence")
            content = previous["output"]
            save(root / f"proposal-{number}.json", dict(payload=payload, output=content,
                 replayed_from=str(archive), usage={}, ms=0))
        else:
            payload["earlier_rounds"] = feedback
            started = monotonic()
            content, usage, receipt = api_decision(config, payload, False, prompt)
            save(root / f"proposal-{number}.json", dict(payload=payload, output=content, usage=usage,
                 receipt=receipt, ms=round((monotonic()-started)*1000)))
        candidate = validate(json.loads(content)["rules"])
        if candidate and candidate != parent and candidate not in candidates:
            candidates.append(candidate)
    return candidates


def experiment(args):
    root = args.directory
    config = api_config() if args.proposer == "api" else None
    root.mkdir(parents=True, exist_ok=False)
    build = read(CACHE / "build.json")
    groups = {"audit":seeds(args.cohort, "audit", 12)}
    for i in range(1,args.rounds+1):
        for name, n in [("learn",5),("gate",8)]:
            groups[f"{name}{i}"] = seeds(args.cohort, f"{name}{i}", n)
    all_seeds = [s for group in groups.values() for s in group]
    if len(set(all_seeds)) != len(all_seeds):
        raise ValueError("Seed collision")
    initial = []
    versions = {version([]):dict(rules=[], parent=None)}
    used = set()
    feedback = []
    counterexamples = {}
    if args.from_library:
        initial, _ = library(args.from_library, build)
        source = read(args.from_library / "library.json")
        prior = read(args.from_library / "manifest.json")
        used = set(prior.get("ancestor_seeds",[]))
        used.update(s for g in prior["groups"].values() for s in g)
        if used.intersection(all_seeds):
            raise ValueError("Continuation requires a fresh cohort")
        versions = source["versions"]
        feedback = read(args.from_library / "rounds.json")
        counterexamples.update(source.get("counterexamples",{}))
        for record in feedback:
            g = record.get("gate",{})
            if g and (g["lost_wins"] or g["worst"] < -12):
                pair = version(record["parent"]) + "/" + version(record["winner"])
                counterexamples[pair] = dict(round=record["round"], gate=g)
    save(root / "manifest.json", dict(build=build, groups=groups, proposer="archive" if args.proposal_archive else args.proposer, rules=RULES,
         initial=initial, ancestor_seeds=sorted(used), previous=str(args.from_library) if args.from_library else None,
         hashes={n:hashlib.sha256((ROOT/n).read_bytes()).hexdigest() for n in ["rsi.py","run.py","spire.py","game_skills.py"]},
         gate="n>=8, no win lost, mean paired HP>=1, more gains than losses, worst>=-12, changed seeds>=4",
         endpoint="HP after first encounter; same opening state; baseline for out-of-scope decisions"))
    parent = initial
    history = []
    cache = {}
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        def evaluate(rules, group):
            requested = groups[group]
            missing = [s for s in requested if (version(rules), s) not in cache]
            for row in pool.map(lambda s: simulate(root, s, rules), missing):
                cache[(version(rules),row["seed"])] = row
            return [cache[(version(rules),s)] for s in requested]

        for i in range(1,args.rounds+1):
            learn, gate = f"learn{i}", f"gate{i}"
            reference = evaluate(parent, learn)
            recent = [{k:r[k] for k in ("winner","accepted","gate") if k in r} for r in (feedback + history)[-3:]]
            options = propose(parent, reference, config, root, i, args.proposal_archive, recent)
            rows = []
            for candidate in options:
                rows.append(dict(rules=candidate, train=paired(reference, evaluate(candidate, learn))))
            record = dict(round=i, parent=parent, candidates=rows, accepted=False)
            if rows:
                best = max(rows, key=lambda x:(-x["train"]["lost_wins"],x["train"]["mean_hp"],-len(x["rules"])))
                winner = best["rules"]
                test = paired(evaluate(parent, gate), evaluate(winner, gate))
                record.update(winner=winner, gate=test, accepted=passes(test) and best["train"]["mean_hp"]>0)
                pair = version(parent) + "/" + version(winner)
                if test["lost_wins"] or test["worst"] < -12:
                    counterexamples[pair] = dict(seeds=groups[gate], round=i, gate=test)
                if pair in counterexamples:
                    record.update(accepted=False, blocking_evidence=counterexamples[pair])
                if record["accepted"] and version(winner) in versions:
                    record.update(accepted=False, reason="previously registered version")
                if record["accepted"]:
                    versions[version(winner)] = dict(rules=winner,parent=version(parent),round=i)
                    parent = winner
            history.append(record)
            save(root / "rounds.json", history)
            print(dump({k:v for k,v in record.items() if k!="candidates"}), flush=True)
        scored = paired(evaluate(initial, "audit"),evaluate(parent, "audit"))
        save(root / "audit.json", dict(rules=parent, baseline=initial, results=scored, accepted=passes(scored)))
        active = version(parent if passes(scored) else initial)
        save(root / "library.json", dict(schema=1,build=build,active=active,versions=versions,
             counterexamples=counterexamples,changes=[]))
        print(dump(dict(published=active,audit=scored,trials=len(cache))),flush=True)


@contextmanager
def lock(path):
    handle = path.open("x")
    try:
        with handle:
            yield
    finally:
        path.unlink()


def rollback(root):
    with lock(root / ".registry-lock"):
        path = root / "library.json"
        data = read(path)
        old = data["active"]
        new = data["versions"][old]["parent"]
        if new is not None:
            data["active"] = new
            data["changes"].append(dict(old=old, new=new, reason="rollback"))
            save(path, data)
        print(data["active"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    learn = sub.add_parser("learn")
    learn.add_argument("directory", type=Path)
    learn.add_argument("--cohort", required=True)
    learn.add_argument("--rounds", type=int, default=2, choices=range(1, 9))
    learn.add_argument("--workers", type=int, default=3, choices=range(1, 9))
    learn.add_argument("--proposer", choices=["search","api"], default="search")
    learn.add_argument("--proposal-archive", type=Path, help="Replay prior model answers for identical discovery evidence")
    learn.add_argument("--from-library", type=Path, help="Continue from a published skill, with fresh seeds")
    undo = sub.add_parser("rollback")
    undo.add_argument("directory", type=Path)
    args = parser.parse_args()
    if args.cmd == "learn":
        experiment(args)
    else:
        rollback(args.directory)
