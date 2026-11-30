# Campaign Comment Insights

A re-runnable Python pipeline for the WEFRA LIFE case study (fictional client Halvoria Pharma). One
command takes one delivery folder, cleans the CSVs, loads them into SQLite, adds openFDA side-effect
data for each active ingredient, classifies every new or changed comment with an LLM (Gemini), and
exports the results. A small Flask page shows the report.

```
python main.py data/delivery_X  ->  clean -> load -> openFDA -> LLM -> export CSV   (writes campaigns.db)
python -m report.app            ->  reads campaigns.db -> web report                (never calls the LLM)
```

**Current results (delivery_1 + delivery_2):** 3,464 comments, all analysed. 155 are flagged as a
possible side effect and listed for human review (Calmeryn Night 57, Dermolyx 51, Gastrelle 45, and
2 comments whose post does not exist).

## Setup

Requires Python 3.10 or later.

### Linux / macOS

```bash
python3 -m venv .venv
source .venv/bin/activate
cp .env.example .env
```

### Windows PowerShell

```powershell
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
Copy-Item .env.example .env
```

### Windows Command Prompt

```bat
py -3 -m venv .venv
.venv\Scripts\activate.bat
copy .env.example .env
```

After activating the virtual environment, install dependencies on any platform:

```bash
python -m pip install -r requirements.txt
```

