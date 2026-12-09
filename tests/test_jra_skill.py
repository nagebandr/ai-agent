import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date
from io import StringIO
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

    def test_result_loads_and_records_margin_reference(self):
        reference = self.root / "skills/jra-racing/references/symbols.md"
        reference.parent.mkdir()
        reference.write_text("- NK / Neck: Шея. Отставание на одну шею.\n", encoding="utf-8")
        html = RESULTS.replace("<td>2:21.5</td><td></td>", "<td>2:21.5</td><td>NK</td>")
        self.http.side_effect = [
            BeautifulSoup(SCHEDULE, "html.parser"), BeautifulSoup(html, "html.parser"),
        ]
        activity = []
        agent = Agent(None, self.native, None, 4096, lambda *_args, **_fields: None,
                      record_skill=lambda _, details: activity.append(details))
        message = agent.call_tool({
            "id": "jra", "function": {"name": "jra_result", "arguments": '{"name":"Japan Cup","year":2026}'},
        }, {"jra_result"}, {}, 4000, guidance=[])
        response = json.loads(message["content"])
        self.assertNotIn("margin_reference", response)
        self.assertNotIn("symbols.md", message["content"])
        self.assertIn("source", response["race"])
        winner = response["items"][0]
        self.assertEqual(winner["margin"], "Neck")
        self.assertEqual(winner["margin_meaning"], "Шея. Отставание на одну шею.")
        self.assertEqual(activity[-1]["opened_markdown"], "skills/jra-racing/references/symbols.md")
        self.assertEqual(activity[-1]["automatic_guide"], "skills/jra-racing/SKILL.md")

    def test_schedule_and_results(self):
        schedule = self.native.call("jra_schedule", {"week_of": "2026-11-28", "grade": "G1"})
        self.assertEqual(schedule["items"][0]["date"], "2026-11-29")
        self.assertIsNone(schedule["next_offset"])
        result = self.native.call("jra_result", {
            "name": "Japan Cup", "race_date": "2026-11-29", "include_pedigree": True,
        })
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["items"][0]["horse_name"], "Example Horse")
        self.assertEqual(result["items"][0]["country_code"], "")
        self.assertEqual(result["items"][0]["jockey"], "Jockey")
        self.assertEqual(result["items"][0]["sire"], "Sire")
        self.assertNotIn("corners", result["items"][0])

    def test_cli_calendar_export_does_not_replace_existing_file(self):
        target = self.root / "calendar.ics"
        argv = ["jra_skill", "schedule", "--year", "2026", "--ics", str(target)]
        with patch("sys.argv", argv), redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            jra_skill.main()
            content = target.read_bytes()
            self.assertIn(b"DTSTART;VALUE=DATE:20261129\r\n", content)
            target.write_bytes(b"existing calendar")
            with self.assertRaises(SystemExit) as error:
                jra_skill.main()
            self.assertEqual(error.exception.code, 2)
        self.assertEqual(target.read_bytes(), b"existing calendar")

    def test_results_link_horse_details_with_country_suffix(self):
        html = RESULTS.replace("Example Horse", "Example Horse (JPN)", 1).replace(
            '<table class="running"><tr><th>Horse details',
            '<table class="running"><tr><td>Optional table</td></tr></table>'
            '<table class="running"><tr><th>Horse details',
        )
        self.http.side_effect = [
            BeautifulSoup(SCHEDULE, "html.parser"), BeautifulSoup(html, "html.parser"),
        ]
        winner = self.native.call("jra_result", {"name": "Japan Cup", "year": 2026})["items"][0]
        self.assertEqual((winner["horse_name"], winner["country_code"], winner["jockey"]),
                         ("Example Horse", "JPN", "Jockey"))

    def test_agent_logs_jra_filters_empty_results_and_validation_error(self):
        events = []
        agent = Agent(None, self.native, None, 4096, lambda *_, **fields: events.append(fields))

        for tool, arguments in (
            ("jra_result", {"name": "Japan Racing Cup", "year": 2026}),
            ("jra_result", {"name": "Japan Cup", "year": 2026}),
            ("jra_schedule", {"year": 2026, "week_of": "current"}),
        ):
            agent.call_tool(
                {"id": tool, "function": {"name": tool, "arguments": json.dumps(arguments)}},
                {tool}, {}, 800,
            )
        details = events[0]["jra"]
        self.assertEqual(details["filters"], {"name": "Japan Racing Cup", "year": 2026})
        self.assertEqual((details["status"], details["items"]), ("not_found", 0))
        self.assertEqual(events[1]["jra"]["races"][0]["date"], "2026-11-29")
        self.assertEqual(events[1]["jra"]["status"], "ok")
        self.assertIn("week_of", events[2]["jra"]["error_detail"])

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
                    self.assertEqual(sum("Инструкции навыка jra-racing" in (item.get("content") or "")
                                         for item in messages), 1)
                    self.assertTrue(any("Read JRA." in (item.get("content") or "") for item in messages))
                    result = json.loads(messages[-1]["content"])
                    return {"role": "assistant", "content": result["items"][0]["horse_name"]}, {}
                self.assertIn("jra_result", {entry["function"]["name"] for entry in tools})
                return {"role": "assistant", "content": None, "tool_calls": [{
                    "id": "jra-1", "type": "function", "function": {
                        "name": "jra_result", "arguments": '{"name":"Japan Cup","year":2026}',
                    },
                }]}, {}

        agent = Agent(Gateway(), self.native, None, 4096, lambda *args, **kwargs: None)
        answer, _, _ = agent.run("Кто выиграл Japan Cup 2026?", [], "", "")
        self.assertEqual(answer, "Example Horse")
