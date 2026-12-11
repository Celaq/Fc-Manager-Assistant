"""Optional FC Online Open API client for ranked manager matches."""

from collections import Counter
from datetime import datetime
from http.client import HTTPException, HTTPSConnection
import json
import time
from urllib.parse import urlencode

from .discord_io import atomic_text, protect, unprotect
from .manager_stats import KST

LIMIT = 10
OUTCOMES = {"승": "win", "무": "draw", "패": "loss"}
OPPOSITE = {"승": "패", "무": "무", "패": "승"}


class NexonError(Exception):
    """A message safe to display without exposing the request or API key."""


def load_settings(path):
    if not path.exists():
        return "", ""
    try:
        data = json.loads(path.read_text("utf-8"))
        nickname = data["nickname"]
        if not isinstance(nickname, str) or not nickname.strip():
            raise ValueError
        return nickname, unprotect(data["key"])
    except (KeyError, OSError, TypeError, ValueError):
        raise NexonError("저장한 설정을 열 수 없습니다. 구단주명과 키를 다시 입력하세요.") from None


def save_settings(path, nickname, key):
    data = {"nickname": nickname, "key": protect(key)}
    atomic_text(path, json.dumps(data, ensure_ascii=False))


def _object(value):
    return value if isinstance(value, dict) else {}


def _count(value):
    return value if type(value) is int and 0 <= value <= 1_000_000 else None


def _players(rows):
    if not isinstance(rows, list):
        return []
    players = []
    for row in rows:
        row = _object(row)
        status = _object(row.get("status"))
        spid = row.get("spId")
        if type(spid) is not int or spid <= 0 or not status:
            continue
        rating = status.get("spRating")
        if type(rating) not in (int, float) or not 0 < rating <= 10:
            rating = None
        goals, assists = _count(status.get("goal")), _count(status.get("assist"))
        if row.get("spPosition") == 28 and not (rating or goals or assists):
            continue  # unused substitute
        players.append(dict(spid=spid, rating=rating, goals=goals, assists=assists))
    return sorted(players, key=lambda item: item["rating"] or 0, reverse=True)


def parse_match(payload, match_id, ouid):
    """Accept only a normal finish whose ID, sides, score and outcomes agree."""
    data = _object(payload)
    sides = data.get("matchInfo")
    if (
        not ouid
        or not match_id
        or data.get("matchId") != match_id
        or data.get("matchType") != 52
        or not isinstance(sides, list)
        or len(sides) != 2
    ):
        return None
    own, other = map(_object, sides)
    if own.get("ouid") != ouid:
        own, other = other, own
    if (
        own.get("ouid") != ouid
        or not isinstance(other.get("ouid"), str)
        or not other["ouid"]
        or other["ouid"] == ouid
    ):
        return None
    stamp = data.get("matchDate")
    try:
        if not isinstance(stamp, str) or len(stamp) < 19:
            return None
        when = datetime.fromisoformat(stamp)
        if when.tzinfo is None:
            when = when.replace(tzinfo=KST)
        stamp = when.astimezone(KST).strftime("%Y-%m-%d %H:%M:%S")
    except (ValueError, OverflowError):
        return None
    detail, opponent = (_object(side.get("matchDetail")) for side in (own, other))
    shots, against = (_object(side.get("shoot")) for side in (own, other))
    if any(_count(d.get("matchEndType")) != 0 for d in (detail, opponent)):
        return None
    gf, ga = (_count(s.get("goalTotalDisplay", s.get("goalTotal"))) for s in (shots, against))
    if gf is None or ga is None:
        return None
    result = "승" if gf > ga else "패" if gf < ga else "무"
    if detail.get("matchResult") != result or opponent.get("matchResult") != OPPOSITE[result]:
        return None
    passes = _object(own.get("pass"))
    tries, success = _count(passes.get("passTry")), _count(passes.get("passSuccess"))
    possession = _count(detail.get("possession"))
    return dict(
        match_id=match_id,
        ouid=ouid,
        time=stamp,
        outcome=OUTCOMES[result],
        score=(gf, ga),
        possession=possession if possession is not None and possession <= 100 else None,
        shots=_count(shots.get("shootTotal")),
        against=_count(against.get("shootTotal")),
        pass_rate=100 * success / tries if tries and success is not None and success <= tries else None,
        players=_players(own.get("player")),
    )


