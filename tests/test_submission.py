import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from client import submit


class SubmissionTests(unittest.TestCase):
    def test_script_copies_match(self):
        project = Path(__file__).resolve().parents[1]
        for name in submit.TASKS:
            script = project.parent / "walmart" / "accio" / name / "scripts" / "submit.py"
            self.assertEqual(script.read_bytes(), Path(submit.__file__).read_bytes())

    def test_recover_after_lost_start_response(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {
            "SNAPSHOT_API_URL": "http://192.168.1.20:8000"
        }):
            state = Path(tmp)
            payload = state / "input.json"
            payload.write_text('{"targets":[]}', encoding="utf-8")
            with patch.object(submit, "call", side_effect=TimeoutError):
                with self.assertRaises(TimeoutError):
                    submit.run("inventory", "start", state, payload)
            pending = state / "pending" / "request.json"
            key = json.loads(pending.read_text())["key"]
            result = {"success": True, "run_id": "existing"}
            with patch.object(submit, "call", return_value=result) as http:
                self.assertEqual(submit.run("inventory", "resume", state), result)
                http.assert_called_once_with("http://192.168.1.20:8000", "/v1/inventory/receipts/" + key)
            self.assertFalse(pending.exists())
            self.assertEqual(submit.run("inventory", "resume", state), result)
