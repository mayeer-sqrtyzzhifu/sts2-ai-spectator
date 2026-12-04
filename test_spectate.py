import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import spectate


class SpectatorTests(unittest.TestCase):
    def test_preserves_existing_run(self):
        with self.assertRaisesRegex(RuntimeError, "Saved run"):
            spectate.choices({"state_type": "menu", "options": ["continue", "singleplayer"]})

    def test_first_run_in_clean_directory(self):
        state = {"state_type": "map", "map": {"next_options": [{"index": 0}, {"index": 1}]}}
        ending = {"state_type": "game_over"}
        seen = []

        def local_game(move=None):
            if move is not None:
                seen.append(move)
                return {"status": "ok"}
            return ending if seen else state

        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(spectate, "ROOT", Path(tmp)),
            patch.object(spectate, "bridge", side_effect=local_game),
            patch.object(spectate, "api_config", return_value=("https://example.org/v1/chat/completions", "test", "")),
            patch.object(spectate, "api_decision", return_value=('{"choice":1}', {}, {})) as model,
            patch.object(spectate, "sleep"),
        ):
            spectate.play(max_calls=1)
            self.assertEqual(seen, [{"action": "choose_map_node", "index": 1}])
            self.assertFalse(model.call_args.args[2])
            path, = (Path(tmp) / "runs").glob("live-*.jsonl")
            rows = [json.loads(line) for line in path.read_text(encoding="utf8").splitlines()]
            self.assertEqual(rows[-1]["outcome"], "ended")
            self.assertEqual(rows[-1]["api_calls"], 1)
