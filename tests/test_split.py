"""Run with: venv\\Scripts\\python.exe -m unittest discover tests

Drives a real, hidden browser against a small imitation of HelloQuiz. Nothing is sent to the real site.
"""

from contextlib import redirect_stderr, redirect_stdout
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest import mock
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import browser_publish
import quiz_tool


def square(x, code):
    ring = [[x, 0], [x + 1, 0], [x + 1, 1], [x, 1], [x, 0]]
    return {"type": "Feature", "properties": {"CODE": code, "STATE": "A"},
            "geometry": {"type": "Polygon", "coordinates": [ring]}}


# Regions 0-6. Question q1 covers regions 1 and 2, and region 6 has no question.
FEATURES = [square(x, f"C{x}") for x in range(7)]
QUESTIONS = {"q0": "0", "q1": ["1", "2"], "q3": "3", "q4": "4", "q5": "5"}

ACCOUNT = """<main><div id=x><a href="/api/account/link?service=discord">discord</a></div></main>
<script>setTimeout(()=>{x.innerHTML='<button>log out</button>'},1500)</script>"""
NEW = """<main><h1>new quiz</h1><p>this quiz will be a remix of quiz id <b>src</b>.</p>
<p><b>title:</b> <input type="text"></p><button onclick="go()">submit</button></main>
<script>async function go(){const r=await fetch('/make',{method:'POST',body:document.querySelector('input').value});
history.pushState({},'','/quiz/'+await r.text()+'/edit');location.reload()}</script>"""
EDIT = """<main><h1>edit __TITLE__</h1><div class="tabs"><div onclick="tab(0)">settings</div>
<div onclick="tab(1)">questions</div></div>
<div id=s style="display:none"><table><tr><td><span>show quiz on search pages?</span></td>
<td><input id=v type="checkbox" checked></td></tr><tr><td><button onclick="save({visible:v.checked},1)">submit</button>
</td></tr><tr><td><button onclick="save({deleted:true})">delete quiz</button></td></tr></table><div id=m></div></div>
<div id=q><p><button>submit</button></p><div id=f></div></div></main>
<script>function tab(n){s.style.display=n?'none':'';q.style.display=n?'':'none'}
async function save(b,t){await fetch('/api'+location.pathname.replace('/edit',''),{method:'PATCH',body:JSON.stringify(b)});if(t)m.textContent='settings saved!'}
setTimeout(()=>{f.innerHTML=`<div><b>import questions</b> - property: <input type="text"></div>
<div><b>filter questions</b> - property: <input id=on type="text" value="STATE"> value: <input id=val type="text" value="A">
<input id="opt-filterType-Array" type="radio" name="t"><input id="opt-filterType-StartsWith" type="radio" name="t">
<input type="radio" name="t" checked></div>
<div><button onclick="confirm('sure?')&&save({filter:{type:'DeselectAll'},includeShapes:[],excludeShapes:[]})">deselect all</button><button onclick="save({filter:{type:document.getElementById('opt-filterType-Array').checked?'Array':'Regex',on:on.value,value:val.value}})">submit filter &amp; inclusion changes</button></div>`},800)</script>"""


class FakeSite(BaseHTTPRequestHandler):
    quizzes = {}

    def log_message(self, *_):
        pass

    def reply(self, body, kind="text/html; charset=utf-8"):
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.end_headers()
        self.wfile.write(body.encode("utf-8"))

    def do_GET(self):
        path = self.path.split("?")[0]
        parts = path.strip("/").split("/")
        if path == "/account":
            return self.reply(ACCOUNT)
        if path == "/quiz/new":
            return self.reply(NEW)
        if path == "/map.json":
            return self.reply(json.dumps({"type": "FeatureCollection", "features": FEATURES}))
        if parts[0] == "quiz":
            return self.reply(EDIT.replace("__TITLE__", self.quizzes[parts[1]]["title"]))
        if parts[:2] == ["api", "quiz"]:
            quiz = self.quizzes[parts[2]]
            message = quiz
            if parts[3:] == ["question"]:
                data = quiz_tool.Quiz("", "", "", None, quiz["options"])
                regions = quiz_tool.selected_regions(data, FEATURES)
                message = [
                    {"id": id, "question": id, "answer": answer} for id, answer in QUESTIONS.items()
                    if regions & {int(i) for i in (answer if isinstance(answer, list) else [answer])}
                ]
            return self.reply(json.dumps({"error": False, "message": message}))
        self.send_error(404)

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"])).decode("utf-8")
        if self.path == "/make":
            id = f"new{len(self.quizzes)}"
            self.quizzes[id] = self.make(body)
            self.quizzes[id]["options"] = json.loads(json.dumps(self.quizzes["src"]["options"]))
            return self.reply(id)
        self.send_error(404)

    def do_PATCH(self):
        body = self.rfile.read(int(self.headers["Content-Length"])).decode("utf-8")
        quiz = self.quizzes[self.path.split("/")[3]]
        change = json.loads(body)
        if "filter" in change:
            quiz["options"].update(change)
        else:
            quiz.update(change)
        self.reply("ok")

    @classmethod
    def make(cls, title):
        return {"title": title, "visible": True, "remixOf": {"id": "src"}, "options": {
            "geojson": "https://helloquiz.app/map.json",
            "filter": {"type": "Array", "on": "STATE", "value": "A"},
            "includeShapes": [], "excludeShapes": [],
        }}


