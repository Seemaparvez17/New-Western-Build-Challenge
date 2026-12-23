"""Reading uploads and writing the clean file."""

import csv
import io

from .engine.rules import REQUIRED, normalize_header
from .engine.types import ALL_FIELDS, LABELS

STATUS = {"ready": "Ready", "gaps": "Has a question", "held": "Held back", "excluded": "Left out"}
MAX_BYTES = 4_000_000       # Vercel refuses request bodies above 4.5 MB
MAX_ROWS = 5_000


class BadFile(ValueError):
    """The upload cannot be used at all. The message is shown to the person."""


def read_csv(content: bytes) -> tuple[list[tuple[int, dict]], list[str]]:
    """Return numbered rows and the names of columns we do not use."""
    if not content.strip():
        raise BadFile("This file is empty.")
    if len(content) > MAX_BYTES:
        raise BadFile("This file is larger than 4 MB. Split it and import the parts.")
    if b"\x00" in content:
        raise BadFile("This is not a CSV file. In Excel, use Save As and choose CSV.")
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = content.decode("cp1252", errors="replace")

    header_line = text.lstrip().splitlines()[0]
    delimiter = max(",;\t|", key=header_line.count)
    reader = csv.reader(io.StringIO(text.lstrip()), delimiter=delimiter)
    try:
        header = [normalize_header(name) for name in next(reader)]
        missing = [LABELS[name] for name in REQUIRED if name not in header]
        if missing:
            raise BadFile(f"This file has no column for: {', '.join(missing)}. Nothing was imported.")
        repeated = {name for name in header if name and header.count(name) > 1}
        if repeated:
            raise BadFile(f"Two columns mean the same thing: {', '.join(sorted(repeated))}. Remove one and try again.")
        rows = []
        for cells in reader:
            if any(cell.strip() for cell in cells):
                rows.append((reader.line_num, dict(zip(header, (c.strip("\r\n") for c in cells)))))
            if len(rows) > MAX_ROWS:
                raise BadFile(f"This file has more than {MAX_ROWS:,} rows. Split it and import the parts.")
    except csv.Error as error:
        raise BadFile(f"This CSV is damaged near line {reader.line_num}: {error}.") from error
    if not rows:
        raise BadFile("This file has column names but no rows.")
    used = set(ALL_FIELDS) | {"id", "record_id", "source"}
    return rows, [name for name in header if name and name not in used]


def safe_cell(value):
    """Stop a spreadsheet from running text that starts like a formula."""
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t") else text


def write_csv(houses) -> str:
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["house_id", "status", *ALL_FIELDS, "sources", "rows_merged", "possible_duplicate", "open_questions"])
    for house in houses:
        place = [house.address, house.city, house.state]
        doubles = any(i.kind == "same_house" for i in house.issues)
        asked = "; ".join(i.title for i in house.issues if i.kind == "value")
        writer.writerow([safe_cell(v) for v in [
            house.id, STATUS[house.status], *place, *(house.values.get(f) for f in ALL_FIELDS[3:]),
            ", ".join(house.sources), len(house.rows), "yes" if doubles else "no", asked]])
    return out.getvalue()
