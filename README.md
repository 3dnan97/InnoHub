# Campaign Comment Insights

A Python project for analyzing the fictional Halvoria Pharma campaign comments in the WEFRA LIFE case study. It cleans delivery CSVs and loads them into SQLite; openFDA enrichment, LLM classification, and the web report are planned next.

## Current Status

CSV cleaning and SQLite loading are implemented, including duplicate handling, idempotent updates, and retaining comments whose posts are missing. openFDA enrichment, LLM classification, and the web report are not implemented yet.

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

Add your Gemini API key to `.env`:

```dotenv
GEMINI_API_KEY=your_key_here
```

Never commit `.env` or share its API key. `.env.example` contains safe defaults and placeholders.

## Run the Pipeline

Run one delivery folder from the project root, example:

```bash
python main.py data/delivery_1
```

The default SQLite database is `campaigns.db`. To choose another database file, pass `--db`:

```bash
python main.py data/delivery_1 --db path/to/another.db
```

Run logs are printed in the terminal and appended to `logs/pipeline.log`.


## Data Cleaning

See [Cleaning Notes](Cleaning%20Notes.md) for the data issues found and the decisions made to handle them.