class SplitTest(unittest.TestCase):
    def setUp(self):
        FakeSite.quizzes = {"src": FakeSite.make("ไทย Map")}
        server = ThreadingHTTPServer(("127.0.0.1", 0), FakeSite)
        Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        site = f"http://127.0.0.1:{server.server_port}"
        folder = TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

        def read_json(request):
            url = request.full_url if isinstance(request, Request) else request
            with urlopen(url.replace("https://helloquiz.app", site), timeout=10) as response:
                return json.load(response)

        for target, name, value in (
            (browser_publish, "SITE", site),
            (browser_publish, "PROFILE", Path(folder.name) / "profile"),
            (browser_publish, "open_browser", partial(browser_publish.open_browser, headless=True)),
            (quiz_tool, "RUNS", Path(folder.name) / "runs"),
            (quiz_tool, "read_json", read_json),
        ):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_tool(self, *args):
        out, err, code = io.TextIOWrapper(io.BytesIO(), encoding="utf-8"), io.StringIO(), 0
        with mock.patch.object(sys, "argv", ["quiz_tool.py", *args]):
            with redirect_stdout(out), redirect_stderr(err):
                try:
                    quiz_tool.main()
                except SystemExit as error:
                    code = error.code
        out.flush()
        return code, out.buffer.getvalue().decode("utf-8") + err.getvalue()

    def test_creates_checks_and_does_not_repeat(self):
        code, text = self.run_tool("https://helloquiz.app/quiz/src", "2")
        self.assertEqual(code, 0, text)
        made = {id: quiz for id, quiz in FakeSite.quizzes.items() if id != "src"}
        self.assertEqual(len(made), 3)
        self.assertEqual([q["options"]["filter"]["value"] for q in made.values()],
                         ["C0,C1,C2", "C3,C4", "C5"])
        self.assertTrue(all(not q["visible"] and "deleted" not in q for q in made.values()))
        for id in made:
            self.assertIn(f"https://helloquiz.app/quiz/{id}", text)

        code, text = self.run_tool("https://helloquiz.app/quiz/src", "2")
        self.assertEqual(code, 0, text)
        self.assertIn("already exist", text)
        self.assertEqual(len(FakeSite.quizzes), 4)

    def test_continues_after_a_failure(self):
        real, calls = browser_publish.configure_quiz, []

        def fail_on_second(*args):
            calls.append(args)
            if len(calls) == 2:
                raise browser_publish.BrowserError("pretend failure")
            return real(*args)

        with mock.patch.object(browser_publish, "configure_quiz", fail_on_second):
            code, text = self.run_tool("https://helloquiz.app/quiz/src", "2")
        self.assertEqual(code, 1)
        self.assertIn("pretend failure", text)
        self.assertEqual(len(FakeSite.quizzes), 3)

        code, text = self.run_tool("https://helloquiz.app/quiz/src", "2")
        self.assertEqual(code, 0, text)
        self.assertIn("1 of 3 quizzes already exist", text)
        self.assertEqual(len(FakeSite.quizzes), 4)
        self.assertTrue(all(not q["visible"] for id, q in FakeSite.quizzes.items() if id != "src"))

    def test_splits_hand_picked_shapes(self):
        FakeSite.quizzes["src"]["options"].update(
            filter={"type": "DeselectAll", "on": "", "value": ""}, includeShapes=[0, 3, 4, 5]
        )
        code, text = self.run_tool("https://helloquiz.app/quiz/src", "2")
        self.assertEqual(code, 0, text)
        made = [quiz["options"] for id, quiz in FakeSite.quizzes.items() if id != "src"]
        self.assertEqual(len(made), 2)
        self.assertTrue(all(options["includeShapes"] == [] for options in made))
        values = [set(options["filter"]["value"].split(",")) for options in made]
        self.assertEqual(set.union(*values), {"C0", "C3", "C4", "C5"})
        self.assertEqual([len(value) for value in values], [2, 2])

    def run_config(self, text, *args, name="split.yaml"):
        path = self.folder / name
        path.write_text(text, encoding="utf-8")
        return self.run_tool(str(path), *args)

    def made(self):
        return {
            quiz["title"]: quiz["options"]["filter"]["value"]
            for id, quiz in FakeSite.quizzes.items() if id != "src"
        }

    def test_split_file_then_combine_file(self):
        split = """
split:
  - link: https://helloquiz.app/quiz/src
    per_quiz: 2
    sliding_window: 2
"""
        code, text = self.run_config(split)
        self.assertEqual(code, 0, text)
        expected = {
            "ไทย Map — Part 1": "C0,C1,C2", "ไทย Map — Part 2": "C3,C4", "ไทย Map — Part 3": "C5",
            "ไทย Map — Parts 1-2": "C0,C1,C2,C3,C4", "ไทย Map — Parts 2-3": "C3,C4,C5",
        }
        self.assertEqual(self.made(), expected)

        saved = (self.folder / "runs" / "split-links.txt").read_text(encoding="utf-8")
        self.assertEqual(len(saved.splitlines()), 5)

        # Combine some of those parts from a second file, twice. The second run makes nothing.
        link = "https://helloquiz.app/quiz/"
        combine = f"""
combine:
  - [{link}new1, {link}new3]
  - links:
      - {link}new1
      - {link}new2
      - {link}new3
    title: Everything
"""
        code, text = self.run_config(combine, name="combine.yaml")
        self.assertEqual(code, 0, text)
        code, text = self.run_config(combine, name="combine.yaml")
        self.assertIn("2 of 2 quizzes already exist", text)
        expected.update({"ไทย Map — Parts 1, 3": "C0,C1,C2,C5", "Everything": "C0,C1,C2,C3,C4,C5"})
        self.assertEqual(self.made(), expected)
        self.assertTrue(all(not q["visible"] for id, q in FakeSite.quizzes.items() if id != "src"))
        saved = (self.folder / "runs" / "combine-links.txt").read_text(encoding="utf-8")
        self.assertEqual(len(saved.splitlines()), 2)

    def test_combine_can_slide_and_windows_can_stand_alone(self):
        for title, codes in (("A", "C0"), ("B", "C3"), ("C", "C4")):
            FakeSite.quizzes[title] = FakeSite.make(title)
            FakeSite.quizzes[title]["options"]["filter"] = {"type": "Array", "on": "CODE", "value": codes}
        link = "https://helloquiz.app/quiz/"
        code, text = self.run_config(f"""
split:
  - {{link: {link}src, per_quiz: 2, sliding_window: 3, make_parts: false}}
""", "--plan")
        self.assertEqual(code, 0, text)
        self.assertEqual(text.strip().split(" (")[0], "ไทย Map — Parts 1-3")
        code, text = self.run_config(f"""
combine:
  - links: [{link}A, {link}B, {link}C]
    sliding_window: 2
""", "--plan")
        self.assertEqual(code, 0, text)
        self.assertEqual(len(FakeSite.quizzes), 4)
        titles = [line.strip().split(" (")[0] for line in text.splitlines()]
        self.assertEqual(titles, ["A + B", "B + C"])

    def test_config_mistakes_create_nothing(self):
        link = "https://helloquiz.app/quiz/src"
        for config, message in (
            (f"split:\n  - {{link: {link}, per_quiz: 2, sliding_window: 4}}", "sliding window is 4, but there are only 3"),
            (f"split:\n  - {{link: {link}, per_quiz: 2, sliding_window: 1}}", "at least 2"),
            (f"split:\n  - {{link: {link}, per_quiz: 2, window: 2}}", "unknown setting window"),
            (f"split:\n  - {{link: {link}}}", "per_quiz must be"),
            (f"split:\n  - link: {link}\n    per_quiz: 2\n    link: {link}", "appears twice"),
            (f"combine:\n  - [{link}]", "at least two links"),
            (f"combine:\n  - [{link}, {link}]", "listed twice"),
            ("combine:\n", "no entries yet"),
            (f"split:\n  - {{link: {link}, per_quiz: 2}}\ncombine:\n  - [{link}]", "separate files"),
        ):
            with self.subTest(message):
                code, text = self.run_config(config)
                self.assertEqual(code, 1, text)
                self.assertIn(message, text)
        self.assertEqual(len(FakeSite.quizzes), 1)

    def test_refuses_to_combine_different_maps(self):
        FakeSite.quizzes["other"] = FakeSite.make("Other")
        FakeSite.quizzes["other"]["options"]["geojson"] = "https://helloquiz.app/elsewhere.json"
        code, text = self.run_config(
            "combine:\n  - [https://helloquiz.app/quiz/src, https://helloquiz.app/quiz/other]"
        )
        self.assertEqual(code, 1)
        self.assertIn("different maps", text)

    def test_window_option_and_list_file(self):
        code, text = self.run_tool("https://helloquiz.app/quiz/src", "2", "--window", "3", "--plan")
        self.assertEqual(code, 0, text)
        self.assertIn("Parts 1-3 (5 entries)", text)
        code, text = self.run_tool("https://helloquiz.app/quiz/src", "2", "--window", "4", "--plan")
        self.assertEqual(code, 1)

    def test_refuses_maps_without_a_unique_code(self):
        same = [square(x, "SAME") for x in range(7)]
        with mock.patch.object(sys.modules[__name__], "FEATURES", same):
            code, text = self.run_tool("https://helloquiz.app/quiz/src", "2")
        self.assertEqual(code, 1)
        self.assertIn("Nothing was created", text)
        self.assertEqual(len(FakeSite.quizzes), 1)


if __name__ == "__main__":
    unittest.main()
