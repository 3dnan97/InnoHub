# Campaign Comment Insights

A Python project for analyzing the fictional Halvoria Pharma campaign comments in the WEFRA LIFE case study. It cleans delivery CSVs, loads them into SQLite, and enriches products with openFDA reaction counts. LLM classification and the web report are planned next.

## Current Status

CSV cleaning, SQLite loading, and openFDA enrichment are implemented. The loader handles duplicate rows, idempotent updates, and comments whose posts are missing. LLM classification and the web report are not implemented yet.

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

## openFDA Enrichment

Each pipeline run queries openFDA once per distinct cleaned active ingredient for its top 10 reported reaction terms. Results and their fetch timestamps are stored by ingredient and reaction term in the `openfda_reactions` table in `campaigns.db`; products link to them through `ingredient_name`. If an API request fails, previously stored results for that ingredient are kept.

These are counts from FAERS adverse-event reports, not proof that a product caused a reaction or estimates of how often it occurs. See the [openFDA drug event API](https://open.fda.gov/apis/drug/event/) documentation.


## Data Cleaning

See [Cleaning Notes](Cleaning%20Notes.md) for the data issues found and the decisions made to handle them.