"""Split and recombine HelloQuiz map quizzes."""

import argparse
from dataclasses import dataclass, field
from getpass import getpass
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import sys
from tempfile import NamedTemporaryFile
from time import monotonic, sleep, time
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import Request, urlopen
import webbrowser

import browser_publish
from config_file import check_window, read_config


REDIRECT_URI = "http://127.0.0.1:8765/callback"
OAUTH_SCOPES = "quiz:add quiz:options:edit quiz:questions:edit"
TOKEN_FILE = Path(__file__).with_name(".helloquiz-token.json")
RUNS = Path(__file__).with_name("runs")


@dataclass
class Quiz:
    id: str
    title: str
    geojson: str
    original: dict | None
    options: dict


def quiz_id(link):
    url = urlsplit(link)
    match = re.fullmatch(r"/quiz/([A-Za-z0-9_-]+)/?", url.path)
    if url.scheme != "https" or url.netloc.lower() != "helloquiz.app" or not match:
        raise ValueError(f"Expected a HelloQuiz quiz link: {link}")
    return match[1]


def read_json(url):
    with urlopen(url, timeout=30) as response:
        return json.load(response)


def authorize_in_browser(client_id):
    state = secrets.token_urlsafe(32)
    params = urlencode({
        "client_id": client_id,
        "redirect_uri": REDIRECT_URI,
        "response_type": "code",
        "scope": OAUTH_SCOPES,
        "state": state,
    })
    result = {}

    class Callback(BaseHTTPRequestHandler):
        def log_message(self, *_):
            # The callback URL contains a short-lived credential.
            pass

        def do_GET(self):
            url = urlsplit(self.path)
            query = parse_qs(url.query)
            if url.path not in ("/callback", "/callback/"):
                self.send_error(404)
                return
            if not query.get("state"):
                if query.get("code"):
                    message = "The callback included an authorization code but no OAuth state"
                elif query.get("error"):
                    message = "The callback included an OAuth error but no OAuth state"
                else:
                    message = "The callback contained no OAuth parameters. Open the approval link from PowerShell"
                self.send_error(400, message)
                return
            if query["state"] != [state]:
                self.send_error(400, "This callback does not match the current login. Use the newest approval link")
                return

            code = query.get("code", [""])[0]
            if code:
                result["code"] = code
                message = b"Authorization received. Return to PowerShell."
            else:
                result["error"] = query.get("error", ["no authorization code"])[0]
                message = b"Authorization failed. Return to PowerShell."
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(message)))
            self.end_headers()
            self.wfile.write(message)

    authorization_url = f"https://helloquiz.app/oauth2/authorize?{params}"
    with HTTPServer(("127.0.0.1", 8765), Callback) as server:
        print("Approve the quiz permissions in your browser to continue.")
        print("If HelloQuiz opens your account page, open this link again in the browser where you're signed in:")
        print(authorization_url)
        webbrowser.open(authorization_url)
        deadline = monotonic() + 600
        while not result:
            server.timeout = max(0, deadline - monotonic())
            if not server.timeout:
                raise ValueError(
                    "Timed out waiting for HelloQuiz authorization. Check that the app's "
                    f"redirect URI is {REDIRECT_URI} and approve access in your browser."
                )
            server.handle_request()

    if "error" in result:
        raise ValueError(f"HelloQuiz authorization failed: {result['error']}")
    return result["code"]


