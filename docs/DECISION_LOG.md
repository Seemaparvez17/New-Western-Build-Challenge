# Decision Log

## The user and the problem, in my own words

The user is a data or operations manager at a property company who receives listing files from five sources. They need one list everyone can rely on, and an answer to "who changed this, and why?" Success is a short list of real decisions each week, not an argument about whose spreadsheet is right.

## Five decisions I made

1. **Decision (product):** A value we do not believe becomes a blank with a question. / **Options:** guess the most likely value, drop the row, or ask. / **Why:** People stop trusting a tool after one confident wrong price. Missing beds do not stop a house from being used. A missing price does.
2. **Decision (product):** Rows merge automatically only when address, city and state match. Look-alike addresses are put to a person. / **Options:** trust the source ID, merge on matching details, or match on address. / **Why:** The data notes say the ID is unreliable. The 120 addresses share only 30 sets of details, so merging on details would erase up to 90 addresses without anyone noticing.
3. **Decision (product):** A person settles price disagreements. For other fields the most common value wins, then the most trusted source. / **Options:** always use the newest, the most trusted, or an average. / **Why:** Price drives the investment. For 4347 Ash Ave the trusted-source rule would have picked $341,000, and the clean reference file says $322,000.
4. **Decision (technical):** Store the original rows and the human decisions, and rebuild clean data from them. / **Options:** edit records in place and keep a change log. / **Why:** Undo becomes "leave it out", and history cannot drift from the data. The cost is rebuilding after each change, which takes well under a second at this size.
5. **Decision (hosting):** Vercel for the app and Neon for Postgres. / **Options:** Render, Fly.io, or a small server. / **Why:** Both are free at this scale and deploy from GitHub. Data lives outside the app, so it survives a redeploy.

## Assumptions

- **One address is one house.** Units are kept separate. If a source writes addresses very differently, such as by parcel number, matching would need that number.
- **County records know the building, and sellers know the price.** This decides ties. If it is wrong, the order is one line per list in `houses.py`.
- **A newer file has newer listing details.** A price in this week's file replaces last week's without a question. If files can arrive out of order, we would need a "data as of" date.
- **A file writes its dates one way.** We read 03-04-2026 as day first only when at least five clear dates in the file, and no contrary ones, are written that way.

## What I cut

- **Logins and roles.** The brief asks for no login wall, and identity would take time from the cleaning logic.
- **Editing rules on screen.** The rules are shown in plain words, but changing them safely needs a preview of its effects.
- **A live AI matching feature.** Look-alikes in this data have completely different street names, so a model would have no more evidence than the reviewer.

## What broke

- The first deploy failed. A bundle setting in `vercel.json` made Vercel look for functions in an `api` folder this app does not have. Naming the framework (`fastapi`) and removing that setting fixed it.
- Pressing Enter after typing a price approved the suggestion instead of saving the typed value, because the browser uses the first button in a form. Suggestions now have their own form.
- The original rows showed their columns in a shuffled order. Postgres `jsonb` does not keep key order, so the column is now `json`.

## Hosting and cost

Vercel Hobby and Neon Free, $0 a month. With 1,000 people tomorrow, the first problems would be shared data with no logins, then Neon's free compute hours and Vercel's free CPU hours.

## If I had one more week

1. **Logins with reviewer roles**, because an audit trail is only as good as the names in it.
2. **Rules a manager can edit**, with a preview of which records each change would affect.
3. **Scheduled imports and a weekly quality email per source**, so bad feeds are caught without anyone opening the app.
