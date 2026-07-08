"""UAT pytest config: register the `uat` marker + emit a pass/fail + coverage report.

The report (per-role, per-capability coverage + the full pass/fail table) is printed at the end of
the session and written to uat/last_run.json, so a reviewer gets the acceptance summary the brief
asks for without scraping the pytest log.
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from pathlib import Path

_RESULTS: dict[str, str] = {}


def pytest_configure(config):
    config.addinivalue_line("markers", "uat: end-to-end user-acceptance scenario (live stack)")


def pytest_runtest_logreport(report):
    # Record the outcome of the `call` phase (or a setup failure/skip) per scenario id.
    if report.when == "call" or (report.when == "setup" and report.outcome != "passed"):
        scenario_id = (
            report.nodeid.split("[")[-1].rstrip("]") if "[" in report.nodeid else report.nodeid
        )
        if report.when == "call" or scenario_id not in _RESULTS:
            _RESULTS[scenario_id] = report.outcome


def pytest_sessionfinish(session, exitstatus):
    from uat.test_uat import SCENARIOS

    by_id = {s.id: s for s in SCENARIOS}
    tr = session.config.pluginmanager.get_plugin("terminalreporter")

    def line(msg=""):
        if tr:
            tr.write_line(msg)

    total = len(_RESULTS)
    if not total:
        return
    passed = [i for i, o in _RESULTS.items() if o == "passed"]
    failed = [i for i, o in _RESULTS.items() if o == "failed"]

    line("")
    line("=" * 78)
    line("UAT ACCEPTANCE REPORT")
    line("=" * 78)
    line(f"scenarios run: {total}   passed: {len(passed)}   failed: {len(failed)}")

    # coverage per role and per category (over the scenarios that actually ran)
    per_role = Counter()
    per_cat = Counter()
    cat_fail = defaultdict(list)
    for sid, outcome in _RESULTS.items():
        sc = by_id.get(sid)
        if not sc:
            continue
        per_role[sc.role or "unauth"] += 1
        per_cat[sc.category] += 1
        if outcome != "passed":
            cat_fail[sc.category].append(sid)

    line("")
    line("coverage per role:      " + "  ".join(f"{r}={n}" for r, n in sorted(per_role.items())))
    line("coverage per capability:")
    for cat in sorted(per_cat):
        fails = cat_fail.get(cat, [])
        flag = "  FAILED: " + ",".join(fails) if fails else ""
        line(f"    {cat:22s} {per_cat[cat]:3d}{flag}")

    if failed:
        line("")
        line(
            "FAILED scenarios (candidate findings — inspect each to classify test-bug vs product defect):"
        )
        for sid in sorted(failed):
            sc = by_id.get(sid)
            cap = f"{sc.category}/{sc.capability} [{sc.role}]" if sc else "?"
            line(f"    {sid:8s} {cap}")

    out = {
        "total": total,
        "passed": len(passed),
        "failed": sorted(failed),
        "per_role": dict(per_role),
        "per_category": dict(per_cat),
        "results": _RESULTS,
    }
    Path(__file__).parent.joinpath("last_run.json").write_text(json.dumps(out, indent=2))
    line("")
    line(f"wrote {Path(__file__).parent / 'last_run.json'}")
    line("=" * 78)
