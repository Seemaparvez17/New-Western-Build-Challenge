# Clean Listings

Turns messy property files into listings a team can trust, with a record of what was fixed, what was flagged, and what a person still has to decide.

**Live URL:** https://clean-listings.vercel.app  
**Track:** 3, Messy Property Data  
**Video walkthrough:** _added after recording_

## The problem

Listing data arrives from five sources that disagree. The same house shows up several times, prices are off by a digit, and ZIP codes are cut short. Because nobody can see what was changed or why, every team keeps its own spreadsheet.

## What I built

1. **Import** a CSV, or press *Try it with the sample file*. You see a preview, and nothing goes live yet.
2. **Overview** shows what arrived, what a rule fixed, what waits for a person, and which source is getting better or worse.
3. **Review** asks the questions a rule should not answer. Approve the suggestion, enter your own value, or reject it.
4. **Houses** opens any record and shows its full history: from what, to what, by whom, and why.
5. **Download** the clean file. Any import or decision can be undone.

On the challenge file, 187 rows become 120 houses. 112 are ready to use, and 8 are held until someone confirms the price.

## Key decisions

The full list is in the [decision log](docs/DECISION_LOG.md). The top three:

- **A doubtful value becomes a blank with a question, never a guess.** A house without a believable price stays out of the clean file.
- **Different addresses never merge on their own.** The 120 addresses share only 30 sets of matching lot size, year, value and rent. A wrong merge hides a real house, while a missed one only shows a house twice.
- **Clean data is rebuilt, never edited.** Original rows and human decisions are stored, and the clean picture is worked out from them. That makes undo simple and history complete.

## Architecture

```
CSV -> app/files.py -> imports + raw_rows (Postgres, never edited)
                              |
              app/engine/rules.py    clean each row, note every change
              app/engine/houses.py   merge rows, find questions, apply decisions
                              |
       app/main.py + templates  <->  decisions (append-only, undo is recorded)
```

- **Python and FastAPI**, with server-rendered pages and no JavaScript.
- **Postgres on Neon** and **hosting on Vercel**, both on free plans, so $0 a month at this scale.
- `app/engine` has no database or web code, so its tests are fast and simple.

## Running locally

You need Python 3.12 or newer and a Postgres database.

```bash
git clone https://github.com/Seemaparvez17/New-Western-Build-Challenge.git
cd New-Western-Build-Challenge
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
export DATABASE_URL=...        # your Postgres connection string
uvicorn app.main:app --reload
```

Open http://localhost:8000. Tables are created on the first visit. `DATABASE_URL` is the only setting.

## Tests

```bash
pytest                                       # rules and merging
TEST_DATABASE_URL=... pytest                 # adds the page and database tests
```

Use an empty database for `TEST_DATABASE_URL`, because the tests clear its tables. They cover each cleaning rule, merging, source disagreements, human decisions, undo, bad files and unsafe text. One test compares the result with the clean reference file: every value we publish for those 30 houses must match it.

## AI usage

See the [AI log](docs/AI_LOG.md), which links to the exported history.

## Known limitations

- There are no logins. Anyone with the link can import, decide or undo, and names are typed, not verified.
- Limits, city spellings and ZIP checks cover the states in this data. They are in `app/engine/rules.py`, and changing them needs a code change.
- Files are limited to CSV, 4 MB and 5,000 rows.
- The clean picture is rebuilt after each change. That is fine for thousands of rows, not for millions.
