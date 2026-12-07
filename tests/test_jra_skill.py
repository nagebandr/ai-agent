import json
import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from bs4 import BeautifulSoup

from ai_agent.tools import jra_skill
from ai_agent.core.agent import Agent
from ai_agent.core.instructions import Instructions
from ai_agent.tools.native import NativeTools


SCHEDULE = """<li id="Nov"><table>
<tr><th colspan="7"><span>Nov. 29</span><a>JAPAN CUP</a></th></tr>
<tr><td>G1</td><td>TOKYO</td><td>2,400/Turf</td><td>3yo&up</td><td>500</td>
<td><a href="javascript:doSubmit('2026','1129','05','01','01','11','7')">○</a></td></tr>
</table></li>"""

RESULTS = """<table class="running"><tr><td>
<table class="running"><tr><th>Results</th></tr><tr><th>Header</th></tr>
<tr><td>1</td><td>2</td><td>3</td><td>Example Horse</td><td>C3</td><td>57</td>
<td>2</td><td>2:21.5</td><td></td><td>1</td><td>2.0</td></tr>
</table></td></tr></table>
<table class="running"><tr><th>Horse details</th></tr>
<tr><td>3</td><td>Example Horse</td><td>Sire<br>Dam</td><td>DS<br>DD</td>
<td>Jockey<br>Trainer</td><td>Owner<br>Breeder</td></tr></table>"""


class JRATests(unittest.TestCase):
    def setUp(self):
        self.fixture = patch.object(jra_skill, "_fetch", side_effect=self.fetch)
        self.http = self.fixture.start()
        self.addCleanup(self.fixture.stop)
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        skill = self.root / "skills" / "jra-racing"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text(
            "---\nname: jra-racing\ndescription: JRA calendar\n---\nRead JRA.", encoding="utf-8"
        )
        self.native = NativeTools(Instructions(self.root, None), self.root, None, "sh")

    def fetch(self, url, params=None):
        if url == jra_skill.RESULTS_POST_URL:
            self.assertEqual(params["raceYmd"], "20261129")
            self.assertEqual(params["raceNo"], "11")
            return BeautifulSoup(RESULTS, "html.parser")
        self.assertEqual(url, jra_skill.SCHEDULE_URL_TEMPLATE.format(year=2026))
        return BeautifulSoup(SCHEDULE, "html.parser")

    def test_schedule_and_results(self):
        schedule = self.native.call("jra_schedule", {"week_of": "2026-11-28", "grade": "G1"})
        self.assertEqual(schedule["items"][0]["date"], "2026-11-29")
        self.assertIsNone(schedule["next_offset"])
        result = self.native.call("jra_result", {
            "name": "Japan Cup", "race_date": "2026-11-29", "include_pedigree": True,
        })
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["items"][0]["jockey"], "Jockey")
        self.assertEqual(result["items"][0]["sire"], "Sire")
        self.assertNotIn("corners", result["items"][0])

    def test_calendar_export_constrained_to_workspace(self):
        args = {"year": 2026, "month": 11, "path": "races.ics"}
        self.native.call("jra_export_calendar", args)
        calendar = (self.root / "races.ics").read_bytes()
        self.assertIn(b"DTSTART;VALUE=DATE:20261129\r\n", calendar)
        self.assertIn(b"DTEND;VALUE=DATE:20261130\r\n", calendar)
        self.assertTrue(all(len(line) <= 75 for line in calendar.split(b"\r\n")))
        with self.assertRaises(FileExistsError):
            self.native.call("jra_export_calendar", args)
        with self.assertRaises(ValueError):
            self.native.call("jra_export_calendar", {**args, "path": "../outside.ics"})

    def test_normal_tool_call_reaches_model(self):
        class Gateway:
            model = "test"

            def chat(_, messages, tools, *, max_tokens):
                if messages[-1]["role"] == "tool":
                    result = json.loads(messages[-1]["content"])
                    return {"role": "assistant", "content": result["items"][0]["horse"]}, {}
                self.assertIn("jra_result", {entry["function"]["name"] for entry in tools})
                return {"role": "assistant", "content": None, "tool_calls": [{
                    "id": "jra-1", "type": "function", "function": {
                        "name": "jra_result", "arguments": '{"name":"Japan Cup","year":2026}',
                    },
                }]}, {}

        agent = Agent(Gateway(), self.native, None, 4096, lambda *args, **kwargs: None)
        answer, _, _ = agent.run("Кто выиграл Japan Cup 2026?", [], "", "")
        self.assertEqual(answer, "Example Horse")
