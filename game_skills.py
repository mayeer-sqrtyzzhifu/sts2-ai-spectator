"""Bounded first-encounter skill language. Every output refers to a current legal offer."""
import hashlib
import json
from pathlib import Path

RULES = {
    "finish": "Deal lethal damage to one enemy, preferring one about to attack.",
    "cover": "Gain useful block against this turn's uncovered incoming damage.",
    "free_attack": "When already covered, damage an enemy with a playable attack.",
    "focus": "Prefer damage against the enemy with least remaining effective health.",
    "expose": "Apply Vulnerable before spending the rest of this turn's energy.",
}


def validate(rules):
    if not isinstance(rules, list) or any(type(x) is not str or x not in RULES for x in rules):
        raise ValueError("Unknown skill instruction")
    if len(set(rules)) != len(rules):
        raise ValueError("Repeated skill instruction")
    return rules


def version(rules):
    validate(rules)
    return hashlib.sha256(json.dumps(rules).encode()).hexdigest()[:16]


def library(path, build):
    data = json.loads((Path(path) / "library.json").read_text(encoding="utf8"))
    if data["build"] != build or data["schema"] != 1:
        raise ValueError("Skill library build or schema mismatch")
    active = data["active"]
    rules = data["versions"][active]["rules"]
    if version(rules) != active:
        raise ValueError("Invalid skill version")
    return rules, active


def event_cases(paths, build):
    cases = []
    for path in paths:
        case = json.loads(Path(path).read_text(encoding="utf8"))
        if case["build"] != build or case["schema"] != 1 or case["status"] != "single_paired_case":
            raise ValueError("Event memory build or schema mismatch")
        cases.append(case)
    return cases


def recall(cases, state):
    if state["decision"] != "event_choice":
        return []
    keys = sorted(o.get("text_key","") for o in state["options"])
    return [{k:c[k] for k in ("status","seed","floor","initial","branches")}
            for c in cases if c["event"] == state["event_name"] and c["options"] == keys][:2]


class FirstEncounter:
    def __init__(self):
        self.room = None
        self.closed = False

    def observe(self, state):
        context = state.get("context") or {}
        room = (context.get("act"), context.get("floor"))
        phase = state["decision"]
        if self.room is None and phase == "combat_play":
            self.room = room
        if self.room is not None and (room != self.room or phase in {"map_select", "card_reward", "game_over"}):
            self.closed = True
        return phase == "combat_play" and not self.closed


def offers(state, choices):
    """Map applicable rule names to offered indices using only player-visible fields."""
    enemies = state["enemies"]
    incoming = sum(i.get("total_damage", i.get("damage", 0)) or 0 for e in enemies
                   for i in (e.get("intents") or []) if e["hp"] > 0)
    gap = max(0, incoming - state["player"].get("block", 0))
    hand = {c["index"]: c for c in state["hand"]}
    best = {}

    def consider(name, score, position):
        if name not in best or score > best[name][0]:
            best[name] = score, position

    for pos, choice in enumerate(choices):
        if choice["action"] != "play_card":
            continue
        args = choice["args"]
        card = hand[args["card_index"]]
        stats = card.get("stats") or {}
        block = stats.get("block", 0)
        if gap and block > 0:
            consider("cover", min(block, gap) / max(1, card["cost"]), pos)
        idx = args.get("target_index")
        if idx is None:
            continue
        enemy = enemies[idx]
        hp = enemy["hp"] + enemy.get("block", 0)
        damage = next((d.get("damage") for d in card.get("damage_by_target", [])
                       if d["target_index"] == idx), stats.get("damage"))
        damage = damage if isinstance(damage, (float, int)) else 0
        if damage > 0:
            consider("focus", (-hp, damage / max(1, card["cost"])), pos)
            if not gap:
                consider("free_attack", (damage / max(1, card["cost"]), -hp), pos)
            if damage >= hp:
                consider("finish", (bool(enemy.get("intends_attack")), -card["cost"]), pos)
        if stats.get("vulnerablepower", 0) and state["energy"] > card["cost"]:
            consider("expose", (-hp, damage), pos)
    return {name: pair[1] for name, pair in best.items()}


def choose(rules, available):
    for rule in rules:
        if rule in available:
            return rule, {"choice": available[rule]}
    return None, None