def exchange_token(client_id, client_secret, code, grant_type):
    data = urlencode({
        "client_id": client_id,
        "client_secret": client_secret,
        "code": code,
        "grant_type": grant_type,
        "redirect_uri": REDIRECT_URI,
    }).encode("utf-8")
    request = Request(
        "https://helloquiz.app/api/oauth2/token", data=data,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    try:
        response = read_json(request)
    except HTTPError as error:
        if grant_type == "authorization_code" and error.code in (400, 401, 403):
            raise ValueError(
                f"Login problem: HelloQuiz refused the login (HTTP {error.code}). Check "
                "HELLOQUIZ_CLIENT_ID and HELLOQUIZ_CLIENT_SECRET in .env, and that the app's "
                f"redirect URI is {REDIRECT_URI}"
            ) from error
        raise
    if not response.get("access_token"):
        raise ValueError("HelloQuiz did not return an access token")
    return response


def save_tokens(client_id, response, previous_refresh_token=None):
    refresh_token = response.get("refresh_token") or previous_refresh_token
    if not refresh_token:
        raise ValueError("HelloQuiz did not return a refresh token for future runs")
    tokens = {
        "client_id": client_id,
        "access_token": response["access_token"],
        "refresh_token": refresh_token,
        "expires_at": time() + int(response.get("expires_in") or 86400),
    }
    with NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=TOKEN_FILE.parent,
        prefix=TOKEN_FILE.name + ".", delete=False,
    ) as file:
        temp_path = Path(file.name)
        try:
            json.dump(tokens, file)
            file.close()
            temp_path.replace(TOKEN_FILE)
        finally:
            file.close()
            temp_path.unlink(missing_ok=True)
    return tokens["access_token"]