Add your Gemini API key to `.env` (free key: https://aistudio.google.com/apikey):

```dotenv
GEMINI_API_KEY=your_key_here
```

Never commit `.env` or share its API key. `.env.example` lists every setting with an explanation.

The delivery CSVs from the case study are not in the repository. Copy them into `data/`, so the folders
are `data/delivery_1/` and `data/delivery_2/`. For Bonus A, copy `labelled_sample.csv` to `data/labelled_sample.csv`.

## How to run

```bash
python main.py data/delivery_1        # process one delivery (works for any future delivery folder)
python main.py data/delivery_2
python -m report.app                  # report at http://127.0.0.1:5000
python -m pytest                      # tests (no API calls)
python evaluate.py                    # Bonus A: compare stored LLM labels with data/labelled_sample.csv
python evaluate.py --live             # Bonus A: test the current prompt on the 20 samples (2 API requests)
python watch.py                       # Bonus B: process new delivery folders automatically (Ctrl+C to stop)
```

- The database is `campaigns.db`. Use `--db other.db` for another file (and `REPORT_DB=other.db` for the report).
- Every run prints what it did and appends it with timestamps to `logs/pipeline.log`.
- The required CSV is written to `output/classified_comments.csv` with exactly the columns
  `comment_id, topic, sentiment, side_effect_flag, reason` (`side_effect_flag` is `true`/`false`).
- On the free Gemini tier a big delivery may not finish in one day (see [LLM settings](#llm-settings)).
  Just run the same command again: it continues where it stopped.

## Database

SQLite, seven tables. The schema is in [schema.sql](schema.sql).

```mermaid
erDiagram
    products ||--o{ campaigns : "has"
    campaigns ||--o{ posts : "has"
    posts |o--o{ comments : "has (post_id can be NULL = orphan)"
    comments ||--o| comment_analysis : "analysed once"
    products }o..o{ openfda_reactions : "by ingredient_name (no FK)"

    products {
        TEXT product_id PK
        TEXT product_name
        TEXT category
        TEXT form
        TEXT active_ingredient
        TEXT ingredient_name
        DATE launch_date
    }
    campaigns {
        TEXT campaign_id PK
        TEXT product_id FK
        TEXT campaign_name
        DATE start_date
        DATE end_date
        INTEGER budget_eur
        TEXT target_age
    }
    posts {
        TEXT post_id PK
        TEXT campaign_id FK
        TEXT platform
        TIMESTAMP published_at
        INTEGER impressions
        INTEGER likes
    }
    comments {
        TEXT comment_id PK
        TEXT post_id FK "nullable"
        TEXT post_id_raw
        TEXT author_handle
        TIMESTAMP created_at
        TIMESTAMP edited_at
        TEXT comment_text "nullable"
        INTEGER likes
    }
    openfda_reactions {
        TEXT ingredient_name PK
        TEXT reaction_term PK
        INTEGER report_count
        TEXT fetched_at
    }
    deliveries {
        TEXT folder PK
        TEXT fingerprint
        TEXT status
        TEXT processed_at
        TEXT summary
    }
    comment_analysis {
        TEXT comment_id PK, FK
        TEXT topic
        TEXT sentiment
        INTEGER side_effect_flag
        TEXT reason
        TEXT analysed_text
        TEXT decided_by
        TEXT analysed_hash
        TEXT prompt_hash
        TEXT model
        TEXT raw_response
        TEXT analysed_at
    }
```

Design decisions:
- **`comment_analysis` is its own table**, not columns in `comments`. Loading data and analysing it are
  separate steps, and the table also stores how each result was made (model, prompt hash, raw LLM
  answer, `decided_by`), so every label can be traced.
- **`openfda_reactions` is keyed by ingredient, not product.** openFDA is queried per ingredient, so two
  products with the same ingredient share one set of counts instead of storing copies.
- **`comments.post_id` may be NULL**, with the original value kept in `post_id_raw` (see the orphan question below).
- **`deliveries` stands on its own** (no relationships): every run records which delivery folder it
  processed, a fingerprint of the files, and whether it finished. The watcher (Bonus B) uses it.
- The database enforces the labels: `CHECK` constraints only allow the six topics and three sentiments,
  and `topic = 'side_effect'` exactly when `side_effect_flag = 1`.

## Data cleaning

All cleaning is code in [pipeline/clean.py](pipeline/clean.py), so every delivery gets the same rules. My
rules: **fix only what I am sure about** (otherwise store NULL and log a warning, never guess), and
**never delete anything that could hide a side effect** (only exact duplicate rows are dropped).

Main problems found in delivery_1 (full list with numbers and reasons: [Cleaning Notes](Cleaning%20Notes.md)):

| Problem | What I did |
|---|---|
| Exact duplicate rows (75 comments, 1 campaign, 1 post) | Dropped the copies |
| Five timestamp formats (ISO, `...Z`, `13.08.2026 17:52`, `12/31/2025 02:16 PM`, Unix numbers) | Converted all to `YYYY-MM-DD HH:MM:SS`, treated as UTC |
| Broken IDs (`P1` instead of `P01`) | Fixed, the pattern is clear |
| German number format (`25.000` budget, `86.073` impressions) | Read the dot as a thousands separator |
| Platform spellings (`FB`, `IG`, `Insta`, `tiktok`, `YT`...) | Mapped to Facebook, Instagram, TikTok, YouTube |
| Missing impressions | NULL, not guessed |
| Broken encoding (`fÃ¼r`), HTML codes (`&lt;3`), extra spaces | Repaired, unescaped, trimmed |
| Empty or placeholder text (`NULL`, `n/a`) | Stored as NULL, not sent to the LLM |
| Spam | **Kept.** A spam comment can contain a side effect (`CM002737` was edited to add "My skin got red and swollen") |
| Ingredient includes strength (`Diphenhydramine HCl 50 mg`) | Added a cleaned `ingredient_name` for openFDA, kept the original |

### Some comments point to posts that do not exist. What did I do with them, and why?

**I kept them.** 25 comments in delivery_1 (29 after delivery_2) point to posts like `PO9682`, while
the real posts are `PO0001`–`PO0072` (and `PO0101`–`PO0114` in delivery_2). This is not a typo I could fix, so their `post_id` is stored as
NULL and the original ID is kept in `post_id_raw`.

Why not delete them: some of them describe possible side effects, for example `CM000276`: "my mouth is
like a desert every morning now" (dry mouth). In pharma every possible side effect must be reviewed by
a human, and the missing post doesn't change that. So they are classified like every other comment,
appear in the review list marked **"post missing"** with their original post ID, and get their own row
in the sentiment chart. If the post arrives in a later delivery, the comment is linked automatically.

## openFDA enrichment

Each run queries `https://api.fda.gov/drug/event.json` once per cleaned ingredient, with `search` on the
ingredient and `count=patient.reaction.reactionmeddrapt.exact`, so openFDA does the counting. The top 10
reactions are stored in `openfda_reactions` with a fetch timestamp. If a request fails, the previously
stored results are kept.

These are counts of adverse-event *reports*, not proof that the ingredient caused the reaction, and not
comparable 1:1 with comment counts (reports often involve other drugs and prescription strengths).

## LLM classification

Model: `gemini-3.5-flash-lite` (free tier). Prompt: [prompts/classify.md](prompts/classify.md). Code:
[pipeline/classify.py](pipeline/classify.py). For each comment the LLM returns `topic`, `sentiment`,
`side_effect_flag` and a short English `reason`.

### The side-effect rule: never miss one

A false alarm costs a reviewer one minute; a missed side effect is the one error that is not acceptable.
So the flag does not depend on the LLM alone:

1. **Prompt:** "when in doubt, flag it", with German/English examples of hard cases: side effects
   inside praise, in other people ("my grandma was confused"), blamed on something else ("probably the
   pizza"), joked about, hidden in spam, and negations that are *not* side effects ("null Nebenwirkungen").
2. **Structured output:** Gemini must answer in a fixed JSON schema with only the allowed labels, so
   answers cannot be unreadable.
3. **Consistency:** if the LLM says topic `side_effect` *or* sets the flag, both are set. A conflict
   always resolves towards flagging.
4. **Keyword safety net:** German and English symptom words (Übelkeit, Schwindel, Ausschlag, nausea,
   dizzy, rash, metallic taste...) force the flag on even if the LLM said no (`decided_by = keyword_override`).
5. **Failures:** missing or invalid answers are retried once. If they still fail, the comment is flagged
   for review (`decided_by = llm_failed`) and retried on the next run. Nothing disappears silently.

The report shows how each flag was decided (LLM, keyword override, analysis failed).

### Only new or changed comments go to the LLM

`comment_analysis` stores a hash of the text that was analysed and a hash of the prompt. A comment is
sent to the LLM only if it has no analysis yet, its text changed, the prompt changed, or the last
attempt failed. Everything else is skipped.

### LLM settings

Comments are sent in batches. The free tier allows 15 requests per minute and 500 per day, so the
defaults in `.env.example` are:

| Setting | Default | Why |
|---|---|---|
| `CLASSIFY_BATCH_SIZE` | 10 | ~3,000 comments in ~300 requests (fits in one day). Bigger batches save requests but raise the risk that the model mixes up comments. |
| `CLASSIFY_MAX_REQUESTS` | 450 | Stays under the daily quota. Comments not reached are picked up by the next run. |
| `CLASSIFY_REQUEST_INTERVAL_SECONDS` | 5 | 12 requests per minute, under the limit of 15. |

On a per-minute rate limit the pipeline waits 60 seconds and retries once. When the daily quota is used
up it stops cleanly and leaves the rest for the next run. With a paid tier I would use batch size 1
with parallel requests, or Gemini's Batch API (cheaper, asynchronous), which suits deliveries that arrive as files.

## Report

`python -m report.app`, then open http://127.0.0.1:5000. One Flask page with server-rendered HTML/CSS
charts (no JavaScript chart library, so the numbers are real text and the page works offline). It
opens the database read-only and never calls the LLM. It shows:

- **Sentiment per campaign:** a positive / neutral / negative bar with percentages and the number of
  comments. Comments without a post get their own row.
- **Side-effect comments per product** next to the top 10 openFDA reactions for its ingredient, with
  how many flags came from the LLM, the keyword net, or failed analyses.
- **Needs human review:** every flagged comment with its reason, post, platform, campaign and product.
  Failed analyses and comments without a post come first. Filters by product, source and text search.
- A warning banner if some comments are not analysed yet, so a half-finished run never looks complete.

## New deliveries (delivery_2)

`python main.py data/delivery_2` uses the same pipeline. delivery_2 has no `products.csv`; the loader
uses the products already in the database. Every record is inserted or updated by its ID, so a re-run
cannot create duplicates. A comment with a newer `edited_at` replaces the old version, and an older copy
can never overwrite a newer edit (logged as `stale`). Details: [Cleaning Notes, Part B](Cleaning%20Notes.md).

First run of delivery_2 (from `logs/pipeline.log`):

```
campaigns  inserted     1 | updated    0 | unchanged     0 | stale   0 | rejected   0
posts      inserted    14 | updated    0 | unchanged     0 | stale   0 | rejected   0
comments   inserted   434 | updated   30 | unchanged    39 | stale   0 | rejected   0
classification {'classified': 456, 'keyword_override': 3, 'failed': 0, 'no_text': 5, 'unchanged': 3000, 'deferred': 0, 'api_requests': 46}
```

The 30 updated comments were edited. 15 of them added a new sentence describing a possible side effect,
so they were analysed again. Running delivery_2 a **second time** changes nothing and makes no LLM calls:

```
campaigns  inserted     0 | updated    0 | unchanged     1 | stale   0 | rejected   0
posts      inserted     0 | updated    0 | unchanged    14 | stale   0 | rejected   0
comments   inserted     0 | updated    0 | unchanged   503 | stale   0 | rejected   0
classification {'classified': 0, 'keyword_override': 0, 'failed': 0, 'no_text': 0, 'unchanged': 3464, 'deferred': 0, 'api_requests': 0}
```

## Bonus A: checking the AI

`python evaluate.py` compares the stored labels with the team's 20 labelled comments
(`data/labelled_sample.csv`). It reads the database, so it makes no API calls.

| Field | Agreement |
|---|---|
| topic | 20/20 |
| side_effect_flag | 20/20 (3 of 3 side effects found, 0 missed, 0 false alarms) |
| sentiment | 19/20 |

**Where it went wrong, and why:** `CM001873` "Hmm great taste, works fast. Felt a bit sick afterwards
but probably the pizza" was labelled negative by the team and positive by the LLM. The cause is my
prompt: it contained a nearly identical example labelled `positive`, and the model followed it.

**The fix:** I changed that example to `negative` and tested the new prompt with `python evaluate.py --live`,
which classifies only the 20 sample comments (2 requests) and writes nothing to the database. Two runs
both gave **20/20 on all three fields**.

The stored results (database, `output/classified_comments.csv`, the numbers in this README) were
produced with the previous prompt, so they still contain this error. The pipeline stores a hash of the
prompt, so the next run re-classifies every comment with the fixed prompt automatically (~350 requests,
so on the free tier plan for most of a day's quota).

One caveat: the prompt has five more examples of a praising comment that mentions a side effect, all
labelled `positive`. The team's label suggests they count such comments as negative, but one labelled
example is not enough to change all of them. I would ask the team which rule they use.

**What the 20 comments can't show:** 20 comments with only 3 side effects is a sanity check, not proof.
The sample has none of the hard cases (kidney values, a confused grandmother), and my prompt examples
were written from the same kind of comments as the data, which probably makes agreement look better
than it would on real comments.

**A better check on the whole dataset:** `evaluate.py` also compares the LLM with the keyword safety
net on every analysed comment. This found two things:
- All 10 keyword overrides are false alarms ("was worried about feeling groggy, but nothing like that").
  The LLM understood the negation; the keywords did not. That is acceptable under the side-effect rule.
- With the first keyword list, 27 comments the LLM flagged matched no keyword ("weird metallic taste",
  "my mouth is like a desert", "rote Pünktchen um den Mund", "die Haut sieht dünner aus"). If the LLM
  had failed on those, the safety net would have missed them. I added these phrasings to the keyword
  list (with tests). Now every LLM-flagged comment also has a keyword match, with no new false alarms.

## Bonus B: automation

`python watch.py` watches `data/` and runs the same pipeline (`run_delivery` from `main.py`) whenever a
delivery folder needs it. It checks every 30 seconds; stop it with Ctrl+C. I chose a small Python
watcher over n8n or Make: no extra service to install, and it reuses the pipeline code unchanged.

How it decides what to run: every pipeline run, manual or automatic, writes a row to the `deliveries`
table with the folder, a fingerprint (hash of the CSV files), the time and the status. The watcher
processes a folder when:

| Situation | What happens |
|---|---|
| New folder with delivery CSVs | Processed |
| Files changed since the last run (e.g. a corrected export) | Processed again |
| Last run `incomplete` (daily LLM quota ran out) or `failed` | Retried, at most once per hour |
| Already processed and unchanged | Skipped |
| Same files as a delivery that was already processed (a renamed or copied folder) | Skipped: a delivery is identified by its files, not only its name |
| Files written in the last 10 seconds | Skipped for now, so a folder that is still being copied is not read |

Folders are processed in natural order (`delivery_2` before `delivery_10`). Because loading and
classification are idempotent, processing a folder again is always safe.

The terminal only shows a message when something changes, plus a "still alive" line every 5 minutes:

```
watcher: started. Watching data/ every 30s (alive message every 5 min, Ctrl+C to stop)
watcher: delivery_3: files are still being written -> waiting
watcher: delivery_3: new delivery -> processing
watcher: delivery_3: finished, done (comments inserted 1, updated 0; LLM requests 1)
watcher: d: same files as delivery_2, already processed -> skipped
watcher: broken: FAILED: ParserError: ... -> will retry after 60 min or when its files change
watcher: delivery_3: removed from data (its data stays in the database)
watcher: still alive, 3 delivery folder(s), 1 not finished. Next check in 30s
```

A failed delivery is reported once (with the full error below it), not on every check. If a check
itself fails, for example because a manual run is writing to the database at the same moment, the
watcher logs it and tries again on the next check instead of stopping.

To run it on a schedule instead of keeping it open, `python watch.py --once` checks once and exits,
for example every 15 minutes with cron:

```
*/15 * * * * cd /path/to/project && .venv/bin/python watch.py --once
```

Note: the first time the watcher starts, it processes deliveries that were run before the
`deliveries` table existed. That is harmless (nothing is duplicated), but with the fixed prompt from
Bonus A it re-classifies every comment once (~350 requests).

## What I would do next with more time

**Turn it into an online tool for the team**
- **Upload deliveries in the browser** instead of copying folders into `data/`, and watch the pipeline
  run with live progress messages (for example over WebSockets): reading, cleaning, how many comments
  are classified so far, warnings and errors.
- **Connect directly to where the exports already are**, so nobody has to upload by hand: for example
  the client's SharePoint, a cloud storage bucket, or the social media tool's API. The user picks the
  files from there, and results (the classified CSV, the report) can be written back to the same
  place. The watcher already identifies deliveries by their content, so a connector only has to fetch
  the files; the rest of the pipeline stays the same. Access would use an app with the narrowest
  permissions, with secrets outside the code, and the personal data in the comments (author names,
  health information) stays within what the client allows.
- **Work on the flagged comments in the page:** label them (confirmed side effect / false alarm), add a
  comment, or correct a value, for example add a missing product or campaign so an orphan comment can
  be linked. Every change is stored with who made it and when, because in pharma the review itself
  has to be traceable. Confirmed false alarms also become new test data for the prompt.
- **A customisable report:** filter by platform, product, campaign and time period, add more widgets
  when the team needs them, and download the report (for example as PDF or CSV).

**Improve the analysis**
- **Re-classify all comments with the fixed prompt** (see Bonus A) and ask the team how they label the
  sentiment of praise that mentions a side effect.
- **Fix the keyword negation false alarms.** All 10 keyword overrides are comments like "was worried
  about feeling groggy, but nothing like that". The LLM got them right; the keywords don't understand negation.
- **A bigger labelled test set** with the hard cases, measured per batch size (1 / 10 / 20), to turn
  "batch size 10 is fine" from a reasoned choice into a measured one.
- **Compare comment symptoms with openFDA terms**, to highlight side effects that are *not* in the
  openFDA top list. Those are the most interesting ones for a pharmacovigilance expert.

**Scale and infrastructure**
- **Bonus C: Docker with PostgreSQL.** For Postgres, the SQL would move behind one small database layer
  selected by `DATABASE_URL`; today the code uses `sqlite3` directly.
- **Faster watcher checks for large archives.** The watcher re-hashes every delivery file on every check
  (about 3 seconds per GB of CSVs). Caching each file's fingerprint by its size and modification time
  would make unchanged folders almost free to check. Reading the `deliveries` table is not the issue:
  it has one row per delivery, and even 100,000 rows load in about 150 ms.

## Project structure

```
main.py                 one command per delivery
pipeline/clean.py       cleaning rules
pipeline/load.py        schema, insert-or-update by ID, orphan handling
pipeline/openfda.py     openFDA enrichment
pipeline/classify.py    LLM classification and side-effect safeguards
pipeline/export.py      output/classified_comments.csv
prompts/classify.md     the prompt
report/                 Flask report page
evaluate.py             Bonus A: LLM labels vs the team's labels, keyword cross-check
watch.py                Bonus B: runs the pipeline when a new delivery folder appears
pipeline/deliveries.py  which delivery folders were processed (used by main.py and watch.py)
schema.sql, erd.mmd     database schema and diagram
tests/                  pytest tests (no API calls)
Cleaning Notes.md       every data problem found, with numbers and reasons
AI_LOG.md               AI tools used and what I had to correct
```
