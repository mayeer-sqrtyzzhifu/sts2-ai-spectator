"""Isolated game process and bounded translations from decisions to game actions."""
import json
import os
import queue
import subprocess
import threading

from prepare import DLL, HOST, dotnet


class Spire:
    def __init__(self, stderr):
        self.stderr = stderr

    def __enter__(self):
        if not DLL.is_file():
            raise RuntimeError("Build the game host with prepare.py first")
        environment = {k: v for k, v in os.environ.items() if k in {
            "PATH", "SystemRoot", "SYSTEMROOT", "TEMP", "TMP", "USERPROFILE", "LOCALAPPDATA",
            "APPDATA", "WINDIR", "COMSPEC", "ProgramFiles", "ProgramW6432"} or k.upper() == "PATH"}
        self.proc = subprocess.Popen([dotnet(), str(DLL)], cwd=HOST, env=environment,
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.stderr,
                                     encoding="utf8", bufsize=1)
        self.lines = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()
        try:
            if self.receive().get("type") != "ready":
                raise RuntimeError("Unexpected engine handshake")
        except BaseException:
            self.close()
            raise
        return self

    def _read(self):
        try:
            for line in self.proc.stdout:
                if line.startswith("{"):
                    self.lines.put(line)
        finally:
            self.lines.put(None)

    def receive(self):
        try:
            line = self.lines.get(timeout=45)
        except queue.Empty:
            raise TimeoutError("Engine response unknown after 45 seconds")
        if line is None:
            raise RuntimeError("Engine closed its output")
        return json.loads(line)

    def call(self, command):
        self.proc.stdin.write(json.dumps(command) + "\n")
        self.proc.stdin.flush()
        return self.receive()

    def close(self):
        self.proc.stdin.close()
        try:
            self.proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
        self.proc.stdout.close()

    def __exit__(self, *_):
        self.close()


def actions(state):
    """Candidate actions for this snapshot. The engine retains final legality checks."""
    result = []

    def add(action, **args):
        result.append({"action": action, "args": args})

    phase = state["decision"]
    if phase == "combat_play":
        def targeted(action, field, item):
            args = {field: item["index"]}
            if item.get("target_type") == "AnyEnemy":
                for i, enemy in enumerate(state["enemies"]):
                    if enemy["hp"] > 0:
                        add(action, **args, target_index=i)
            else:
                add(action, **args)

        for card in state["hand"]:
            if card.get("can_play"):
                targeted("play_card", "card_index", card)
        add("end_turn")
        for potion in state["player"].get("potions", []):
            targeted("use_potion", "potion_index", potion)
    elif phase == "map_select":
        for node in state["choices"]:
            add("select_map_node", col=node["col"], row=node["row"])
    elif phase in {"event_choice", "rest_site"}:
        for option in state["options"]:
            if not option.get("is_locked") and option.get("is_enabled", True):
                add("choose_option", option_index=option["index"])
        if not result:
            add("leave_room")
    elif phase == "card_reward":
        for card in state["cards"]:
            add("select_card_reward", card_index=card["index"])
        add("skip_card_reward")
    elif phase == "bundle_select":
        for bundle in state["bundles"]:
            add("select_bundle", bundle_index=bundle["index"])
    elif phase == "card_select":
        if state["min_select"] == 0:
            add("skip_select")
        if state["cards"] and state["max_select"] > 0:
            add("select_cards")
    elif phase == "shop":
        for kind in ("card", "relic", "potion"):
            for item in state[kind + "s"]:
                if item.get("is_stocked") and item["cost"] <= state["player"]["gold"]:
                    add("buy_" + kind, **{kind + "_index": item["index"]})
        price = state.get("card_removal_cost")
        if price is not None and price <= state["player"]["gold"]:
            add("remove_card")
        add("leave_room")
    if not result:
        raise ValueError("Unsupported game decision: " + phase)
    return result


def command_for(reply, choices, state):
    if not isinstance(reply, dict) or set(reply) - {"choice", "cards"}:
        raise ValueError("Expected choice and optional cards")
    i = reply.get("choice")
    if type(i) is not int or not 0 <= i < len(choices):
        raise ValueError("Choice is outside the offered actions")
    action = choices[i]
    args = action["args"].copy()
    if action["action"] == "select_cards":
        selected = reply.get("cards")
        allowed = {c["index"] for c in state["cards"]}
        if not isinstance(selected, list) or not all(type(n) is int and n in allowed for n in selected):
            raise ValueError("Invalid card indices")
        if not max(1, state["min_select"]) <= len(selected) <= state["max_select"] or len(set(selected)) != len(selected):
            raise ValueError("Invalid number of distinct cards")
        args["indices"] = ",".join(map(str, selected))
    elif "cards" in reply and reply["cards"] != []:
        raise ValueError("Unexpected card list")
    return {"cmd": "action", "action": action["action"], "args": args}


def baseline(state, choices):
    # Fixed policy, intentionally simple so successive models have a reproducible comparison.
    idx = 0
    if state["decision"] == "shop":
        idx = len(choices) - 1
    reply = {"choice": idx}
    if choices[idx]["action"] == "select_cards":
        count = max(1, state["min_select"])
        reply["cards"] = [c["index"] for c in state["cards"][:count]]
    return reply
