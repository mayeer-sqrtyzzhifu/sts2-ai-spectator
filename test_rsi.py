import json
from pathlib import Path
import tempfile
import unittest

from game_skills import FirstEncounter, library, offers, recall, validate, version
from rsi import paired, passes, rollback
from spire import command_for


class SkillTests(unittest.TestCase):
    def test_unused_empty_selection_has_no_game_effect(self):
        options = [dict(action="end_turn",args={})]
        self.assertEqual(command_for({"choice":0,"cards":[]}, options, {}),
                         command_for({"choice":0}, options, {}))
        with self.assertRaises(ValueError):
            command_for({"choice":0,"cards":[0]}, options, {})

    def test_unknown_dynamic_damage_never_becomes_lethal(self):
        state = dict(player={"block":0}, energy=2, enemies=[dict(hp=1, intents=[])],
                     hand=[dict(index=0, cost=1, stats={}, damage_by_target=[dict(target_index=0)])])
        self.assertEqual(offers(state,[dict(action="play_card",args=dict(card_index=0,target_index=0))]),{})

    def test_encounter_closes_after_reward(self):
        scope = FirstEncounter()
        def observe(phase,floor):
            return scope.observe(dict(decision=phase, context={"act":1,"floor":floor}))
        self.assertTrue(observe("combat_play",2))
        self.assertFalse(observe("card_select",2))
        self.assertTrue(observe("combat_play",2))
        self.assertFalse(observe("card_reward",2))
        self.assertFalse(observe("combat_play",3))

    def test_gate_blocks_large_regression_or_missing_data(self):
        old = [dict(seed=str(i),result="won",hp=50,start_hash="same",changed={}) for i in range(8)]
        new = [dict(x,hp=60,changed={"cover":3}) for x in old]
        self.assertTrue(passes(paired(old,new)))
        new[0]["hp"] = 35
        self.assertFalse(passes(paired(old,new)))
        new[0]["start_hash"] = "diff"
        with self.assertRaises(ValueError):
            paired(old,new)

    def test_registry_rollback_and_instruction_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            base, improved = version([]),version(["cover"])
            data = dict(schema=1,build={"v":1},active=improved,changes=[],versions={
                base:dict(rules=[],parent=None), improved:dict(rules=["cover"], parent=base)})
            (root/"library.json").write_text(json.dumps(data))
            self.assertEqual(library(root,{"v":1})[0],["cover"])
            rollback(root)
            self.assertEqual(library(root,{"v":1})[0],[])
            self.assertFalse((root/".registry-lock").exists())
            with self.assertRaises(ValueError):
                library(root,{"v":2})
            with self.assertRaises(ValueError):
                validate(["run_shell"])

    def test_event_requires_same_options(self):
        case = dict(event="e",options=["a","b"],status="single_paired_case",
                    seed="a",floor=2,initial={},branches=[])
        state = dict(decision="event_choice",event_name="e",options=[{"text_key":"a"}])
        self.assertFalse(recall([case],state))
        state["options"].append({"text_key":"b"})
        self.assertEqual(len(recall([case],state)),1)
