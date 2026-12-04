"""Replay a recorded event and follow each legal option under the same continuation policy."""
import argparse
from collections import Counter
import gzip
import json
from pathlib import Path
from time import monotonic

from prepare import CACHE
from run import dump, observation
from spire import Spire, actions, baseline, command_for


def resources(state):
    player = state["player"]
    deck = Counter(c["name"] + ("+" if c.get("upgraded") else "") +
                   (f' [{c["enchantment"]} {c.get("enchantment_amount","")}]' if c.get("enchantment") else "")
                   for c in player["deck"])
    return dict(hp=player["hp"], max_hp=player["max_hp"], gold=player["gold"],
                deck_size=player["deck_size"], potions=[p["name"] for p in player["potions"]],
                relics=[r["name"] for r in player["relics"]], deck=dict(deck))


def branch(source, step, dest):
    with (source / "events.jsonl").open(encoding="utf8") as f:
        events = list(map(json.loads, f))
    start = events[0]
    build = json.loads((CACHE / "build.json").read_text(encoding="utf8"))
    if start["build"] != build:
        raise ValueError("Build differs from recorded run")
    commands = [e for e in events if e["kind"] == "engine_send" and e["step"] <= step]
    receipts = [e for e in events if e["kind"] == "engine_result" and e["step"] <= step]
    expected = list(range(step+1))
    if [e["step"] for e in commands] != expected or [e["step"] for e in receipts] != expected:
        raise ValueError("Incomplete source prefix")
    view = receipts[-1]["observation"]
    if view["decision"] != "event_choice":
        raise ValueError("Select the engine_result step preceding an event choice")
    legal = actions(view)
    if len(legal) < 2:
        raise ValueError("Event requires multiple alternatives")
    dest.mkdir(parents=True, exist_ok=False)
    variants = []
    floor = view["context"]["floor"]
    for ix, option in enumerate(legal):
        with (dest / f"{ix}.log").open("x", encoding="utf8") as stderr, Spire(stderr) as game, (
                gzip.open(dest / f"{ix}.jsonl.gz", "xt", encoding="utf8")) as out:
            def call(cmd):
                t = monotonic()
                out.write(dump({"send":cmd})+"\n")
                s = game.call(cmd)
                out.write(dump(dict(receipt=observation(s), result=s.get("type"), ms=round((monotonic()-t)*1000,2)))+"\n")
                if s.get("type") != "decision":
                    raise ValueError(str(s.get("message")))
                return s
            for command, receipt in zip(commands, receipts):
                state = call(command["command"])
                if observation(state) != receipt["observation"]:
                    raise ValueError("Event prefix diverged at step " + str(command["step"]))
            opt = next(o for o in state["options"] if o["index"] == option["args"]["option_index"])
            state = call(command_for({"choice":ix}, actions(state), state))
            immediate = resources(state)
            outcome = "step_limit"
            for n in range(121):
                last_floor = (state.get("context") or {}).get("floor",state.get("floor"))
                if state["decision"] == "game_over":
                    outcome = "victory" if state.get("victory") else "defeat"
                    break
                if last_floor is not None and last_floor >= floor+2:
                    outcome = "horizon"
                    break
                if n < 120:
                    choices = actions(state)
                    state = call(command_for(baseline(state,choices),choices,state))
            variants.append(dict(option=opt["text_key"], immediate=immediate, end=resources(state),
                                 outcome=outcome, floor=last_floor, followup_steps=n))
    result = dict(schema=1, status="single_paired_case", build=build, event=view["event_name"],
                  options=sorted(o["text_key"] for o in view["options"]), seed=start["seed"],
                  source=str(source), step=step, floor=floor, initial=resources(view), branches=variants)
    (dest / "memory.json").write_text(json.dumps(result,indent=2,ensure_ascii=False),encoding="utf8")
    print(dump(result))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("step", type=int)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    branch(args.source, args.step, args.destination)