def summary(rows):
    """Compute per-match averages over observed values only."""
    outcomes = Counter(row["outcome"] for row in rows)
    result = {key: outcomes[key] for key in OUTCOMES.values()}
    for field in ("possession", "shots", "against", "pass_rate"):
        values = [row[field] for row in rows if row[field] is not None]
        result[field] = sum(values) / len(values) if values else None
    return result


def advice(rows):
    if not rows:
        return ""
    tips = []
    stats = summary(rows)
    if stats["pass_rate"] is not None and stats["pass_rate"] < 80:
        tips.append("패스 성공률 80% 미만 · 중원 간격을 좁히고 짧은 패스를 시험하세요.")
    paired = [r["against"] - r["shots"] for r in rows if None not in (r["shots"], r["against"])]
    if sum(paired) > 0:
        tips.append("상대보다 슛이 적습니다. 공격수의 침투와 중원 지원을 확인하세요.")
    if stats["possession"] is not None and stats["possession"] < 45:
        tips.append("점유율 45% 미만 · 빌드업 속도를 낮춰 보세요.")
    if sum(r["score"][1] for r in rows) >= 2 * len(rows):
        tips.append("평균 2실점 이상 · 수비 라인과 풀백의 공격 가담을 점검하세요.")
    return "\n".join(tips[:2]) or "현재 기록에서 뚜렷한 약점이 보이지 않습니다."


def _get(path, key=None, limit=1024 * 1024):
    # A fixed host and no redirect handling keep the key on the API origin.
    connection = HTTPSConnection("open.api.nexon.com", timeout=8)
    try:
        connection.request("GET", path, headers={"x-nxopen-api-key": key} if key else {})
        response = connection.getresponse()
        if response.status in (401, 403):
            raise NexonError("API 키와 FC 온라인 이용 권한을 확인하세요.")
        if response.status == 429:
            raise NexonError("넥슨 요청 한도에 도달했습니다. 잠시 후 다시 조회하세요.")
        if response.status in (400, 404):
            raise NexonError("구단주명 또는 공개된 경기 기록을 확인하세요.")
        if response.status != 200:
            raise NexonError("넥슨 API 응답 오류입니다. 잠시 후 다시 조회하세요.")
        raw = response.read(limit + 1)
        if len(raw) > limit:
            raise NexonError("넥슨 응답 크기가 제한을 초과했습니다.")
        return json.loads(raw)
    except (OSError, ValueError, HTTPException, RecursionError):
        raise NexonError("넥슨 API에 연결할 수 없습니다. 네트워크와 키를 확인하세요.") from None
    finally:
        connection.close()


def recent_matches(nickname, key):
    # Pace serial detail requests so a fast connection doesn't burst through a quota.
    next_request = 0.0

    def api(route, **params):
        nonlocal next_request
        delay = next_request - time.monotonic()
        if delay > 0:
            time.sleep(delay)
        next_request = time.monotonic() + 0.25
        return _get("/fconline/v1/" + route + "?" + urlencode(params), key)

    ouid = _object(api("id", nickname=nickname)).get("ouid")
    if not isinstance(ouid, str) or not ouid.strip():
        raise NexonError("구단주명을 확인하세요.")
    ids = api("user/match", ouid=ouid, matchtype=52, offset=0, limit=LIMIT)
    if not isinstance(ids, list):
        raise NexonError("경기 목록을 읽을 수 없습니다.")
    rows = []
    for match_id in dict.fromkeys(i for i in ids[:LIMIT] if isinstance(i, str) and i):
        match = parse_match(api("match-detail", matchid=match_id), match_id, ouid)
        if match:
            rows.append(match)
    return sorted(rows, key=lambda r: r["time"], reverse=True), min(LIMIT, len(ids)) - len(rows)


def player_names():
    data = _get("/static/fconline/meta/spid.json", limit=16 * 1024 * 1024)
    if not isinstance(data, list):
        return {}
    return {
        item["id"]: item["name"]
        for item in data
        if isinstance(item, dict) and type(item.get("id")) is int and isinstance(item.get("name"), str)
    }
