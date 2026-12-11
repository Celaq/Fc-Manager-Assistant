"""Find unique local/API pairs for user review. Timestamps alone do not identify accounts."""

from collections import Counter
from datetime import datetime
import hashlib

from .analysis import recent


def proposals(stats, matches):
    if not matches or len({m["ouid"] for m in matches}) != 1:
        return {}
    local = recent(stats.root, limit=100)
    seen = {fix.get("api_id") for fix in stats.corrections.values()}
    ids = Counter(m["match_id"] for m in matches)
    candidates = {}
    for match in matches:
        stamp = datetime.fromisoformat(match["time"])
        # Include classified rows when checking ambiguity, including across midnight.
        near = [
            row for row in local if abs((datetime.fromisoformat(row["time"]) - stamp).total_seconds()) <= 90
        ]
        if len(near) != 1:
            continue
        row = near[0]
        if row["outcome"] != "unclassified" or not row["path"]:
            continue
        name = row["path"].name
        if (
            name in candidates
            or ids[match["match_id"]] != 1
            or match["match_id"] in seen
            or name in stats.corrections
        ):
            candidates[name] = None
            continue
        candidates[name] = dict(
            match, local_time=row["time"], digest=hashlib.sha256(row["path"].read_bytes()).hexdigest()
        )
    return {name: item for name, item in candidates.items() if item}
