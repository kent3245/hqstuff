# HelloQuiz Quiz Tool

Splits HelloQuiz map quizzes into smaller ones, combines quizzes, and prints a link to each result.

## Set up

```powershell
python -m venv venv
venv\Scripts\python.exe -m pip install -r requirements.txt
.\run --login
```

`--login` opens a browser window where you sign in to HelloQuiz. It uses the Chrome or Edge you already have, with a separate profile saved in `.helloquiz-browser`. Treat that folder like a password.

## Run from a file

Use `split.yaml` to cut quizzes into smaller ones, and `combine.yaml` to join quizzes. Add `--plan` to preview.

```powershell
.\run split.yaml --plan
.\run split.yaml
.\run combine.yaml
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

The whole file is checked before anything is created. Quizzes in one combination must use the same map and come from the same original quiz.

All quizzes are unlisted. The tool works the website in a browser window, so leave that window alone until it prints `Done`. Links are saved in `runs`, with everything from one file in `runs/split-links.txt` or `runs/combine-links.txt`. If a run stops partway, run the same command again to continue.

## Run without a file

```powershell
.\run "<quiz-url>" 10
.\run "<quiz-url>" 10 --window 3
.\run quizzes.txt
```

`quizzes.txt` has one link per line, and all of them become one quiz.

| Option | What it does |
| --- | --- |
| `--plan` | Shows the quizzes without creating them. |
| `--window 3` | Adds a sliding window. |
| `--new` | Makes everything again, even quizzes that were already made. |
| `--yes` | Doesn't ask before making more than 25 quizzes. |
| `--login` | Signs in without creating anything. |
| `--api` | Uses the HelloQuiz API instead of the website. |

Only map quizzes work, and their map data needs a unique code for each region.

## API

API access is given on request by HelloQuiz. Put your app's `HELLOQUIZ_CLIENT_ID` and `HELLOQUIZ_CLIENT_SECRET` in `.env`, and register `http://127.0.0.1:8765/callback` as its redirect URI. Connect with `.\run --login --api`.

## Test

```powershell
venv\Scripts\python.exe -m unittest discover tests
```
