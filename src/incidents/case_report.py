"""
The case report as one HTML file: no scripts, no external assets, prints cleanly.

Everything in it is escaped. SKUs, notes and store ids are free text, and the
file is opened by people outside the company.
"""

from __future__ import annotations

from datetime import datetime
from html import escape

REVIEW_LABEL = {
    "approved": "Theft confirmed",
    "escalated_security": "Confirmed and passed to security",
}

CSS = """
:root{color-scheme:light}
*{box-sizing:border-box}
body{margin:0 auto;max-width:860px;padding:40px 32px;color:#14171c;font:14px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif}
h1{font-size:24px;margin:0 0 2px}
h2{font-size:16px;margin:32px 0 8px}
h3{font-size:15px;margin:0}
.meta{color:#565c66;margin:0}
dl{display:grid;grid-template-columns:170px 1fr;gap:4px 16px;margin:12px 0}
dt{color:#565c66}
dd{margin:0;overflow-wrap:anywhere;white-space:pre-line}
table{width:100%;border-collapse:collapse;font-size:13px}
th{text-align:left;color:#565c66;font-weight:600}
th,td{padding:6px 10px 6px 0;border-bottom:1px solid #d4d7dd;vertical-align:top}
.r{text-align:right;padding-right:0}
.hash{font:11px/1.5 ui-monospace,Menlo,Consolas,monospace;overflow-wrap:anywhere}
section.incident{border-top:2px solid #14171c;margin-top:24px;padding-top:12px;break-inside:avoid}
ol{margin:0;padding-left:18px}
.foot{margin-top:32px;border-top:1px solid #d4d7dd;padding-top:12px;color:#565c66;font-size:12px}
@media print{body{padding:0;max-width:none}thead{display:table-header-group}}
"""


def _t(value: object, empty: str = "Not recorded") -> str:
    return escape(str(value)) if value not in (None, "") else empty


def _when(iso: object) -> str:
    if not iso:
        return "Not recorded"
    try:
        dt = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except ValueError:
        return escape(str(iso))
    return dt.strftime("%d %b %Y, %H:%M:%S ") + escape(dt.tzname() or "(no time zone)")


def _money(value: object) -> str:
    return "Not recorded" if value is None else f"{float(str(value)):,.2f}"


def _facts(rows: list[tuple[str, str]]) -> str:
    return "<dl>" + "".join(f"<dt>{k}</dt><dd>{v}</dd>" for k, v in rows) + "</dl>"


def _pos(incident: dict) -> str:
    if not incident["pos_available"]:
        return "The till system could not be reached, so whether the item was paid for was not checked."
    if incident["pos_match"]:
        return f"A matching sale was found: {_t(incident['transaction_id'])}."
    return "Checked. No sale of this item was found around the time of the incident."


def _incident(n: int, incident: dict, entry: dict) -> str:
    clip = entry["clip"]
    reviewer = next((a["actor"] for a in reversed(incident["audit_timeline"])
                     if a["event_type"] == "review_updated"), None)
    links = (incident.get("reasoning_chain") or {}).get("links") or []
    steps = "".join(f"<li>{_t(link.get('description'), '')}</li>" for link in links)
    why = f"<ol>{steps}</ol>" if steps else _t(incident["decision_reason"])
    clip_text = _t(clip["file"], "") + (" " if clip["file"] and clip["note"] else "") + _t(clip["note"], "")
    rows = [
        ("Time", _when(incident["observed_at_utc"])),
        ("Place", f"{_t(incident['store_id'])}, {_t(incident['camera_id'])}"),
        ("Item", f"{_t(incident['observed_sku'])}, value {_money(incident['item_value'])}"),
        ("Till check", _pos(incident)),
        ("System reasoning", why),
        ("System confidence", f"{float(incident['confidence']):.2f} of 1"),
        ("Decision", f"{REVIEW_LABEL.get(incident['review_status'], _t(incident['review_status']))} "
                     f"by {_t(reviewer, 'a reviewer')}, {_when(incident['reviewed_at_utc'])}"),
        ("Reviewer notes", _t(incident["review_notes"], "None")),
        ("Clip", clip_text),
    ]
    if clip["sha256"]:
        rows.append(("Clip SHA-256", f'<span class="hash">{clip["sha256"]}</span>'))
    rows.append(("Record SHA-256", f'<span class="hash">{entry["record_sha256"]}</span>'))
    return (f'<section class="incident"><h3>{n}. {_t(incident["incident_id"])}</h3>'
            f"{_facts(rows)}</section>")


def render(report: dict) -> str:
    case = report["case"]
    incidents = report["incidents"]
    rows = "".join(
        f"<tr><td>{n}</td><td>{_when(i['observed_at_utc'])}</td><td>{_t(i['store_id'])}</td>"
        f"<td>{_t(i['observed_sku'])}</td><td class=\"r\">{_money(i['item_value'])}</td></tr>"
        for n, i in enumerate(incidents, 1)
    )
    details = "".join(_incident(n, i, e) for n, (i, e) in
                      enumerate(zip(incidents, report["manifest"], strict=True), 1))
    summary = _facts([
        ("Case", _t(case["case_id"])),
        ("External reference", _t(case["reference"], "None")),
        ("Status", _t(case["status"])),
        ("Incidents", str(case["incident_count"])),
        ("Total value", _money(case["total_value"])),
        ("Stores", _t(", ".join(case["stores"]))),
        ("First incident", _when(case["first_incident_utc"])),
        ("Last incident", _when(case["last_incident_utc"])),
        ("Notes", _t(case["notes"], "None")),
    ])
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Case report: {_t(case["title"])}</title><style>{CSS}</style></head><body>
<h1>{_t(case["title"])}</h1>
<p class="meta">Case report, {_when(report["generated_at_utc"])}, by {_t(report["generated_by"])}</p>
{summary}
<h2>Timeline</h2>
<table><thead><tr><th>#</th><th>Time</th><th>Store</th><th>Item</th><th class="r">Value</th></tr></thead>
<tbody>{rows}</tbody></table>
<h2>Incidents</h2>
{details}
<div class="foot">
<p>Every incident here was confirmed by a reviewer. Staff grouped them; the system does not match or identify people.
Values are item prices, not the outcome of an investigation.</p>
<p>Report SHA-256 over the case details and all record and clip hashes above:<br>
<span class="hash">{report["manifest_sha256"]}</span></p>
</div>
</body></html>"""
