"""Run and inspect single-player Slay the Spire 2 experiments."""
import argparse
from collections import Counter, deque
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
from time import monotonic
from urllib.parse import urlsplit
from uuid import uuid4

from provider import SYSTEM, api_config, api_decision, dump
from prepare import CACHE, ROOT
from spire import Spire, actions, baseline, command_for
from game_skills import FirstEncounter, choose, event_cases, library, offers, recall

def observation(state):
    public = ("decision", "event_name", "description", "context", "choices", "options", "player",
              "round", "energy", "hand", "enemies", "player_powers", "draw_pile_count",
              "discard_pile_count", "max_energy", "cards", "bundles", "min_select", "max_select",
              "potions", "relics", "card_removal_cost", "victory", "floor", "act")
    return {k: state[k] for k in public if k in state}


def load_prefix(path):
    """Only reconstruct closed, bounded runs from a sequence of matched engine receipts."""
    with (path / "events.jsonl").open(encoding="utf8") as stream:
        events = [json.loads(line) for line in stream]
    if events[0]["kind"] != "run_start" or events[-1].get("outcome") not in {"step_limit", "battle_end"}:
        raise ValueError("Continuation needs a completed step_limit or battle_end trace")
    if any(event.get("kind") == "error" for event in events):
        raise ValueError("Cannot continue a trace containing errors")
    steps = []
    offset = 1
    kinds = ["engine_send", "engine_result"]
    while offset < len(events) - 1:
        group = events[offset:offset + len(kinds)]
        if [event["kind"] for event in group] != kinds or any(event["step"] != len(steps) for event in group):
            raise ValueError("Trace contains a missing or duplicated step")
        if group[-1].get("result_type") != "decision":
            raise ValueError("Missing successful engine receipt")
        steps.append(group)
        offset += len(kinds)
        kinds = ["decision_request", "decision_response", "engine_send", "engine_result"]
    if not steps or offset != len(events) - 1:
        raise ValueError("Incomplete trace")
    return events[0], steps


