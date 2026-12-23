"""The whole flow through the real pages and a real Postgres database."""

import csv
import io

from app import store

from .conftest import DATA


def import_sample(site, name="messy"):
    page = site.post("/import", data={"sample": name})
    assert page.status_code == 200 and "Preview" in page.text
    number = page.url.path.split("/")[-1]
    return number, page


def exported(site, everything=False):
    text = site.get("/export.csv", params={"everything": everything}).text
    return list(csv.DictReader(io.StringIO(text)))


def first_issue(kind, field=None):
    with store.connect() as db:
        return next(i for i in store.load(db).issues if i.kind == kind and field in (None, i.field))


def test_preview_changes_nothing_until_added(site):
    number, _ = import_sample(site)
    assert exported(site) == []
    site.post(f"/imports/{number}/add")
    assert len(exported(site)) == 112 and len(exported(site, True)) == 120


def test_every_page_opens(site):
    number, _ = import_sample(site)
    site.post(f"/imports/{number}/add")
    house = exported(site)[0]["house_id"]
    for path in ["/", "/import", f"/imports/{number}", "/review", "/review?pile=facts", "/review?pile=same",
                 "/houses", "/houses?q=memphis", f"/houses/{house}", "/rules", "/health"]:
        assert site.get(path).status_code == 200, path
    assert site.get("/houses/nothing").status_code == 404


def test_same_file_is_not_imported_twice(site):
    number, _ = import_sample(site)
    again, page = import_sample(site)
    assert again == number and "already uploaded" in page.text


def test_answer_persists_shows_in_history_and_can_be_undone(site):
    number, _ = import_sample(site)
    site.post(f"/imports/{number}/add")
    site.post("/me", data={"name": "Priya"})
    issue = first_issue("value", "list_price")
    page = site.post("/review/value", data={"key": issue.key, "action": "edit", "value": "$250,000", "note": "Called agent"})
    assert "Saved." in page.text
    store._cache.clear()                                    # as after a redeploy
    house = site.get(f"/houses/{issue.key.split(':')[1]}").text
    assert "$250,000" in house and "Priya" in house and "Called agent" in house
    assert len(exported(site)) == 113
    site.post("/decisions/1/undo")
    assert len(exported(site)) == 112


def test_a_typed_value_must_pass_the_same_rules(site):
    number, _ = import_sample(site)
    site.post(f"/imports/{number}/add")
    issue = first_issue("value", "list_price")
    page = site.post("/review/value", data={"key": issue.key, "action": "edit", "value": "12"})
    assert page.status_code == 400 and "believable range" in page.text


def test_answering_twice_is_refused(site):
    number, _ = import_sample(site)
    site.post(f"/imports/{number}/add")
    answer = {"key": first_issue("same_house").key, "action": "separate"}
    assert site.post("/review/same-house", data=answer).status_code == 200
    assert site.post("/review/same-house", data=answer).status_code == 409


def test_undoing_an_import_restores_the_earlier_data(site):
    first, _ = import_sample(site)
    site.post(f"/imports/{first}/add")
    before = exported(site, True)
    second, page = import_sample(site, "followup")
    assert "Prices this file would change" in page.text
    site.post(f"/imports/{second}/add")
    assert exported(site, True) != before
    site.post(f"/imports/{second}/undo")
    assert exported(site, True) == before


def test_bad_files_are_refused_with_a_reason(site):
    for content, reason in [(b"", "empty"), (b"PK\x03\x04\x00", "not a CSV"), (b"name,color\na,b\n", "no column for"),
                            (b"address,city,state,price\n", "no rows")]:
        page = site.post("/import", files={"file": ("x.csv", content)})
        assert page.status_code == 400 and reason in page.text


def test_uploaded_text_cannot_run_as_html_or_a_formula(site):
    content = (DATA / "properties.csv").read_text().splitlines()[0] + "\n" + \
        'X1,1 <script>alert(1)</script> St,Dallas,TX,75201,Duplex,3,2,1500,1990,6000,200000,300000,20000,1900,5,New,=cmd\n'
    number = site.post("/import", files={"file": ("x.csv", content.encode())}).url.path.split("/")[-1]
    site.post(f"/imports/{number}/add")
    assert "<script>alert" not in site.get("/houses").text.lower()
    assert len(exported(site, True)) == 1
    assert not any(cell.startswith("=") for row in exported(site, True) for cell in row.values())


def test_posts_from_other_sites_are_refused(site):
    assert site.post("/start-over", headers={"origin": "https://evil.example"}).status_code == 403


def test_start_over_keeps_the_record(site):
    number, _ = import_sample(site)
    site.post(f"/imports/{number}/add")
    site.post("/start-over")
    assert exported(site, True) == []
    with store.connect() as db:
        assert store.get_import(db, int(number))["status"] == "undone"
