# Wordwell

Wordwell uses FastAPI, SQLite, and a vanilla JavaScript frontend. Each learner has separate Homework and Personal reading plans, saved article positions, vocabulary, and check results.

## Run locally

Use Python 3.11 or newer. Install dependencies before going offline.

```sh
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-runtime.txt
python -m backend.seed
python -m uvicorn backend.main:app --host 127.0.0.1 --port 3000
```

On Windows use `.venv\Scripts\activate` instead of `source`. Open http://127.0.0.1:3000. API documentation is at http://127.0.0.1:3000/docs. Seeding loads the verified content index. Create accounts in the app to begin. Repeat runs preserve existing accounts and progress. Set `DATABASE_URL=sqlite:///data/new-classroom.sqlite3` before running both commands to start with a separate database.

## Get started

1. Open the landing page and select **Get started** for a new account or **Log in** for an existing one.
2. Enter your name, email address, and password, then choose **Student** or **Teacher**.
3. A teacher receives a classroom code. A student can enter the code during registration or later from **Homework**. Students can use **Personal** before joining a classroom.
4. Use **Sign out** in the workspace menu when you finish.

## Demo classroom

For presentations, build a ready-made classroom and show one-click demo accounts on the landing and login pages:

```sh
python -m backend.demo --fresh
WORDWELL_DEMO=1 python -m uvicorn backend.main:app --host 127.0.0.1 --port 3000
```

On Windows PowerShell set the variable with `$env:WORDWELL_DEMO="1"` first. `--fresh` deletes the database and rebuilds the demo, so use a separate `DATABASE_URL` if you keep real accounts. The demo has a teacher (Malika Karimova, class code `WORDWELL`), Aziza (halfway through), Javohir (new) and three classmates. Every demo account also accepts the password `wordwell-demo`. `render.yaml` publishes the demo on Render, and [the presenter script](docs/demo-script.md) lists what to show.

## Data and analysis

The reading snapshot contains 200 Simple English Wikipedia, 60 Frontiers for Young Minds, and 40 Global Voices readings with contributor attribution and licenses. Finder results require a verified occurrence of a focus word and favor articles with more focus words. With live search enabled, sparse matches can be supplemented with attributed excerpts from Simple English or English Wikipedia. If a term has no verified source, Wordwell keeps the vocabulary entry and reports the gap. Levels are heuristic CEFR estimates.

To rebuild the corpus, install `requirements.txt` and the spaCy English model with `python -m spacy download en_core_web_sm`. Set `INGEST_CONTACT` to the team contact before running the collector scripts. The collectors keep raw responses in `data/raw/`, which is excluded from source and from the backup. Run `python -m ingest.analyze` and `python -m ingest.coverage` after collecting.

The reader uses contextual Russian rules and its local glossary. Set `WORDWELL_LIVE_SEARCH=1` in `.env` to look up unfamiliar words in Wiktionary when reading, adding personal words, or receiving homework words. Opening the vocabulary list can also fill in missing meanings on older entries. An OpenAI-compatible provider configured in `.env` can supply contextual and vocabulary translations.

## Verification and deployment scope

```sh
python -m pip install -r requirements.txt
python -m pytest -q
```

Sign-in uses HTTP-only sessions and salted password hashes. Email ownership verification and password recovery are separate features. [API contract](docs/api.md)