def run(args):
    prefix = []
    build = json.loads((CACHE / "build.json").read_text(encoding="utf8"))
    rules, skill_id = library(args.library, build) if args.library else ([], None)
    cases = event_cases(args.event_memory, build)
    scope = FirstEncounter()
    credit = 0
    pending = None
    skill_hits = 0
    system = SYSTEM
    if cases:
        system += " Retrieved event cases are baseline rollouts on particular seeds with a two-floor horizon. Consider their initial resources and limits."
    if rules:
        system += (" If skill_offer is present, compare its move with your turn plan. "
                   "When it fits, return {\"delegate\":true} alone to authorize its visible card choice "
                   "and up to two more card plays this turn. A reply with choice and delegate together "
                   "executes the explicit choice once if it differs from the skill. "
                   "A draw, unexpected hand change, changed enemies or potion inventory interrupts delegation.")
    if args.from_run:
        source, prefix = load_prefix(args.from_run)
        if build != source["build"]:
            raise ValueError("Game or host build differs from the recorded experiment")
        args.seed = source["seed"]
        if args.replay_steps is not None:
            if not 0 <= args.replay_steps < len(prefix):
                raise ValueError("Requested prefix length is outside the recorded trace")
            prefix = prefix[:args.replay_steps + 1]
        if args.max_steps < len(prefix) - 1:
            raise ValueError("--max-steps must include all recorded decisions")
    config = api_config() if args.policy == "api" and args.max_steps > len(prefix) - 1 else None
    if args.fast and (not config or urlsplit(config[0]).hostname != "api.deepseek.com"):
        raise ValueError("--fast is a DeepSeek API option")
    directory = ROOT / "runs" / (datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid4().hex[:8])
    directory.mkdir(parents=True)
    print(directory, flush=True)
    with (directory / "events.jsonl").open("x", encoding="utf8", buffering=1) as out, (
            directory / "engine.log").open("x", encoding="utf8") as stderr:
        seq = 0

        def log(kind, **fields):
            nonlocal seq
            seq += 1
            out.write(dump(dict(seq=seq, time=datetime.now(timezone.utc).isoformat(),
                                kind=kind, **fields)) + "\n")

        log("run_start", seed=args.seed, policy=args.policy, model=config[1] if config else None,
            provider=urlsplit(config[0]).netloc if config else None, build=build, prompt=system,
            skill_version=skill_id, skill_rules=rules,
            character="Ironclad", ascension=0, max_steps=args.max_steps,
            replay_source=str(args.from_run) if args.from_run else None, until=args.until,
            thinking="disabled" if args.fast else "provider-default",
            agent_sha256=hashlib.sha256(Path(__file__).read_bytes() + (ROOT/"spire.py").read_bytes()).hexdigest())
        history = deque(maxlen=5)
        step = 0
        calls = 0
        tokens = Counter()
        state = {}
        reason = "failure"
        stage = "engine_start"
        try:
            with Spire(stderr) as game:
                def call(command):
                    if step < len(prefix) and command != prefix[step][-2]["command"]:
                        raise ValueError(f"Replay command differs at step {step}")
                    log("engine_send", step=step, command=command)
                    started = monotonic()
                    result = game.call(command)
                    log("engine_result", step=step, ms=round(1000*(monotonic()-started)),
                        result_type=result.get("type"), observation=observation(result),
                        error=result.get("message") if result.get("type") == "error" else None)
                    if result.get("type") != "decision":
                        raise RuntimeError("Engine refused action or returned unsupported response: " +
                                           str(result.get("message", result.get("type"))))
                    if step < len(prefix) and observation(result) != prefix[step][-1]["observation"]:
                        raise ValueError(f"Replay observation differs at step {step}")
                    return result

                state = call({"cmd": "start_run", "seed": args.seed, "character": "Ironclad", "ascension": 0})
                repeated = 0
                previous = None
                saw_combat = False
                while state.get("decision") != "game_over":
                    if (args.until == "first-battle" and saw_combat
                            and state["decision"] in {"map_select", "card_reward"}
                            and not state.get("from_event")):
                        if step < len(prefix) - 1:
                            raise ValueError("Replay prefix extends beyond the first battle; shorten --replay-steps")
                        reason = "battle_end"
                        break
                    saw_combat |= state["decision"] == "combat_play"
                    if step >= args.max_steps:
                        reason = "step_limit"
                        break
                    step += 1
                    stage = "observation"
                    view = observation(state)
                    signature = hashlib.sha256(dump(view).encode()).hexdigest()
                    repeated = repeated + 1 if signature == previous else 0
                    previous = signature
                    if repeated >= 4:
                        reason = "no_progress"
                        break
                    choices = actions(state)
                    payload = dict(observation=view, choices=choices, recent=list(history))
                    stage = "policy"
                    replayed = step < len(prefix)
                    scoped = scope.observe(state)
                    rule, suggestion = choose(rules, offers(state, choices)) if rules and scoped else (None, None)
                    def signature_after_card(removed=None):
                        return (state.get("round"), [c["id"] for c in state.get("hand", []) if c["index"] != removed],
                                [(e["name"], e["hp"] > 0, e.get("intents")) for e in state.get("enemies", [])],
                                state["player"].get("potions"), state.get("draw_pile_count"))
                    if not suggestion or pending != signature_after_card():
                        credit = 0
                    offer = {"version": skill_id, "rule": rule, **suggestion} if suggestion else None
                    if offer:
                        payload["skill_offer"] = offer
                    memories = recall(cases, state)
                    if memories:
                        payload["event_cases"] = memories
                    log("decision_request", step=step, state_hash=signature, choices=choices, recent=list(history), skill_offer=offer, event_cases=memories,
                        replayed=replayed)
                    started = monotonic()
                    source = "baseline"
                    model_output = None
                    if replayed:
                        source = "replay"
                        request, response = prefix[step][:2]
                        if request["choices"] != choices or request["state_hash"] != signature:
                            raise ValueError(f"Replay choices or hash differ at step {step}")
                        content, usage, receipt = response["output"], {}, {}
                    elif suggestion and (not config or credit):
                        source = "skill"
                        content, usage, receipt = dump(suggestion), {}, {}
                    elif config:
                        source = "api"
                        calls += 1
                        content, usage, receipt = api_decision(config, payload, args.fast, system)
                        model_output = content
                        decision = json.loads(content)
                        if suggestion and isinstance(decision, dict) and decision.get("delegate") is True:
                            explicit = {k:v for k,v in decision.items() if k != "delegate"}
                            if explicit:
                                command_for(explicit, choices, state)
                            if not explicit or explicit == suggestion:
                                credit = 3
                                source = "api_delegate"
                                content = dump(suggestion)
                            else:
                                content = dump(explicit)
                    else:
                        content, usage, receipt = dump(baseline(state, choices)), {}, {}
                    if source in {"api_delegate", "skill"}:
                        skill_hits += 1
                        credit = max(0, credit - 1)
                        pending = signature_after_card(choices[suggestion["choice"]]["args"]["card_index"])
                    else:
                        pending = None
                        credit = 0
                    for name in ("prompt_tokens", "completion_tokens", "total_tokens"):
                        if type(usage.get(name)) is int:
                            tokens[name] += usage[name]
                    log("decision_response", step=step, ms=round(1000*(monotonic()-started)),
                        output=content, usage=usage, provider_receipt=receipt, replayed=replayed,
                        source=source, model_output=model_output)
                    stage = "validation"
                    command = command_for(json.loads(content), choices, state)
                    history.append({"floor": view.get("context", {}).get("floor"), "phase": state["decision"],
                                    "action": command["action"], "args": command["args"]})
                    stage = "engine_action"
                    state = call(command)
                else:
                    reason = "victory" if state.get("victory") else "defeat"
        except KeyboardInterrupt:
            reason = "stopped"
        except (RuntimeError, ValueError, OSError, KeyError, IndexError, TypeError) as exc:
            log("error", step=step, stage=stage, error=str(exc))
            print(stage, str(exc))
        summary = dict(outcome=reason, decisions=step, api_calls=calls, skill_hits=skill_hits, usage=dict(tokens),
                       act=state.get("context", {}).get("act", state.get("act")),
                       floor=state.get("context", {}).get("floor", state.get("floor")),
                       hp=state.get("player", {}).get("hp"), seed=args.seed)
        log("run_end", **summary)
        (directory / "summary.json").write_text(dump(summary) + "\n", encoding="utf8")
        print(dump(summary))
        return int(reason not in {"victory", "defeat", "step_limit", "battle_end"})


