"""Match totals, Korean-calendar daily history and local result samples."""

import csv
from collections import Counter
import hashlib
import io
import json
import os
import re
import shutil
import stat
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from PIL import Image
from PIL.PngImagePlugin import PngInfo

from .discord_io import atomic_text

KST = timezone(timedelta(hours=9))
FIELDS = ("Count", "Win", "Draw", "Loss", "Unclassified")
OUTCOMES = {"win": "Win", "loss": "Loss", "draw": "Draw", "unclassified": "Unclassified"}
RESULT_NAMES = {"win": "승", "draw": "무", "loss": "패", "unclassified": "미분류"}
SAMPLE_FIELDS = ("time", "session", "today", "total", "result", "file")
UNKNOWN_SAMPLE = re.compile(r"Result_([0-9]{8})_[0-9]{6}_match([0-9]+)_unclassified\.png", re.ASCII)


def redirected(path):
    if path.is_symlink() or getattr(path, "is_junction", lambda: False)():
        return True
    try:
        return bool(getattr(path.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)
    except FileNotFoundError:
        return False


def _atomic_bytes(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as file:
        staged = Path(file.name)
        try:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        except BaseException:
            file.close()
            staged.unlink(missing_ok=True)
            raise
    try:
        os.replace(staged, path)
    finally:
        staged.unlink(missing_ok=True)


def day_key():
    return datetime.now(KST).date().isoformat()


def valid_day(day):
    try:
        return datetime.strptime(day, "%Y-%m-%d").strftime("%Y-%m-%d") == day
    except (ValueError, TypeError):
        return False


def record(source=None, prefix=""):
    source = source or {}
    row = {k: max(0, int(source.get(prefix + k, 0) or 0)) for k in FIELDS}
    row["Count"] = max(row["Count"], sum(row[k] for k in FIELDS[1:]))
    row["Unclassified"] = row["Count"] - sum(row[k] for k in ("Win", "Draw", "Loss"))
    return row


def add_result(row, outcome):
    return dict(row, Count=row["Count"] + 1, **{OUTCOMES[outcome]: row[OUTCOMES[outcome]] + 1})


def append_csv(path, header, row):
    path.parent.mkdir(parents=True, exist_ok=True)
    new = not path.exists() or not path.stat().st_size
    with path.open("a", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        if new and header:
            writer.writerow(header)
        writer.writerow(row)


class MatchStats:
    def __init__(self, root, log):
        self.root = Path(root)
        self.log = log
        self.path = self.root / "stats.json"
        self.diagnostics = self.root / "오류확인용_보내기"
        self.session = record()
        data = {}
        self._primary_valid = False
        for candidate in (self.path, self.path.with_suffix(".json.bak")):
            if candidate.is_file():
                try:
                    loaded = json.loads(candidate.read_text("utf-8-sig"))
                    if not isinstance(loaded, dict) or not isinstance(loaded.get("DailyHistory", {}), dict):
                        raise TypeError("지원하지 않는 통계 형식")
                    record(loaded, "Total")
                    record(loaded, "Today")
                    self._primary_valid = candidate == self.path
                    data = loaded
                    break
                except (ValueError, TypeError, OSError) as exc:
                    log(f"기존 판수 기록 읽기 실패 ({candidate.name}): {exc}")
        self.total = record(data, "Total")
        self.corrections = {}
        if isinstance(data.get("ResultCorrections"), dict):
            for name, correction in data["ResultCorrections"].items():
                if (UNKNOWN_SAMPLE.fullmatch(name) and isinstance(correction, dict)
                        and correction.get("outcome") in ("win", "draw", "loss")
                        and valid_day(correction.get("day"))
                        and isinstance(correction.get("sha256"), str)
                        and re.fullmatch(r"[0-9a-f]{64}", correction["sha256"])):
                    self.corrections[name] = correction
        self.daily = {}
        for day, values in (data.get("DailyHistory") or {}).items():
            if valid_day(day):
                try:
                    self.daily[day] = record(values)
                except (ValueError, TypeError, AttributeError):
                    continue
        if valid_day(data.get("Date")) and data["Date"] not in self.daily:
            self.daily[data["Date"]] = record(data, "Today")
        self._import_samples()
        self.point_count = sum(1 for _ in (self.diagnostics / "point_samples" / "full").glob("*.png"))
        try:
            self._ensure_corrected_backup()
            self._repair_unclassified()
        except (OSError, ValueError, UnicodeError, csv.Error) as exc:
            self.log(f"기존 미분류 재판독 보류 · {exc}")

    @property
    def today(self):
        return self.daily.get(day_key(), record())

    def _import_samples(self):
        path = self.diagnostics / "result_samples" / "samples.csv"
        if not path.is_file():
            return
        imported, seen = {}, set()
        try:
            with path.open(encoding="utf-8-sig", newline="") as f:
                for row in csv.DictReader(f):
                    day = (row.get("time") or "")[:10]
                    name, result = row.get("file"), row.get("result")
                    correction = self.corrections.get(name, {})
                    if correction.get("day") == day:
                        result = correction["outcome"]
                    if (
                        not valid_day(day)
                        or day in self.daily
                        or not name
                        or name in seen
                        or result not in OUTCOMES
                    ):
                        continue
                    seen.add(name)
                    imported[day] = add_result(imported.get(day, record()), result)
        except (OSError, UnicodeError, csv.Error) as exc:
            self.log(f"경기 샘플 목록 읽기 실패: {exc}")
        self.daily.update(imported)

    def register(self, score, frame, *, outcome=None, conflict=""):
        if conflict and (score is not None or outcome is not None):
            raise ValueError("결과 근거가 다른 경기는 미분류로만 저장할 수 있습니다.")
        result = (
            "unclassified"
            if score is None
            else "win"
            if score[0] > score[1]
            else "loss"
            if score[0] < score[1]
            else "draw"
        )
        if outcome is not None:
            if outcome not in ("win", "draw", "loss") or (score is not None and outcome != result):
                raise ValueError("경기 스코어와 승무패 판독 결과가 일치하지 않습니다.")
            result = outcome
        day = day_key()
        today = add_result(self.daily.get(day, record()), result)
        total = add_result(self.total, result)
        history = {**self.daily, day: today}
        self._save(total, history, self.corrections)
        self.session = add_result(self.session, result)
        self.daily, self.total = history, total
        try:
            self._samples(frame, result, score, today, conflict=conflict)
        except OSError as exc:
            self.log(f"경기 결과 샘플 저장 실패: {exc}")
        return result

    def _save(self, total, history, corrections):
        day = day_key()
        today = history.get(day, record())
        data = {"Date": day, "DailyHistory": history,
                **{"Today" + k: v for k, v in today.items()},
                **{"Total" + k: v for k, v in total.items()}}
        if corrections:
            data["ResultCorrections"] = corrections
        self.root.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=self.root, delete=False, mode="w", encoding="utf-8-sig") as f:
            temp = Path(f.name)
            try:
                json.dump(data, f, ensure_ascii=False, indent=2)
                f.flush()
                os.fsync(f.fileno())
            except BaseException:
                f.close()
                temp.unlink(missing_ok=True)
                raise
        try:
            if self._primary_valid and self.path.exists():
                shutil.copyfile(self.path, self.path.with_suffix(".json.bak"))
            os.replace(temp, self.path)
            self._primary_valid = True
        finally:
            temp.unlink(missing_ok=True)

    def _write_sample_index(self, rows):
        table = io.StringIO(newline="")
        writer = csv.DictWriter(table, fieldnames=SAMPLE_FIELDS)
        writer.writeheader()
        writer.writerows(rows)
        # Binary output preserves CSV CRLF on Windows without doubling each CR.
        _atomic_bytes(self.diagnostics / "result_samples/samples.csv",
                      table.getvalue().encode("utf-8-sig"))

    def _ensure_corrected_backup(self):
        if not self.corrections:
            return
        path = self.path.with_suffix(".json.bak")
        try:
            data = json.loads(path.read_text("utf-8-sig"))
            saved = data.get("ResultCorrections", {})
            if isinstance(saved, dict) and all(saved.get(name) == value for name, value in self.corrections.items()):
                return
        except (OSError, ValueError, TypeError, AttributeError):
            pass
        if not self._primary_valid:
            raise OSError("보정 내역이 있는 전적 원본을 확인하지 못했습니다.")
        atomic_text(path, self.path.read_text("utf-8-sig"))

    def _backup_repair_originals(self, index):
        repairs = self.diagnostics / "repairs"
        if redirected(repairs):
            raise ValueError("전적 백업 폴더의 바로가기는 사용할 수 없습니다.")
        repairs.mkdir(parents=True, exist_ok=True)
        source = self.path if self._primary_valid else self.path.with_suffix(".json.bak")
        stats_data, csv_data = source.read_bytes(), index.read_bytes()
        pair = hashlib.sha256(stats_data + b"\0" + csv_data).hexdigest()[:16]
        for data, name in ((stats_data, f"stats-before-result-repair-{pair}.json"),
                           (csv_data, f"samples-before-result-repair-{pair}.csv")):
            backup = repairs / name
            if backup.exists():
                if redirected(backup) or not backup.is_file() or backup.read_bytes() != data:
                    raise OSError("기존 전적 백업의 무결성을 확인하지 못했습니다.")
            else:
                _atomic_bytes(backup, data)

    def _repair_unclassified(self, approved=None):
        folder = self.diagnostics / "result_samples"
        index = folder / "samples.csv"
        if not index.is_file() or any(redirected(path) for path in (self.diagnostics, folder, index)):
            return
        with index.open("r", encoding="utf-8-sig", newline="") as file:
            raw = file.read(16 * 1024 * 1024 + 1)
        if len(raw) > 16 * 1024 * 1024:
            raise ValueError("결과 목록이 너무 큽니다.")
        reader = csv.DictReader(io.StringIO(raw, newline=""))
        if tuple(reader.fieldnames or ()) != SAMPLE_FIELDS:
            return
        rows = list(reader)
        # Do not rewrite a partial/corrupt index and accidentally drop a later append.
        if any(None in row or any(value is None for value in row.values()) for row in rows):
            raise ValueError("경기 결과 목록에 불완전한 행이 있습니다.")
        occurrences = Counter(row["file"] for row in rows)
        candidates = {}
        for row in rows:
            name, day = row["file"], row["time"][:10]
            match = UNKNOWN_SAMPLE.fullmatch(name)
            if (row["result"] != "unclassified" or name in self.corrections or not match
                    or occurrences[name] != 1 or not valid_day(day)
                    or match[1] != day.replace("-", "") or not row["total"].isdigit()
                    or int(match[2]) != int(row["total"])
                    or not 0 < int(row["total"]) <= self.total["Count"]
                    or not row["today"].isdigit()
                    or not 0 < int(row["today"]) <= self.daily.get(day, record())["Count"]):
                continue
            if approved is not None and name not in approved:
                continue
            path = folder / name
            if not path.is_file() or redirected(path) or path.stat().st_size > 8 * 1024 * 1024:
                continue
            try:
                data = path.read_bytes()
                with Image.open(io.BytesIO(data)) as frame:
                    if frame.format != "PNG" or frame.width > 5120 or frame.height > 2880:
                        continue
                    if approved is not None:
                        item = approved[name]
                        digest = hashlib.sha256(data).hexdigest()
                        if (item["digest"] == digest and row["time"] == item["local_time"]
                                and not any(old.get("api_id") == item["match_id"] for old in self.corrections.values())):
                            candidates[name] = dict(day=day, outcome=item["outcome"], sha256=digest,
                                                    api_id=item["match_id"], score=list(item["score"]))
                        continue
                    if frame.info.get("fc_manager.result_conflict"):
                        continue
                    from .manager_vision import read_lobby_result, read_reward_result, reference_frame
                    ref = reference_frame(frame)
                    reading = read_reward_result(ref) or read_lobby_result(ref)
            except (OSError, ValueError, Image.DecompressionBombError):
                continue
            if reading:
                candidates[name] = {"day": day, "outcome": reading.outcome,
                                    "sha256": hashlib.sha256(data).hexdigest()}
                if getattr(reading, "score", None) is not None:
                    candidates[name]["score"] = list(reading.score)
        if candidates:
            per_day = Counter(item["day"] for item in candidates.values())
            if (self.total["Unclassified"] < len(candidates)
                    or any(self.daily.get(day, record())["Unclassified"] < count for day, count in per_day.items())):
                self.log("기존 미분류 재판독 보류 · 전적 집계와 결과 목록이 일치하지 않습니다.")
                candidates = {}
        if candidates:
            self._backup_repair_originals(index)
            total = dict(self.total)
            history = {day: dict(values) for day, values in self.daily.items()}
            corrections = {**self.corrections, **candidates}
            for item in candidates.values():
                key = OUTCOMES[item["outcome"]]
                for values in (total, history[item["day"]]):
                    values["Unclassified"] -= 1
                    values[key] += 1
            # This is the transaction boundary. Receipts and counters commit together.
            self._save(total, history, corrections)
            self.total, self.daily, self.corrections = total, history, corrections
            self._ensure_corrected_backup()
            self.log(f"기존 미분류 재판독 완료 · {len(candidates)}건 · 경기 수 유지 · 원본 백업 저장")
        changed = False
        for row in rows:
            correction = self.corrections.get(row["file"])
            if (row["result"] == "unclassified" and correction and correction["day"] == row["time"][:10]
                    and occurrences[row["file"]] == 1):
                row["result"] = correction["outcome"]
                changed = True
        if changed:
            self._write_sample_index(rows)

    def _samples(self, frame, result, score, today, *, conflict=""):
        now = datetime.now(KST)
        date = now.strftime("%Y-%m-%d %H:%M:%S")
        counts = [self.session["Count"], today["Count"], self.total["Count"]]
        suffix = f"match{counts[2]:04d}_{result}"
        result_dir = self.diagnostics / "result_samples"
        result_dir.mkdir(parents=True, exist_ok=True)
        name = f"Result_{now:%Y%m%d_%H%M%S}_{suffix}.png"
        metadata = PngInfo()
        if conflict:
            # The original pixels remain available for review, but this one
            # image cannot resolve disagreement between two same-match sources.
            metadata.add_text("fc_manager.result_conflict", conflict)
        frame.save(result_dir / name, pnginfo=metadata)
        append_csv(
            result_dir / "samples.csv",
            ["time", "session", "today", "total", "result", "file"],
            [date, *counts, result, name],
        )
        point_dir = self.diagnostics / "point_samples"
        base = f"Point_{now:%Y%m%d_%H%M%S}_{now.microsecond // 1000:03}_{suffix}"
        full_name, roi_name = base + "_full.png", base + "_score_area.png"
        (point_dir / "full").mkdir(parents=True, exist_ok=True)
        (point_dir / "score_area").mkdir(parents=True, exist_ok=True)
        # The full point sample and result sample represent the same capture.
        shutil.copyfile(result_dir / name, point_dir / "full" / full_name)
        w, h = frame.size
        frame.crop((round(w * 0.27), round(h * 0.27), round(w * 0.99), round(h * 0.82))).save(
            point_dir / "score_area" / roi_name
        )
        score_text = (f"{score[0]}:{score[1]}" if score is not None else
                      "점수 인식 실패" if result == "unclassified" else
                      RESULT_NAMES[result] + " 확인 · 스코어 미확인")
        append_csv(
            point_dir / "point_samples.csv",
            [
                "time",
                "session",
                "today",
                "total",
                "result",
                "match_score",
                "full_file",
                "score_area_file",
                "width",
                "height",
            ],
            [date, *counts, result, score_text, full_name, roi_name, w, h],
        )
        self.point_count += 1