def login(*, force=False):
    override = os.environ.get("HELLOQUIZ_ACCESS_TOKEN")
    if override and not force:
        return override

    from dotenv import load_dotenv

    load_dotenv(Path(__file__).with_name(".env"), interpolate=False)
    client_id = os.environ.get("HELLOQUIZ_CLIENT_ID") or input("HelloQuiz client ID: ").strip()
    if not client_id:
        raise ValueError("HelloQuiz client ID is required")

    cached = {}
    if not force:
        try:
            cached = json.loads(TOKEN_FILE.read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            pass
        if cached.get("client_id") != client_id:
            cached = {}
        if cached.get("access_token") and cached.get("expires_at", 0) > time() + 60:
            return cached["access_token"]

    client_secret = os.environ.get("HELLOQUIZ_CLIENT_SECRET") or getpass("HelloQuiz client secret: ")
    if not client_secret:
        raise ValueError("HelloQuiz client secret is required")
    refresh_token = cached.get("refresh_token")
    if refresh_token:
        try:
            response = exchange_token(client_id, client_secret, refresh_token, "refresh_token")
        except HTTPError as error:
            if error.code not in (400, 401):
                raise
            print("HelloQuiz couldn't renew the saved login. Please reconnect.")
        else:
            return save_tokens(client_id, response, refresh_token)

    code = authorize_in_browser(client_id)
    response = exchange_token(client_id, client_secret, code, "authorization_code")
    return save_tokens(client_id, response)


def quiz_api(path, *, token=None, method="GET", body=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    request = Request(f"https://helloquiz.app/api/quiz/{path}", data=data, method=method)
    if data is not None:
        request.add_header("Content-Type", "application/json")
    if token:
        request.add_unredirected_header("Authorization", f"Bearer {token}")
    try:
        response = read_json(request)
    except HTTPError as error:
        if token and error.code in (401, 403):
            raise ValueError(
                f"Login problem: HelloQuiz denied {method} {path} (HTTP {error.code}). "
                "Run python quiz_tool.py --login to reconnect"
            ) from error
        raise
    if response.get("error") is not False:
        raise ValueError(f"HelloQuiz {method} {path}: {response.get('message')}")
    return response.get("message")


def read_quiz(id, *, token=None):
    try:
        quiz = quiz_api(id, token=token)
    except HTTPError as error:
        if error.code in (400, 404):
            raise ValueError(f"HelloQuiz can't find {quiz_link(id)}. It may have been deleted") from error
        raise
    options = quiz.get("options") or {}
    if not options.get("geojson"):
        raise ValueError(f"{quiz['title']} is not a map quiz")
    return Quiz(id, quiz["title"], options["geojson"], quiz.get("remixOf"), options)


def read_features(url):
    data = read_json(url)
    if data.get("type") != "FeatureCollection":
        raise ValueError("Expected a GeoJSON FeatureCollection")
    return data["features"]


def selected_regions(quiz, features):
    options = quiz.options
    filter = options.get("filter") or {}
    kind = filter.get("type", "None")
    value = filter.get("value") or ""
    if kind == "None":
        selected = set(range(len(features)))
    elif kind == "DeselectAll":
        selected = set()  # Only the hand-picked shapes below are used.
    else:
        if kind == "Array":
            allowed = set(value.split(","))
            matches = allowed.__contains__
        elif kind == "Regex":
            matches = re.compile(value).search
        elif kind == "StartsWith":
            matches = lambda property_value: property_value.startswith(value)
        else:
            raise ValueError(f"Unknown HelloQuiz shape filter: {kind}")
        selected = {
            index for index, feature in enumerate(features)
            if matches(str((feature.get("properties") or {}).get(filter.get("on"), "")))
        }

    # HelloQuiz ignores a shape that is both included and excluded by hand.
    included = set(options.get("includeShapes") or [])
    excluded = set(options.get("excludeShapes") or [])
    selected = (selected | (included - excluded)) - (excluded - included)
    if not selected or not selected <= set(range(len(features))):
        raise ValueError(f"{quiz.title} has an empty or invalid region selection")
    return selected


def build_neighbors(features, regions):
    try:
        from shapely.geometry import shape
    except ImportError as error:
        raise ValueError("Install the map dependency with python -m pip install -r requirements.txt") from error

    shapes = {index: shape(features[index]["geometry"]) for index in sorted(regions)}
    boundaries = {index: geometry.boundary for index, geometry in shapes.items()}
    neighbors = {index: set() for index in shapes}
    for first, boundary in boundaries.items():
        for second, other in boundaries.items():
            if second > first and boundary.intersection(other).length > 0:
                neighbors[first].add(second)
                neighbors[second].add(first)

    if len(shapes) > 1:
        isolated = [index for index, adjacent in neighbors.items() if not adjacent]
        for index in isolated:
            closest = min(
                (other for other in shapes if other != index),
                key=lambda other: (shapes[index].distance(shapes[other]), other),
            )
            neighbors[index].add(closest)
            neighbors[closest].add(index)
    return neighbors


def split_regions(neighbors, size):
    if size < 1:
        raise ValueError("Group size must be a positive integer")
    remaining = set(neighbors)
    groups = []
    while remaining:
        target = min(size, len(remaining))
        group = set()
        while len(group) < target:
            adjacent = {index for index in remaining if neighbors[index] & group}
            if adjacent:
                addition = {min(adjacent)}
            elif target - len(group) >= 2:
                # Use a neighboring pair to start a group or fill two open spots.
                pair = next(
                    ((index, min(neighbors[index] & remaining))
                     for index in sorted(remaining) if neighbors[index] & remaining),
                    None,
                )
                addition = set(pair) if pair else {min(remaining)}
            else:
                addition = {min(remaining)}
            group.update(addition)
            remaining.difference_update(addition)
        groups.append(group)
    return groups


def group_by_question(neighbors, questions):
    """Merge regions that share a question, and drop regions that have none.

    Returns the neighbor map between units, and each unit's set of regions.
    """
    unit_of = {}
    for answers in questions.values():
        regions = answers & set(neighbors)
        if not regions:
            continue
        merged = set(regions)
        for region in regions:
            merged |= {other for other, unit in unit_of.items() if unit == unit_of.get(region)}
        for region in merged:
            unit_of[region] = min(merged)
    members = {}
    for region, unit in unit_of.items():
        members.setdefault(unit, set()).add(region)
    unit_neighbors = {
        unit: {
            unit_of[other] for region in regions for other in neighbors[region]
            if other in unit_of
        } - {unit}
        for unit, regions in members.items()
    }
    return unit_neighbors, members


def fit_title(title, suffix=""):
    """HelloQuiz allows 100 characters and shows repeated spaces as one."""
    return " ".join(title.split())[:100 - len(suffix)].rstrip() + suffix


def split_plan(quiz, features, size, questions):
    neighbors = build_neighbors(features, selected_regions(quiz, features))
    units, members = group_by_question(neighbors, questions)
    if not units:
        raise ValueError(f"{quiz.title} has no questions on its map")
    plan = []
    for number, group in enumerate(split_regions(units, size), 1):
        suffix = f" — Part {number}"
        regions = set().union(*(members[unit] for unit in group))
        plan.append({
            "title": fit_title(quiz.title, suffix),
            "entries": sum(bool(answers & regions) for answers in questions.values()),
            "region_indices": sorted(regions),
            "regions_without_neighbor": sorted(
                region for unit in group if not units[unit] & group for region in members[unit]
            ),
        })
    return plan


def add_filters(quiz, features, plan):
    """Give each part a website filter that matches its regions and nothing else."""
    properties = [feature.get("properties") or {} for feature in features]
    selected = {region for part in plan for region in part["region_indices"]}
    candidates = set.intersection(*(set(properties[region]) for region in selected))

    def values_for(name, regions):
        values = {properties[region][name] for region in regions}
        if any(
            not isinstance(value, str) or not value or value != value.strip() or "," in value
            for value in values
        ):
            return None
        matches = {index for index, item in enumerate(properties) if item.get(name) in values}
        return sorted(values) if matches == set(regions) else None

    for name in sorted(candidates):
        values = [values_for(name, part["region_indices"]) for part in plan]
        if all(values):
            for part, part_values in zip(plan, values):
                part["filter"] = {"on": name, "value": ",".join(part_values)}
            return
    raise ValueError(
        f"The map data for {quiz.title} has no unique code for its regions, "
        "so the website can't split or combine it"
    )


def combine_plan(quizzes, features):
    original = quizzes[0].original
    if not original or any(
        not quiz.original or quiz.original["id"] != original["id"]
        or quiz.geojson != quizzes[0].geojson for quiz in quizzes
    ):
        raise ValueError("Choose parts of the same original quiz that share a GeoJSON file")
    regions = set()
    for quiz in quizzes:
        regions.update(selected_regions(quiz, features))
    return {"title": f"{original['title']} — Combined", "region_indices": sorted(regions)}


def read_questions(id, token=None):
    """Map each question ID to its set of regions. One question can cover several."""
    questions = {}
    for question in quiz_api(f"{id}/question", token=token):
        answer = question["answer"]
        try:
            questions[question["id"]] = {
                int(region) for region in (answer if isinstance(answer, list) else [answer])
            }
        except (TypeError, ValueError) as error:
            raise ValueError(f"Question {question.get('question')!r} has no map region") from error
    return questions


def wanted_questions(questions, regions):
    return {id for id, answers in questions.items() if answers & set(regions)}


def quiz_link(id):
    return f"https://helloquiz.app/quiz/{id}"


def publish_quiz(source_id, features, plan, source_questions, token):
    regions = set(plan["region_indices"])
    desired = wanted_questions(source_questions, regions)
    if not desired:
        raise ValueError(f"{plan['title']} has no source questions")

    new_id = quiz_api(
        "new", token=token, method="POST",
        body={"title": plan["title"], "remixOf": source_id},
    )
    if not isinstance(new_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", new_id):
        raise ValueError("HelloQuiz did not return a quiz ID after creation")

    try:
        inherited = set(read_questions(new_id, token))
        quiz_api(
            new_id, token=token, method="PATCH",
            body={
                "visible": False,
                "options": {
                    "filter": {"type": "None", "on": None, "value": None},
                    "includeShapes": [],
                    "excludeShapes": sorted(set(range(len(features))) - regions),
                },
                "questions": {
                    "add": sorted(desired - inherited),
                    "remove": sorted(inherited - desired),
                },
            },
        )
        saved = read_quiz(new_id, token=token)
        if selected_regions(saved, features) != regions:
            raise ValueError("saved regions differ from the plan")
        if set(read_questions(new_id, token)) != desired:
            raise ValueError("saved questions differ from the plan")
    except (ValueError, OSError, KeyError) as error:
        raise ValueError(
            f"Created {plan['title']} ({quiz_link(new_id)}), but could not verify it: {error}"
        ) from error
    return new_id


def check_quiz(new_id, features, regions, desired, *, wait=40):
    """Read a quiz back from HelloQuiz until it matches the plan."""
    deadline = monotonic() + wait
    while True:
        problem = None
        try:
            saved = quiz_api(new_id)
            quiz = Quiz(new_id, saved["title"], saved["options"]["geojson"],
                        saved.get("remixOf"), saved["options"])
            if saved.get("visible") is not False:
                problem = "it is still public"
            elif selected_regions(quiz, features) != set(regions):
                problem = "its regions differ from the plan"
            elif set(read_questions(new_id)) != set(desired):
                problem = "its questions differ from the plan"
        except (ValueError, OSError, KeyError) as error:
            problem = str(error)
        if not problem:
            return
        if monotonic() >= deadline:
            raise ValueError(f"{quiz_link(new_id)} was created, but {problem}")
        sleep(2)


def save_run(path, run):
    path.parent.mkdir(exist_ok=True)
    temp_path = path.with_suffix(".tmp")
    temp_path.write_text(json.dumps(run, indent=2, ensure_ascii=False), encoding="utf-8")
    temp_path.replace(path)


def slide(items, size):
    """Overlapping runs of items: with size 3, items 1-3, then 2-4, then 3-5."""
    if size > len(items):
        raise ValueError(
            f"The sliding window is {size}, but there are only {len(items)} parts. "
            f"Use {len(items)} or less"
        )
    return [
        (start + 1, start + size, items[start:start + size])
        for start in range(len(items) - size + 1)
    ]


class Library:
    """Reads quizzes and maps from HelloQuiz, each at most once per run."""

    def __init__(self):
        self.cache = {}

    def get(self, read, key):
        if (read, key) not in self.cache:
            self.cache[read, key] = read(key)
        return self.cache[read, key]

    def quiz(self, id):
        return self.get(read_quiz, id)

    def features(self, quiz):
        return self.get(read_features, quiz.geojson)

    def questions(self, id):
        return self.get(read_questions, id)

    def ancestors(self, id):
        """The quiz itself, then what it was remixed from, and so on."""
        seen = []
        while id and id not in seen:
            try:
                quiz = self.quiz(id)
            except (ValueError, OSError):
                break  # An original that was deleted can't be remixed.
            seen.append(id)
            id = (quiz.original or {}).get("id")
        return seen


@dataclass
class Job:
    """Quizzes to create from one source, with a file that remembers progress."""
    path: Path
    about: dict
    source_id: str
    features: list
    questions: dict
    parts: list
    inputs: list = field(default_factory=list)  # The quizzes you listed, to show before creating.

    @property
    def missing(self):
        return [part for part in self.parts if not part.get("done")]

    def save(self):
        save_run(self.path, {**self.about, "parts": self.parts})


def make_job(name, about, source_id, features, questions, parts, *, inputs, fresh):
    path = RUNS / f"{name}.json"
    if path.exists() and not fresh:
        parts = json.loads(path.read_text(encoding="utf-8"))["parts"]
    return Job(path, about, source_id, features, questions, parts, inputs)


def describe_input(library, quiz):
    regions = selected_regions(quiz, library.features(quiz))
    entries = len(wanted_questions(library.questions(quiz.id), regions))
    return {"id": quiz.id, "title": quiz.title, "entries": entries}


def split_jobs(library, entry, *, fresh=False):
    quiz = library.quiz(quiz_id(entry["link"]))
    features, questions = library.features(quiz), library.questions(quiz.id)
    size, window = entry["per_quiz"], entry["sliding_window"]
    parts = split_plan(quiz, features, size, questions)
    add_filters(quiz, features, parts)
    name = f"{quiz.id}-{size}"
    about = {"source": quiz_link(quiz.id), "size": size}
    inputs = [describe_input(library, quiz)]
    split = make_job(name, about, quiz.id, features, questions, parts, inputs=inputs, fresh=fresh)
    jobs = [split] if entry["make_parts"] else []
    if window:
        windows = []
        # Use the saved parts, so that the windows match quizzes made earlier.
        for first, last, group in slide(split.parts, window):
            regions = {region for part in group for region in part["region_indices"]}
            windows.append({
                "title": fit_title(quiz.title, f" — Parts {first}-{last}"),
                "entries": len(wanted_questions(questions, regions)),
                "region_indices": sorted(regions),
            })
        add_filters(quiz, features, windows)
        jobs.append(make_job(
            f"{name}-window{window}", {**about, "sliding_window": window},
            quiz.id, features, questions, windows, inputs=inputs, fresh=fresh,
        ))
    return jobs


def combined_title(quizzes):
    names = [re.fullmatch(r"(.+) — Part (\d+)", quiz.title) for quiz in quizzes]
    if all(names) and len({name[1] for name in names}) == 1:
        numbers = [int(name[2]) for name in names]
        if numbers == list(range(numbers[0], numbers[0] + len(numbers))):
            listed = f"{numbers[0]}-{numbers[-1]}"
        else:
            listed = ", ".join(map(str, numbers))
        return fit_title(names[0][1], f" — Parts {listed}")
    return fit_title(" + ".join(quiz.title for quiz in quizzes))


def combine_quizzes(library, ids, title=None):
    """Plan one quiz with everything in the given ones. Returns its source and plan."""
    quizzes = [library.quiz(id) for id in ids]
    names = ", ".join(quiz.title for quiz in quizzes)
    if len({quiz.geojson for quiz in quizzes}) > 1:
        raise ValueError(f"These quizzes use different maps, so they can't be combined: {names}")
    features = library.features(quizzes[0])
    regions = set().union(*(selected_regions(quiz, features) for quiz in quizzes))
    desired = set().union(*(library.questions(id) for id in ids))

    # Remix the closest quiz they all come from, because it has all of their questions.
    chains = [library.ancestors(id) for id in ids]
    for source_id in chains[0]:
        if not all(source_id in chain for chain in chains):
            continue
        source = library.quiz(source_id)
        if source.geojson != quizzes[0].geojson:
            continue
        questions = library.questions(source_id)
        if wanted_questions(questions, regions) == desired:
            part = {
                "title": fit_title(title) if title else combined_title(quizzes),
                "entries": len(desired),
                "region_indices": sorted(regions),
            }
            add_filters(source, features, [part])
            return source_id, features, questions, part
    raise ValueError(
        f"These quizzes don't come from the same original quiz with the same questions, "
        f"so they can't be combined: {names}"
    )


def combine_jobs(library, entry, *, fresh=False):
    ids = [quiz_id(link.strip()) for link in entry["links"]]
    if len(set(ids)) < len(ids):
        raise ValueError("The same link is listed twice in one combination")
    title, window = entry["title"], entry["sliding_window"]
    groups = [(title, ids)]
    if window:
        groups = [
            (fit_title(title, f" — {first}-{last}") if title else None, group)
            for first, last, group in slide(ids, window)
        ]
    jobs = []
    for group_title, group in groups:
        key = hashlib.sha256(json.dumps([group_title, sorted(group)]).encode("utf-8")).hexdigest()[:12]
        source_id, features, questions, part = combine_quizzes(library, group, group_title)
        jobs.append(make_job(
            f"combine-{key}", {"combined": [quiz_link(id) for id in group]},
            source_id, features, questions, [part],
            inputs=[describe_input(library, library.quiz(id)) for id in group], fresh=fresh,
        ))
    return jobs


def plan_config(config, *, fresh=False):
    """Plan every entry before anything is created, so that mistakes show up first."""
    library, jobs = Library(), {}
    for section, plan in (("split", split_jobs), ("combine", combine_jobs)):
        for number, entry in enumerate(config[section], 1):
            try:
                planned = plan(library, entry, fresh=fresh)
            except (ValueError, OSError, KeyError) as error:
                where = f"{section} entry {number}: " if len(config["split"] + config["combine"]) > 1 else ""
                raise ValueError(f"{where}{error}. Nothing was created") from error
            for job in planned:
                jobs.setdefault(job.path, job)  # The same work listed twice is done once.
    return list(jobs.values())


def show_parts(parts):
    for part in parts:
        link = quiz_link(part["id"]) if part.get("done") else "not made yet"
        print(f"  {part['title']} ({part['entries']} entries): {link}")


def show_plan(jobs):
    """Show each quiz that was listed, followed by what will be made from it."""
    shown = None
    for job in jobs:
        if job.inputs != shown:
            shown = job.inputs
            print("\nQuiz to split:" if len(shown) == 1 else "\nQuizzes to combine:")
            for quiz in shown:
                print(f"  {quiz['title']} ({quiz['entries']} entries): {quiz_link(quiz['id'])}")
            print("Result:")
        show_parts(job.parts)
    missing = sum(len(job.missing) for job in jobs)
    print(f"\nThis will make {missing} new {'quiz' if missing == 1 else 'quizzes'}.")


def ask(question):
    sys.stdout.flush()
    try:
        return input(question).strip().lower()
    except EOFError as error:
        raise ValueError(
            "Stopped because there was no answer. No new quizzes were created. "
            "Add --yes to skip the question"
        ) from error


def confirm_jobs(load, path=None, *, yes=False):
    """Show the plan and ask if it is right. After a no or a mistake, reread the file and ask again.

    Returns None if the user stops. Without a file there is nothing to reread, so a no stops.
    """
    while True:
        try:
            jobs = load()
        except (ValueError, OSError, KeyError) as error:
            if yes or not path or not path.exists():
                raise
            print(f"Error: {error}")
        else:
            if yes or not any(job.missing for job in jobs):
                return jobs
            show_plan(jobs)
            answer = None
            while answer not in ("y", "yes", "n", "no"):
                answer = ask("Is this the right quiz and result? [y/n] ")
            if answer in ("y", "yes"):
                return jobs
        if not path:
            print("Stopped. No new quizzes were created. Run it again with the right link or number.")
            return None
        if ask(f"Fix {path.name} and save it, then press Enter to check again, or q to quit: ") in ("q", "quit"):
            print("Stopped. No new quizzes were created.")
            return None


def write_links(path, parts):
    path.write_text(
        "".join(f"{part['title']}: {quiz_link(part['id'])}\n" for part in parts), encoding="utf-8"
    )


def run_jobs(jobs, *, fresh=False, links=None):
    """Create every missing quiz on the website. A stopped run continues where it left off."""
    total = sum(len(job.parts) for job in jobs)
    missing = sum(len(job.missing) for job in jobs)
    if total > missing:
        print(f"{total - missing} of {total} quizzes already exist. Add --new to make another set.")
        for job in jobs:
            show_parts([part for part in job.parts if part.get("done")])
    if missing:
        print(f"Making {missing} quizzes:" if missing > 1 else "Making 1 quiz:", flush=True)
        try:
            with browser_publish.open_browser() as context:
                page = browser_publish.sign_in(context)
                for job in jobs:
                    publish_job(page, job)
        except (ValueError, OSError, KeyError) as error:
            again = "the same command without --new" if fresh else "the same command"
            raise ValueError(f"{error}\nRun {again} to continue from here") from error
    for job in jobs:
        write_links(job.path.with_suffix(".txt"), job.parts)
    saved = jobs[0].path.with_suffix(".txt")
    if links:
        saved = links
        write_links(links, [part for job in jobs for part in job.parts])
    print(f"Done. Links saved to {saved}")


def publish_job(page, job):
    for part in job.missing:
        if not part.get("id"):
            part["id"] = browser_publish.create_quiz(page, job.source_id, part["title"])
            job.save()
        browser_publish.configure_quiz(
            page, part["id"], part["title"], part["filter"]["on"], part["filter"]["value"]
        )
        check_quiz(
            part["id"], job.features, part["region_indices"],
            wanted_questions(job.questions, part["region_indices"]),
        )
        part["done"] = True
        job.save()
        show_parts([part])
        sys.stdout.flush()


def read_link_list(path):
    lines = Path(path).read_text(encoding="utf-8-sig").splitlines()
    links = [line.strip() for line in lines if line.strip()]
    if len(links) < 2:
        raise ValueError("List at least two HelloQuiz links, one per line")
    return links


def run_with_api(args):
    if args.group_size is not None:
        quiz = read_quiz(quiz_id(args.source))
        features = read_features(quiz.geojson)
        plan = split_plan(quiz, features, args.group_size, read_questions(quiz.id))
        source_id = quiz.id
        inputs = [quiz]
    else:
        inputs = [read_quiz(quiz_id(link)) for link in read_link_list(args.source)]
        features = read_features(inputs[0].geojson)
        plan = [combine_plan(inputs, features)]
        source_id = inputs[0].original["id"]
    if args.plan:
        print(json.dumps(plan, indent=2))
        return

    token = login(force=args.login)
    source_questions = {}
    for quiz in inputs:
        selected = selected_regions(quiz, features)
        source_questions.update(
            (id, answers) for id, answers in read_questions(quiz.id, token).items()
            if answers & selected
        )
    completed = 0
    try:
        for output in plan:
            new_id = publish_quiz(source_id, features, output, source_questions, token)
            completed += 1
            print(f"{output['title']}: {quiz_link(new_id)}", flush=True)
    except (ValueError, OSError, KeyError) as error:
        raise ValueError(
            f"Verified {completed} of {len(plan)} quizzes before publishing stopped: {error}"
        ) from error
    print("Done")


def main():
    parser = argparse.ArgumentParser(description="Split or combine HelloQuiz map quizzes")
    parser.add_argument(
        "source", nargs="?",
        help="Config file (.yaml), HelloQuiz link to split, or text file of links to combine",
    )
    parser.add_argument("group_size", nargs="?", type=int, help="Number of entries per part, with a link")
    parser.add_argument("--window", type=int, help="Also combine this many neighboring parts at a time")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--plan", action="store_true", help="Show the quizzes without creating them")
    mode.add_argument("--login", action="store_true", help="Sign in to HelloQuiz without creating quizzes")
    parser.add_argument("--new", action="store_true", help="Make another set of quizzes you already made")
    parser.add_argument("--yes", action="store_true", help="Don't ask if the plan is right before creating quizzes")
    parser.add_argument("--api", action="store_true", help="Use the HelloQuiz API instead of the website")
    args = parser.parse_args()
    is_config = bool(args.source) and args.source.lower().endswith((".yaml", ".yml"))
    is_link = bool(args.source) and "://" in args.source
    if not args.source and not args.login:
        parser.error("Give a config file, a HelloQuiz link, or a text file of links")
    if is_link and args.group_size is None:
        parser.error("Give the number of entries per quiz after the link")
    if args.source and not is_link and args.group_size is not None:
        parser.error("The number of entries per quiz only goes with a HelloQuiz link")
    if is_config and args.window is not None:
        parser.error("Set sliding_window in the config file instead of using --window")
    if args.api and (is_config or args.window is not None):
        parser.error("Config files and sliding windows use the website, so leave out --api")
    # Keep quiz titles in any script from stopping a run on older consoles.
    sys.stdout.reconfigure(errors="replace")

    try:
        if not args.source:
            if args.api:
                login(force=True)
            else:
                with browser_publish.open_browser() as context:
                    browser_publish.sign_in(context)
            print("Login works. It is saved for future runs.")
            return
        if args.group_size is not None and args.group_size < 1:
            raise ValueError("Group size must be a positive integer")
        if args.api:
            run_with_api(args)
            return

        def load():
            if is_config:
                config = read_config(args.source)
            elif is_link:
                config = {"combine": [], "split": [{
                    "link": args.source, "per_quiz": args.group_size,
                    "sliding_window": check_window(args.window), "make_parts": True,
                }]}
            else:
                config = {"split": [], "combine": [{
                    "links": read_link_list(args.source), "title": None,
                    "sliding_window": check_window(args.window),
                }]}
            return plan_config(config, fresh=args.new)

        if args.plan:
            for job in load():
                show_parts(job.parts)
            return
        jobs = confirm_jobs(load, None if is_link else Path(args.source), yes=args.yes)
        if jobs is None:
            return
        links = RUNS / f"{Path(args.source).stem}-links.txt" if is_config else None
        run_jobs(jobs, fresh=args.new, links=links)
    except (ValueError, OSError, KeyError) as error:
        parser.exit(1, f"Error: {error}\n")


if __name__ == "__main__":
    main()
