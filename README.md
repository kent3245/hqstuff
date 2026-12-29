# HelloQuiz Split and Combine

[HelloQuiz](https://helloquiz.app) has map quizzes for learning places, such as the districts of a state. Some have 50 or more entries, which is a lot to learn at once. This tool makes smaller practice quizzes from them in your own HelloQuiz account and gives you a link to each one.

It does three things:

- **Split:** cuts one big quiz into parts, keeping neighboring places together where it can. A quiz with 54 entries at 9 per quiz becomes 6 parts.
- **Sliding window:** joins neighboring parts so you can review them together. With 6 parts and a window of 3, you also get Parts 1-3, 2-4, 3-5 and 4-6.
- **Combine:** joins quizzes you choose into one.

You list what you want in a YAML file and run one command. The tool shows you the quiz and the result, and asks if they're right. Once you say yes, it opens a browser window, creates each quiz, hides it from search, and checks that it has the right entries.

This is a personal project and isn't affiliated with HelloQuiz.

| File | What it's for |
| --- | --- |
| `split.yaml` | The quizzes you want to split |
| `combine.yaml` | The quizzes you want to combine |
| `run.cmd` | The command you run |
| `quiz_tool.py` | Plans the quizzes and runs each step |
| `browser_publish.py` | Creates the quizzes on the HelloQuiz website |
| `config_file.py` | Reads and checks the YAML files |

## Set up

You need Windows, Python 3.10 or newer, Chrome or Edge, and a HelloQuiz account.

```powershell
python -m venv venv
venv\Scripts\python.exe -m pip install -r requirements.txt
./run --login
```

`--login` opens a browser window where you sign in to HelloQuiz. It uses the Chrome or Edge you already have, with a separate profile saved in `.helloquiz-browser`. Treat that folder like a password.

## Run from a file

Use `split.yaml` to cut quizzes into smaller ones, and `combine.yaml` to join quizzes. Add `--plan` to preview.

```powershell
./run split.yaml --plan
./run split.yaml
./run combine.yaml
```

`split.yaml`:

```yaml
split:
  - link: https://helloquiz.app/quiz/AAA
    per_quiz: 10
    sliding_window: 3
  - link: https://helloquiz.app/quiz/BBB
    per_quiz: 15
```

`combine.yaml`, where each inner list becomes one quiz:

```yaml
combine:
  - [https://helloquiz.app/quiz/CCC, https://helloquiz.app/quiz/DDD]
  - title: My own title
    links: [https://helloquiz.app/quiz/CCC, https://helloquiz.app/quiz/EEE]
```

| Setting | What it does |
| --- | --- |
| `per_quiz` | Entries in each part. The last part gets any remainder. |
| `sliding_window` | Also combines this many neighboring parts at a time. With 6 parts, 3 makes 1-3, 2-4, 3-5 and 4-6. It is an error if there are fewer parts than this. Works on a split, or on a combination written with `links`. |
| `make_parts` | Set to `false` to make only the sliding window quizzes. |
| `title` | Names a combined quiz. Without it, the tool makes a name from the quizzes. |

### Check it's the right quiz

Before creating anything, the tool shows each quiz's title and number of entries, and what it will make:

```text
Quiz to split:
  Uttar Pradesh Districts (latin) (75 entries): https://helloquiz.app/quiz/AKtH9tufGCfE
Result:
  Uttar Pradesh Districts (latin) — Part 1 (38 entries): not made yet
  Uttar Pradesh Districts (latin) — Part 2 (37 entries): not made yet

This will make 2 new quizzes.
Is this the right quiz and result? [y/n]
```

- `y` or `yes` creates the quizzes.
- `n` or `no` creates nothing. Fix the YAML file, save it, and press Enter to check it again. This repeats until you say yes, or type `q` to quit.

A mistake in the file, such as a missing `per_quiz`, also lets you fix it and check again. If every quiz was already made, there is nothing to ask. When you use a link instead of a file, `n` stops, and you run the command again with the right link.

The whole file is checked before anything is created. Quizzes in one combination must use the same map and come from the same original quiz.

Finished quizzes are unlisted, but each one is public for a few seconds while it is being set up. The tool works the website in a browser window, so leave that window alone until it prints `Done`. Links are saved in `runs`, with everything from one file in `runs/split-links.txt` or `runs/combine-links.txt`. If a run stops partway, run the same command again to continue.

## Run without a file

```powershell
./run "<quiz-url>" 10
./run "<quiz-url>" 10 --window 3
./run quizzes.txt
```

`quizzes.txt` has one link per line, and all of them become one quiz.

| Option | What it does |
| --- | --- |
| `--plan` | Shows the quizzes without creating them. |
| `--window 3` | Adds a sliding window. |
| `--new` | Makes everything again, even quizzes that were already made. |
| `--yes` | Creates the quizzes without asking if they're right. |
| `--login` | Signs in without creating anything. |
| `--api` | Uses the HelloQuiz API instead of the website. |

Only map quizzes work, and their map data needs a unique code for each region.

## API

API access is given on request by HelloQuiz. Put your app's `HELLOQUIZ_CLIENT_ID` and `HELLOQUIZ_CLIENT_SECRET` in `.env`, and register `http://127.0.0.1:8765/callback` as its redirect URI. Connect with `./run --login --api`.

## How it's built

### Tech stack

| Tool | What it does here |
| --- | --- |
| Python 3.10+ | Runs everything |
| Playwright | Controls Chrome or Edge to create quizzes on the HelloQuiz website |
| Shapely | Works out which map regions border each other |
| PyYAML | Reads `split.yaml` and `combine.yaml` |
| python-dotenv | Loads API keys from `.env`, only for `--api` |
| HelloQuiz's public quiz data and GeoJSON maps | Supply each quiz's questions and region shapes |

### Architecture

`run.cmd` starts `quiz_tool.py`, which has `config_file.py` read and check the YAML file, then downloads each quiz's questions and map from HelloQuiz. For a split, it uses Shapely to find neighboring regions, grows groups of the size you chose from them, and joins consecutive groups for a sliding window; for a combine, it merges the regions of the listed quizzes and finds the original quiz they all came from. Every planned quiz becomes a title plus a filter of unique region codes, and the whole plan is checked before anything is created. `browser_publish.py` then uses Playwright, with a saved login, to remix the source quiz, unlist it and apply the filter, after which `quiz_tool.py` reads the new quiz back to confirm that its regions and questions match the plan. Progress is saved in `runs` after each step, so a stopped run can continue without making duplicates.
