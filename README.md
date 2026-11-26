# Campaign Comment Insights

A Python project for analyzing the fictional Halvoria Pharma campaign comments in the WEFRA LIFE case study. The planned pipeline will load delivery CSVs into a database, classify comments with an LLM, enrich product data using openFDA, and provide a small web report.

## Current Status

Project setup is in place. The data pipeline, database loading, openFDA enrichment, classification workflow, and report are not implemented yet.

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

The delivery pipeline command will be documented here once `main.py` is implemented.
