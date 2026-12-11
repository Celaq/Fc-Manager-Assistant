"""Read-only analysis of locally recorded matches. All timestamps are KST."""

import csv
from datetime import datetime
from itertools import takewhile
import json
from pathlib import Path
import re

from .manager_stats import OUTCOMES, UNKNOWN_SAMPLE, redirected


def _rows(folder, filename):
    path = folder / filename
    try:
        if redirected(folder) or redirected(path) or not path.is_file():
            return
        with path.open(encoding="utf-8-sig", newline="") as file:
            for row in csv.DictReader(file):
                if None not in row and None not in row.values():
                    yield row
    except (OSError, UnicodeError, csv.Error):
        return


def _corrections(root):
    # A repair commits counters and receipts before rewriting samples.csv.
    for filename in ("stats.json", "stats.json.bak"):
        path = root / filename
        try:
            if redirected(path) or not path.is_file():
                continue
            data = json.loads(path.read_text("utf-8-sig"))
            if isinstance(data, dict):
                fixes = data.get("ResultCorrections")
                return fixes if isinstance(fixes, dict) else {}
        except (OSError, ValueError, RecursionError):
            continue
    return {}


def _image(folder, name, stamp, total, outcome):
    # A repaired row still points at its original unclassified PNG.
    prefix = stamp.replace("-", "").replace(" ", "_").replace(":", "")
    if not total or name not in (
        f"Result_{prefix}_match{total:04d}_{suffix}.png" for suffix in (outcome, "unclassified")
    ):
        return None
    path = folder / name
    try:
        if not redirected(path) and path.is_file() and path.stat().st_size <= 8 * 1024 * 1024:
            with path.open("rb") as file:
                if file.read(8) == b"\x89PNG\r\n\x1a\n":
                    return path
    except OSError:
        pass
    return None


def _key(row):
    stamp = row.get("time", "")
    if len(stamp) == 16:  # Older imported lists omit seconds and counters.
        stamp += ":00"
    total = row.get("total", "")
    return stamp, int(total) if re.fullmatch(r"[0-9]{1,12}", total) else 0


def _validated_score(values, outcome):
    if (
        not isinstance(values, list)
        or len(values) != 2
        or any(type(value) is not int or not 0 <= value <= 99 for value in values)
    ):
        return None
    gf, ga = values
    result = "win" if gf > ga else "draw" if gf == ga else "loss"
    return (gf, ga) if result == outcome else None


def recent(data_root, limit=50):
    """Return newest results first, preserving W/D/L even without scores or PNGs."""
    root = Path(data_root)
    diagnostics = root / "오류확인용_보내기"
    folder = diagnostics / "result_samples"
    try:
        if limit <= 0 or redirected(root) or redirected(diagnostics):
            return []
    except OSError:
        return []

    matches = {}
    seen = set()
    for row in _rows(folder, "samples.csv"):
        name, outcome = row.get("file"), row.get("result")
        if not name or name in seen or outcome not in OUTCOMES:
            continue
        stamp, total = _key(row)
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}", stamp):
            continue
        try:
            datetime.fromisoformat(stamp)
        except ValueError:
            continue
        seen.add(name)
        matches[stamp, total] = (name, outcome)
    if not matches:
        return []

    fixes = _corrections(root)
    selected = {}
    for stamp, total in sorted(matches, reverse=True)[:limit]:
        name, outcome = matches[stamp, total]
        fix = fixes.get(name)
        score = None
        if (
            UNKNOWN_SAMPLE.fullmatch(name)
            and isinstance(fix, dict)
            and fix.get("day") == stamp[:10]
            and fix.get("outcome") in ("win", "draw", "loss")
            and outcome in ("unclassified", fix["outcome"])
            and isinstance(fix.get("sha256"), str)
            and re.fullmatch(r"[0-9a-f]{64}", fix["sha256"])
        ):
            outcome = fix["outcome"]
            score = _validated_score(fix.get("score"), outcome)
        selected[stamp, total] = dict(
            time=stamp, outcome=outcome, score=score, path=_image(folder, name, stamp, total, outcome)
        )

    for row in _rows(diagnostics / "point_samples", "point_samples.csv"):
        key = _key(row)
        if not key[1] or key not in selected:
            continue
        score = re.fullmatch(r"([0-9]{1,2}):([0-9]{1,2})", row.get("match_score", "").strip())
        match = selected[key]
        if score and match["score"] is None and match["outcome"] == row.get("result"):
            match["score"] = _validated_score(list(map(int, score.groups())), match["outcome"])
    return list(selected.values())


def summary(rows):
    outcomes = [row["outcome"] for row in rows]
    wins, draws, losses = (outcomes.count(key) for key in ("win", "draw", "loss"))
    known = wins + draws + losses
    scores = [row["score"] for row in rows if row["score"] is not None]
    streak = sum(1 for _ in takewhile(lambda outcome: outcome == outcomes[0], outcomes))
    return dict(
        count=len(rows),
        wins=wins,
        draws=draws,
        losses=losses,
        known=known,
        rate=wins / known if known else None,
        scored=len(scores),
        gf=sum(s[0] for s in scores) / len(scores) if scores else None,
        ga=sum(s[1] for s in scores) / len(scores) if scores else None,
        streak=streak if outcomes and outcomes[0] != "unclassified" else 0,
    )


def time_bands(rows):
    return [summary([row for row in rows if int(row["time"][11:13]) // 6 == i]) for i in range(4)]


def insights(rows):
    """Compare non-overlapping windows and quantify the observations behind each tip."""
    current = summary(rows[:10])
    previous = summary(rows[10:20])
    if len(rows) >= 20 and min(current["known"], previous["known"]) >= 5:
        diff = (current["rate"] - previous["rate"]) * 100
        trend = f"최근 10경기 승률은 직전 10경기 대비 {diff:+.1f}%p입니다."
    else:
        trend = "최근 10경기와 직전 10경기에 각각 승무패가 5건 이상 필요합니다."
    scores = [row["score"] for row in rows[:10] if row["score"] is not None]
    blanks = sum(gf == 0 for gf, ga in scores)
    conceded = sum(ga >= 2 for gf, ga in scores)
    if len(scores) < 5:
        tip = "최근 10경기 중 스코어 5건이 쌓이면 공격과 수비를 분석합니다."
    elif blanks >= max(3, conceded):
        tip = f"스코어 확인 {len(scores)}경기 중 {blanks}경기 무득점입니다. 공격수 침투 설정을 확인하세요."
    elif conceded >= 3:
        tip = f"스코어 확인 {len(scores)}경기 중 {conceded}경기에서 2골 이상 허용했습니다. 수비 라인을 점검하세요."
    else:
        tip = f"스코어 확인 {len(scores)}경기 중 무득점 {blanks}회, 2실점 이상 {conceded}회입니다."
    return trend, tip