def replay(path, step):
    file = path / "events.jsonl" if path.is_dir() else path
    with file.open(encoding="utf8") as events:
        for line in events:
            event = json.loads(line)
            if step is None:
                if event["kind"] in {"run_start", "run_end", "error", "engine_send"}:
                    print(dump(event))
            elif event.get("step") == step or (event["kind"] == "engine_result" and event.get("step") == step - 1):
                print(json.dumps(event, ensure_ascii=False, indent=2))


def report(paths):
    """One row per trial. Preserve unfinished runs and engine failures in the comparison."""
    for path in paths:
        total_ms = []
        states = Counter()
        submitted = received = replayed = 0
        start = {}
        end = {"outcome": "unfinished"}
        with (path / "events.jsonl").open(encoding="utf8") as lines:
            for line in lines:
                event = json.loads(line)
                kind = event["kind"]
                if kind == "run_start":
                    start = event
                elif kind == "decision_response":
                    if event.get("replayed"):
                        replayed += 1
                    else:
                        total_ms.append(event["ms"])
                elif kind == "engine_send" and event["step"]:
                    submitted += 1
                elif kind == "engine_result" and event["step"]:
                    received += 1
                    states[event["observation"].get("decision", event["result_type"])] += 1
                elif kind == "run_end":
                    end = event
        total_ms.sort()
        def percentile(p):
            return total_ms[math.ceil(len(total_ms)*p)-1] if total_ms else None
        print(dump({"run": path.name, "policy": start.get("policy"), "model": start.get("model"),
                    "seed": start.get("seed"), "thinking": start.get("thinking", "provider-default"),
                    "outcome": end["outcome"], "floor": end.get("floor"), "hp": end.get("hp"),
                    "sent": submitted, "receipts": received, "replayed_decisions": replayed, "policy_p50_ms": percentile(.5),
                    "policy_p95_ms": percentile(.95), "usage": end.get("usage"), "states": states}))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="mode", required=True)
    play = sub.add_parser("play")
    play.add_argument("--policy", choices=["baseline", "api"], required=True)
    play.add_argument("--library", type=Path, help="Opt into a validated first-encounter skill library")
    play.add_argument("--event-memory", action="append", type=Path, default=[], help="Retrieve an observed event case by event and option keys")
    initial = play.add_mutually_exclusive_group(required=True)
    initial.add_argument("--seed")
    initial.add_argument("--from-run", type=Path)
    play.add_argument("--replay-steps", type=int, help="Replay the first N recorded decisions before branching")
    play.add_argument("--fast", action="store_true", help="Disable thinking for a DeepSeek comparison")
    play.add_argument("--until", choices=["run-end", "first-battle"], default="run-end")
    play.add_argument("--max-steps", type=int, default=600)
    view = sub.add_parser("replay")
    view.add_argument("path", type=Path)
    view.add_argument("--step", type=int)
    stats = sub.add_parser("report")
    stats.add_argument("paths", type=Path, nargs="*")
    args = cli.parse_args()
    if args.mode == "replay":
        replay(args.path, args.step)
    elif args.mode == "report":
        report(args.paths or sorted(p.parent for p in (ROOT / "runs").glob("*/events.jsonl")))
    else:
        if args.max_steps < 1:
            cli.error("--max-steps must be positive")
        if args.replay_steps is not None and args.from_run is None:
            cli.error("--replay-steps requires --from-run")
        raise SystemExit(run(args))
