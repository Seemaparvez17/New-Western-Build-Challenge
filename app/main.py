"""Web pages. Each route loads the current picture, then shows it or records one action."""

from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from . import files, store
from .engine import houses as engine
from .engine import rules
from .engine.types import HOUSE_FIELDS, LABELS

HERE = Path(__file__).parent
SAMPLES = {"messy": "messy-properties.csv", "followup": "followup-feed.csv"}

app = FastAPI(title="Clean Listings", docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
pages = Jinja2Templates(directory=HERE / "templates")
pages.env.globals.update(LABELS=LABELS, STATUS=files.STATUS, show=engine.show)
pages.env.filters["when"] = lambda t: t.astimezone(store.LOCAL_TIME).strftime("%b %-d, %-I:%M %p CT") if t else ""


@app.middleware("http")
async def same_site_only(request: Request, call_next):
    """Refuse form posts sent from another website."""
    origin = request.headers.get("origin")
    if request.method == "POST" and origin and urlsplit(origin).netloc != request.headers.get("host"):
        return Response("This form was sent from another site.", status_code=403)
    return await call_next(request)


def reviewer(request: Request) -> str:
    return unquote(request.cookies.get("reviewer", ""))[:40].strip() or "Guest reviewer"


def page(request, name, status_code=200, **context):
    context |= {"me": reviewer(request), "path": request.url.path}
    return pages.TemplateResponse(request, name, context, status_code=status_code)


def go(url: str):
    return RedirectResponse(url, status_code=303)


def questions(result) -> dict[str, list]:
    """Split open questions into the three piles a reviewer works through."""
    piles = {"prices": [], "facts": [], "same": []}
    for issue in result.issues:
        piles["same" if issue.kind == "same_house" else "prices" if issue.blocks else "facts"].append(issue)
    return piles


def source_scores(result, imports) -> list[dict]:
    """Score each source in each live import, oldest first, so a trend is visible."""
    by_source = defaultdict(lambda: defaultdict(list))
    for row in result.rows:
        by_source[row.source][row.import_id].append(row)
    names = {i["id"]: i["filename"] for i in imports}
    lines = []
    for source, per_import in by_source.items():
        history = [{"import_id": i, "file": names.get(i, ""), "score": engine.quality(rows), "rows": len(rows)}
                   for i, rows in sorted(per_import.items())]
        newest = per_import[history[-1]["import_id"]]
        worst = Counter(p.field for r in newest for p in r.problems).most_common(1)
        lines.append({"source": source, "history": history, "now": history[-1]["score"],
                      "change": history[-1]["score"] - history[-2]["score"] if len(history) > 1 else None,
                      "worst": f"{LABELS[worst[0][0]]} ({worst[0][1]})" if worst else "None"})
    return sorted(lines, key=lambda line: line["now"])


# --- reading ---------------------------------------------------------------------------------

@app.get("/", response_class=HTMLResponse)
def overview(request: Request):
    with store.connect() as db:
        result, imports = store.load(db), store.list_imports(db)
        recent = db.execute("SELECT * FROM activity ORDER BY id DESC LIMIT 8").fetchall()
    live = [i for i in imports if i["status"] == "live"]
    table = engine.problem_table(result)
    repeats = sum(len(h.rows) for h in result.houses) - len(result.houses)
    return page(request, "overview.html", result=result, live=live, recent=recent, table=table, repeats=repeats,
                piles=questions(result), statuses=Counter(h.status for h in result.houses),
                unusable=engine.unusable(result.rows, result.houses),
                fixed=sum(line["auto"] for line in table), sources=source_scores(result, live))


@app.get("/houses", response_class=HTMLResponse)
def house_list(request: Request, q: str = "", status: str = ""):
    with store.connect() as db:
        result = store.load(db)
    words = q.lower().split()
    found = [h for h in result.houses if (not status or h.status == status)
             and all(w in f"{h.key} {h.values.get('zip') or ''}".lower() for w in words)]
    return page(request, "houses.html", houses=found[:300], total=len(found), q=q, status=status,
                statuses=Counter(h.status for h in result.houses))


@app.get("/houses/{house_id}", response_class=HTMLResponse)
def house_detail(request: Request, house_id: str):
    with store.connect() as db:
        result = store.load(db)
    house = result.by_id.get(house_id)
    if not house:
        raise HTTPException(404, "This house is not in the live data. Its import may have been undone.")
    # Newest human choices first, then the rules in the order they ran.
    history = sorted(house.changes, key=lambda c: c.rule != "decision")
    return page(request, "house.html", house=house, history=history, fields=HOUSE_FIELDS)


@app.get("/review", response_class=HTMLResponse)
def review(request: Request, pile: str = "", saved: int = 0):
    return review_page(request, pile, saved=saved)


def review_page(request, pile, saved=0, error="", status_code=200):
    with store.connect() as db:
        result, decisions = store.load(db), store.list_decisions(db)
    piles = questions(result)
    if pile not in piles:
        pile = next((name for name, issues in piles.items() if issues), "prices")
    last = next((d for d in decisions if d["id"] == saved and not d["undone_at"]), None)
    return page(request, "review.html", status_code, piles=piles, pile=pile, last=last, error=error,
                decisions=decisions[:30], by_id=result.by_id,
                ids={h.key: h.id for h in result.houses})


@app.get("/rules", response_class=HTMLResponse)
def rule_book(request: Request):
    return page(request, "rules.html", rules=rules.RULES, limits=rules.LIMITS, ratio=rules.PRICE_TO_ARV,
                physical=engine.TRUST_PHYSICAL, market=engine.TRUST_MARKET)


@app.get("/export.csv")
def export(everything: bool = False):
    with store.connect() as db:
        result = store.load(db)
    chosen = [h for h in result.houses if everything or h.status in ("ready", "gaps")]
    name = "all-houses.csv" if everything else "clean-houses.csv"
    return Response(files.write_csv(chosen), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"})


@app.get("/health")
def health():
    with store.connect() as db:
        db.execute("SELECT 1")
    return {"ok": True}


# --- importing ---------------------------------------------------------------------------------

@app.get("/import", response_class=HTMLResponse)
def import_page(request: Request):
    return show_import_page(request)


def show_import_page(request, error="", status_code=200):
    with store.connect() as db:
        imports = store.list_imports(db)
    return page(request, "import.html", status_code, imports=imports, error=error)


@app.post("/import")
def upload(request: Request, file: UploadFile | None = File(None), sample: str = Form("")):
    if sample in SAMPLES:
        name = SAMPLES[sample]
        content = (HERE.parent / "data" / name).read_bytes()
    elif file and file.filename:
        name, content = Path(file.filename).name[:120], file.file.read(files.MAX_BYTES + 1)
    else:
        return show_import_page(request, "Choose a CSV file first.", 400)
    try:
        rows, ignored = files.read_csv(content)
    except files.BadFile as problem:
        return show_import_page(request, str(problem), 400)
    print_of_file = store.file_fingerprint(content)
    with store.connect() as db:
        same = store.find_duplicate(db, print_of_file)
        if same:
            return go(f"/imports/{same['id']}?again=1")
        return go(f"/imports/{store.stage_import(db, name, print_of_file, rows, ignored, reviewer(request))}")


@app.get("/imports/{import_id}", response_class=HTMLResponse)
def import_detail(request: Request, import_id: int, again: bool = False):
    with store.connect() as db:
        item = store.get_import(db, import_id)
        if not item:
            raise HTTPException(404, "There is no import with that number.")
        if item["status"] in ("undone", "discarded"):
            return page(request, "import_detail.html", item=item, again=again, report=None)
        now = store.load(db)
        after = store.load(db, import_id) if item["status"] == "staged" else now
        imports = store.list_imports(db)
    return page(request, "import_detail.html", item=item, again=again, report=import_report(item, now, after, imports))


def import_report(item, now, after, imports) -> dict:
    """What this file brought, and for a preview, what it would do to live data."""
    rows = [r for r in after.rows if r.import_id == item["id"]]
    others = [r for r in now.rows if r.import_id != item["id"]]
    touched = [h for h in after.houses if any(r.import_id == item["id"] for r in h.rows)]
    before = {h.key: h for h in now.houses} if item["status"] == "staged" else {}
    price_moves = [{"house": h, "old": before[h.key].values["list_price"], "new": h.values["list_price"]}
                   for h in touched if h.key in before
                   and before[h.key].values["list_price"] != h.values["list_price"]]
    keys = {h.key for h in touched}
    score, usual = engine.quality(rows), engine.quality(others)
    return {
        "score": score, "usual": usual, "poor": usual is not None and score < usual - 10,
        "houses": len(touched), "new_houses": len([h for h in touched if h.key not in before]),
        "known_houses": len([h for h in touched if h.key in before]),
        "price_moves": price_moves, "rejected": [r for r in rows if r.rejected],
        "questions": len([i for i in after.issues if i.house_key in keys]),
        "table": engine.problem_table(after, item["id"]),
        "sources": source_scores(engine.Result([], [], rows), imports),
    }


@app.post("/imports/{import_id}/{action}")
def move_import(request: Request, import_id: int, action: str):
    target = {"add": "live", "discard": "discarded", "undo": "undone"}.get(action)
    if not target:
        raise HTTPException(404)
    with store.connect() as db:
        store.move_import(db, import_id, target, reviewer(request))
    return go("/" if target == "live" else "/import")


# --- deciding ----------------------------------------------------------------------------------

@app.post("/review/value")
def decide_value(request: Request, key: str = Form(), action: str = Form(), value: str = Form(""),
                 note: str = Form("", max_length=300)):
    with store.connect() as db:
        result = store.load(db)
        issue = result.issue(key)
        if not issue or issue.kind != "value":
            return review_page(request, "", error="Someone already answered that question.", status_code=409)
        pile = "prices" if issue.blocks else "facts"
        house = result.by_id[engine.short_id(issue.house_key)]
        if action == "approve" and issue.suggestion is not None:
            chosen = issue.suggestion
        elif action == "edit":
            chosen, problem = rules.clean_answer(issue.field, value, house.state, store.local_day(datetime.now().astimezone()))
            if chosen is None:
                return review_page(request, pile, error=f"{house.address} was not saved. {problem}", status_code=400)
        elif action == "reject":
            chosen = None
        else:
            raise HTTPException(400, "Unknown action.")
        saved = store.add_decision(
            db, {"kind": "value", "action": action, "house_key": issue.house_key, "field": issue.field,
                 "value": chosen, "note": note.strip(), "import_id": max(r.import_id for r in house.rows),
                 "evidence": sorted({str(r.clean[issue.field]) for r in house.rows
                                     if r.clean.get(issue.field) is not None})},
            reviewer(request),
            f"{house.address}: {LABELS[issue.field].lower()} set to {engine.show(issue.field, chosen)}")
    return go(f"/review?pile={pile}&saved={saved}")


def separate(db, issue, keys, actor) -> int:
    return store.add_decision(db, {"kind": "same_house", "action": "separate", "keys": keys}, actor,
                              f"Kept {len(keys)} addresses separate near {issue.house_key}")


@app.post("/review/same-house")
def decide_same_house(request: Request, key: str = Form(), action: str = Form(), main: str = Form(""),
                      merge: list[str] = Form([]), note: str = Form("", max_length=300)):
    actor = reviewer(request)
    with store.connect() as db:
        issue = store.load(db).issue(key)
        if not issue or issue.kind != "same_house":
            return review_page(request, "same", error="Someone already answered that question.", status_code=409)
        members = [e["key"] for e in issue.evidence]
        if action == "separate":
            return go(f"/review?pile=same&saved={separate(db, issue, members, actor)}")
        chosen = [k for k in merge if k in members and k != main]
        if main not in members or not chosen:
            return review_page(request, "same", error="Pick the address to keep and tick at least one other to merge.",
                               status_code=400)
        rest = [k for k in members if k not in chosen]
        if len(rest) > 1:
            separate(db, issue, rest, actor)
        saved = store.add_decision(
            db, {"kind": "same_house", "action": "merge", "keys": [main, *chosen], "into": main, "note": note.strip()},
            actor, f"Merged {len(chosen)} address{'es' if len(chosen) > 1 else ''} into {main}")
    return go(f"/review?pile=same&saved={saved}")


@app.post("/review/separate-all")
def separate_all(request: Request):
    with store.connect() as db:
        for issue in questions(store.load(db))["same"]:
            separate(db, issue, [e["key"] for e in issue.evidence], reviewer(request))
    return go("/review?pile=same")


@app.post("/decisions/{decision_id}/undo")
def undo(request: Request, decision_id: int):
    with store.connect() as db:
        store.undo_decision(db, decision_id, reviewer(request))
    return go("/review")


@app.post("/start-over")
def start_over(request: Request):
    with store.connect() as db:
        store.start_over(db, reviewer(request))
    return go("/import")


@app.post("/me")
def set_name(request: Request, name: str = Form("", max_length=40)):
    back = urlsplit(request.headers.get("referer", "")).path or "/"
    response = go(back if back.startswith("/") and not back.startswith("//") else "/")
    response.set_cookie("reviewer", quote(name.strip()), max_age=31_536_000, httponly=True, samesite="lax")
    return response


@app.exception_handler(HTTPException)
def plain_error(request: Request, error: HTTPException):
    return page(request, "error.html", error.status_code, message=error.detail)
