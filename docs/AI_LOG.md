# AI Log

## Tools I used

Claude (Opus 5.6), working as a coding agent in Claude Code. It read the brief, compared the tracks, profiled the data, wrote the code and tests, and drafted these documents.

## Three prompts that mattered

_To be chosen and written by Seemaparvez from the exported history._

1.
2.
3.

## Where the AI was wrong

- **A test that proved nothing.** The AI wrote a test that uploaded a formula to check the export was safe. The bad value was in the city column, so the row was rejected and the export was empty, and the test passed anyway. Rereading it exposed the gap. It now checks that the row really is exported.
- **A suggestion that was wrong.** With no majority price for 4347 Ash Ave, the trusted-source rule suggested $341,000. The clean reference file says $322,000. This is why the app asks a person and does not apply the suggestion.
- **An incomplete count.** The first look at the file reported 22 dates that could be read two ways. It only counted dates written with dashes. With slashes included there are 39.

## How I verified the work

- Automated tests cover each rule, merging, decisions, undo and the full page flow on a real Postgres database.
- The output for the 30 houses in `properties.csv` is compared with that file, field by field. No published value differs.
- A second file, `data/followup-feed.csv`, has mistakes the first did not: a lost zero, `$189K`, new column names, a street typo, unit numbers and a ZIP from the wrong state.
- The main flow was run in a real browser at phone and desktop size.
- _Seemaparvez's own hand checks go here._

## What I did without AI

_To be written by Seemaparvez._

## Full history

_Link added when the history is exported._
