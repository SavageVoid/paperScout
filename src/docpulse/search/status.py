"""The health page: one verdict over the search API, the pipeline and the backups.

Pure functions, so the rules can be tested without a database:

- `verdict(health, pipeline, now)` turns the /health report and the
  pipeline_runs summary into ok / problems, using the watchdog's thresholds;
- `render(report)` turns that into one HTML page.

The page is only ever green when every check passed. A database that cannot be
reached produces a red page and a 503, never a stale green one.
"""

from __future__ import annotations

import datetime as dt
import html
import os
from typing import Any

#: same defaults as scripts/watchdog.sh, overridable the same way
DAG_HOURS = float(os.environ.get("DOCPULSE_DAG_HOURS", "50"))
BACKUP_HOURS = float(os.environ.get("DOCPULSE_BACKUP_HOURS", "26"))
DRILL_HOURS = float(os.environ.get("DOCPULSE_DRILL_HOURS", "192"))

#: job -> (label, how old its last success may be)
JOBS = {
    "ingest_dag": ("daily ingest (Airflow)", DAG_HOURS),
    "backup": ("nightly backup", BACKUP_HOURS),
    "restore_drill": ("weekly restore drill", DRILL_HOURS),
}


def _hours_since(value: Any, now: dt.datetime) -> float | None:
    if not isinstance(value, dt.datetime):
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=dt.timezone.utc)
    return (now - value).total_seconds() / 3600.0


def verdict(health: dict[str, Any], pipeline: dict[str, Any], now: dt.datetime) -> dict[str, Any]:
    """ok plus a list of problems, each a short sentence a person can act on."""
    problems: list[str] = []
    if health.get("db") != "up":
        problems.append("database unreachable: nothing below can be trusted")
        return {"ok": False, "problems": problems}
    if not health.get("model_matches"):
        problems.append("stored vectors are from a different model than the encoder")
    n_meta, n_vec = int(health.get("n_meta") or 0), int(health.get("n_vectors") or 0)
    if n_meta > n_vec:
        problems.append(f"{n_meta - n_vec} papers have no vector yet")

    if pipeline.get("ledger") != "ok":
        problems.append("pipeline_runs ledger unavailable: run scripts/runs_sync.sh")
    else:
        jobs = pipeline.get("jobs") or {}
        for job, (label, limit_h) in JOBS.items():
            info = jobs.get(job) or {}
            age = _hours_since(info.get("last_success"), now)
            if age is None:
                problems.append(f"{label}: no successful run recorded")
            elif age >= limit_h:
                problems.append(f"{label}: last success {age:.0f} h ago (limit {limit_h:.0f} h)")
            if info.get("last_status") == "failed":
                problems.append(
                    f"{label}: last run failed ({info.get('failed_since_success', 0)} failed since the last success)"
                )
    return {"ok": not problems, "problems": problems}


def _fmt_time(value: Any) -> str:
    if isinstance(value, dt.datetime):
        return value.astimezone(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    return "—" if value in (None, "") else str(value)


def _cell(value: Any) -> str:
    return html.escape(_fmt_time(value))


def render(report: dict[str, Any]) -> str:
    """The whole page. Every value is escaped; nothing from the database is trusted as markup."""
    v = report["verdict"]
    health = report.get("health") or {}
    pipeline = report.get("pipeline") or {}
    colour, word = ("#1a7f37", "ALL CHECKS PASS") if v["ok"] else ("#cf222e", "NEEDS ATTENTION")
    problems = "".join(f"<li>{html.escape(p)}</li>" for p in v["problems"]) or "<li>none</li>"

    model = (health.get("model") or {})
    facts = [
        ("database", health.get("db")),
        ("papers / vectors", f"{health.get('n_meta', '—')} / {health.get('n_vectors', '—')}"),
        ("model", f"{model.get('model_id', '—')} ({model.get('fingerprint', '—')})"),
        ("model matches stored vectors", health.get("model_matches")),
    ]
    fact_rows = "".join(f"<tr><th>{html.escape(k)}</th><td>{_cell(x)}</td></tr>" for k, x in facts)

    job_rows = ""
    for job, info in sorted((pipeline.get("jobs") or {}).items()):
        rate = info.get("rate_30d")
        job_rows += (
            f"<tr><td>{html.escape(job)}</td><td>{_cell(info.get('last_status'))}</td>"
            f"<td>{_cell(info.get('last_finished'))}</td><td>{_cell(info.get('last_success'))}</td>"
            f"<td>{html.escape(rate) if rate else '—'}</td></tr>"
        )
    run_rows = "".join(
        f"<tr><td>{_cell(r.get('job'))}</td><td>{_cell(r.get('run_key'))}</td>"
        f"<td>{_cell(r.get('status'))}</td><td>{_cell(r.get('finished_at'))}</td>"
        f"<td>{_cell(r.get('papers_added'))}</td><td>{_cell(r.get('rows_embedded'))}</td></tr>"
        for r in pipeline.get("recent") or []
    )
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>DocPulse status</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
body{{font:15px/1.5 system-ui,sans-serif;margin:2rem auto;max-width:60rem;padding:0 1rem;color:#1f2328}}
.banner{{background:{colour};color:#fff;padding:.8rem 1rem;border-radius:6px;font-weight:600}}
table{{border-collapse:collapse;width:100%;margin:.5rem 0 1.5rem}}
th,td{{text-align:left;padding:.3rem .6rem;border-bottom:1px solid #d0d7de}}
th{{font-weight:600}} h2{{font-size:1.05rem;margin-top:1.5rem}} small{{color:#59636e}}
</style></head><body>
<div class="banner">DocPulse: {word}</div>
<h2>Problems</h2><ul>{problems}</ul>
<h2>Search service</h2><table>{fact_rows}</table>
<h2>Jobs</h2>
<table><tr><th>job</th><th>last status</th><th>last finished</th><th>last success</th><th>success, last 30 days</th></tr>{job_rows}</table>
<h2>Recent runs</h2>
<table><tr><th>job</th><th>run</th><th>status</th><th>finished</th><th>papers added</th><th>rows embedded</th></tr>{run_rows}</table>
<small>Generated {html.escape(_fmt_time(report.get("generated_at")))} from /health and pipeline_runs.
JSON: <a href="/status.json">/status.json</a>. Thresholds: ingest {DAG_HOURS:.0f} h, backup {BACKUP_HOURS:.0f} h, drill {DRILL_HOURS:.0f} h.</small>
</body></html>
"""
