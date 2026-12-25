"""Cooperative controller for normal and parking manager matches."""

from dataclasses import dataclass
from datetime import datetime
import os
from pathlib import Path
import tempfile
from time import monotonic

import numpy as np

from . import manager_stats
from .manager_stats import MatchStats, RESULT_NAMES, add_result, append_csv, record
from .run_reports import RunReports
from .manager_vision import (
    REWARD, Detector, RewardResult, is_reward, is_reward_summary,
    read_lobby_result, read_points, read_reward_result, read_score, reference_frame,
    read_tier_tally, tier_match_outcome,
)


@dataclass
class ResultSampling:
    score: tuple | None = None
    outcome: str | None = None
    last_outcome: str | None = None
    score_attempts: int = 0
    rank_attempts: int = 0
    last_rank: int | str | None = None
    missing_until: float | None = None
    initial_image: object | None = None


@dataclass
class ResultEvidence:
    image: object
    captured_at: float
    label: str
    reading: RewardResult | None = None


class Manager:
    def __init__(self, ctx, on_lobby=None, read_rank=None, read_tier=None, clock=monotonic):
        self.ctx, self.on_lobby = ctx, on_lobby
        self.read_rank, self.read_tier, self.clock = read_rank, read_tier, clock
        self.detector = Detector(ctx.assets)
        self.stats = MatchStats(ctx.data, ctx.log)
        self.running = self.paused = self.parking = self.finish_after = False
        self.action_count = self.pause_count = 0
        self.reports = RunReports(ctx)
        self._reset_run()
        self.limit = 0
        self.current_rank = self.starting_rank = self.rank_read_at = None
        self.status = "대기 중"
        self.result_counted = False
        self.match_active = False
        self.match_seen = False
        self.tier_disabled = False
        self.tier_samples = 0
        self.last_tier_sample = None
        self.last_alert = -float("inf")
        self.last_result_report = -float("inf")
        self.result_reports = 0
        self.result_evidence = None
        self.lobby_baseline = None

    @property
    def run_count(self):
        return self.run_stats["Count"]

    def _reset_run(self):
        self.report_day = manager_stats.day_key()
        self.run_stats = record()
        self.run_results = []
        self.tiers = {"승급": 0, "강등": 0, "잔류": 0}
        self.parking_reason = ""

    def confirm_rank(self, points):
        if not isinstance(points, int) or not 1000 <= points <= 9999:
            raise ValueError("챔피언스 시작점수를 확인하지 못했습니다.")
        self.starting_rank, self.rank_read_at = points, self.clock()

    def validate_start(self, parking=False, target=0, minimum=None, limit=0):
        if parking:
            if self.rank_read_at is None or self.clock() - self.rank_read_at > 300:
                raise ValueError("먼저 챔피언스 감독 랭킹 화면에서 시작점수를 읽고 5분 안에 시작해 주세요.")
            if target <= self.starting_rank:
                raise ValueError("목표점수는 시작점수보다 커야 합니다.")
            if minimum is not None and minimum >= self.starting_rank:
                raise ValueError("최저점수는 시작점수보다 작아야 합니다.")
        if limit < 0:
            raise ValueError("진행 판수는 0 이상이어야 합니다.")

    def start(self, parking=False, target=0, minimum=None, limit=0):
        if self.running:
            return
        self.validate_start(parking, target, minimum, limit)
        self.running, self.parking = True, parking
        self.finish_after = self.required_finish = self.resync = False
        self.current_rank = self.starting_rank if parking else None
        self.rank_read_at = None
        self.target, self.minimum, self.limit = target, minimum, limit
        self._reset_run()
        self.last_tier_notice = None
        self._reset_transient()
        self.due = self.clock() + 0.5
        self.status = "화면 인식 중"
        self.ctx.log("화면 인식 자동 진행을 시작했습니다.")

    def _reset_transient(self):
        self.last = {}
        self.pending = self.resync_first = self.resume_at = None
        self.tier_wait = None
        self.confirm_wait = None
        self.result_probe_since = None
        self.result_evidence = None
        self.lobby_baseline = None
        self.match_active = False
        self.match_seen = False
        self.previous = self.last_button = None
        self.repeats = 0
        self.last_change = self.last_progress = self.repeated_since = self.due = self.clock()
        self.stuck = self.paused = False

    def resume_after_maintenance(self):
        if self.running:
            self._reset_transient()
            self.resync = self.parking
            self.status = "점검 후 감독모드 로비 확인"

    def _finish_match(self):
        if self.parking_reason:
            self.stop(self.parking_reason)
        elif self.limit and self.run_count >= self.limit:
            reason = f"설정 {self.limit}판 완료"
            self.stop(reason, title=f"FC 감독모드 {reason}")
        else:
            self.stop("이번 판 완료")

    def stop(self, reason="사용자 중지", *, title="FC 감독모드 종료 리포트"):
        if self.running:
            self.running = self.finish_after = self.paused = False
            self.pending = None
            self.status = f"중지 · {reason}"
            self.ctx.log(f"자동 진행을 중지했습니다. ({reason})")
            self.reports.manager(title, self.run_stats, self.tiers, reason, self.current_rank,
                                 self.run_results, today=self.stats.today)

    def toggle_finish(self):
        if self.running and not self.required_finish:
            self.finish_after = not self.finish_after
            self.ctx.log(
                "이번 판 완료 후 중지를 예약했습니다." if self.finish_after else "중지 예약을 취소했습니다."
            )
        return self.finish_after

    def summary(self):
        s, today = self.stats.session, self.stats.today
        info = (
            f"오늘 {today['Count']}판 ({today['Win']}승 {today['Draw']}무 {today['Loss']}패 · 미분류 {today['Unclassified']})"
            f" · 시작 후 {self.run_count}판 · 도우미 실행 후 {s['Count']}판"
            f" ({s['Win']}승 {s['Draw']}무 {s['Loss']}패 · 미분류 {s['Unclassified']})"
            f" · 전체 {self.stats.total['Count']}판"
        )
        if self.parking and self.current_rank is not None:
            info += f" · 랭킹 점수 {self.current_rank}점"
        return info

    def _notify_day_rollover(self):
        day = manager_stats.day_key()
        if day != self.report_day:
            self.report_day = day
            today_count = self.stats.today["Count"]
            self.ctx.notify(f"FC 감독모드 오늘 {today_count}판 · 일일 집계 시작", self.summary())

    def _game_frame(self):
        game = getattr(self.ctx, "game", None)
        if game is None:
            # Standalone contexts supply only verified FC captures.
            return True
        return game.captured_game()

    def _tier(self, image):
        if self.read_tier is None or self.tier_disabled or not self._game_frame():
            return ""
        from .windows_ocr import OcrUnavailable

        try:
            return self.read_tier(image) or ""
        except OcrUnavailable as exc:
            self.tier_disabled = True
            self.ctx.log(f"한국어 OCR 인식 불가: {exc}")
            self.ctx.notify("승급·강등·잔류 OCR 설정 필요", "Windows 한국어 광학 문자 인식을 설치해 주세요.")
            return ""

    def _stall(self, reason, image):
        now = self.clock()
        if now - self.last_alert < 600:
            return
        self.last_alert, self.stuck = now, True
        self.ctx.notify("FC 감독모드 멈춤 감지", reason + "\n" + self.summary())
        self.ctx.log(reason)
        if not self._game_frame():
            return
        directory = self.stats.diagnostics / "captures"
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"stuck_{datetime.now():%Y%m%d_%H%M%S}.png"
        image.save(path)
        if hasattr(self.ctx, "report"):
            self.ctx.report(reason, path)

    def _progress(self, button, image):
        now = self.clock()
        self.last_progress = now
        if self.last_button != button.file:
            if self.stuck:
                self.ctx.notify("FC 감독모드 정상 작동 재개", button.label + " · " + self.summary())
            self.stuck = False
            self.last_button, self.repeated_since, self.repeats = button.file, now, 1
            return
        self.repeats += 1
        if self.repeats >= 3:
            if button.file in {"skip", "s", "esc"}:
                if now - self.last_change >= 180:
                    self._stall(
                        "경기 진행 안내가 반복되는 동안 FC 화면이 3분 이상 변하지 않았습니다.", image
                    )
            elif now - self.repeated_since >= 15:
                self._stall(f"15초 이상 '{button.label}' 화면에서 같은 조작이 반복됐습니다.", image)

    def _check_limits(self):
        if self.current_rank is None:
            return False
        if self.current_rank >= self.target:
            reason = "주차 목표점수 도달"
        elif self.minimum is not None and self.current_rank <= self.minimum:
            reason = "주차 최저점수 도달"
        else:
            return False
        self.parking_reason = reason
        self.ctx.log(reason)
        return True

    def _park_result(self, reading):
        if reading == "league":
            self.current_rank, self.resync = None, False
            self.ctx.log("챔피언스 아래 등급 · 승점 합산 제외")
        elif reading is None:
            self.current_rank, self.resync = None, True
            self.finish_after = self.required_finish = True
            self.parking_reason = "주차 점수 판독 실패"
            self.ctx.log("주차 점수 재판독 실패")
            if hasattr(self.ctx, "report"):
                self.ctx.report("주차 점수 판독 실패")
        elif self.current_rank is None:
            self.resync = True
            self.ctx.log("챔피언스 점수 복귀 · 다음 경기 전 로비 점수 재확인")
        else:
            self.current_rank += reading
            append_csv(
                self.stats.diagnostics / "rank_points.csv",
                [],
                [
                    datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    self.stats.session["Count"],
                    reading,
                    self.current_rank,
                ],
            )
            self.ctx.log(f"주차 점수 {reading:+d}점 · 현재 {self.current_rank}점")
            if self._check_limits():
                self.finish_after = self.required_finish = True

    def _sample_result(self, image, ref):
        sample = self.pending
        if not self._game_frame():
            self.pending = None
            self.ctx.log("결과 화면이 변경되어 경기 집계를 보류했습니다.")
            return
        match = (self.detector.detect(image, ref, self.clock(), {}, context_override=REWARD)
                 if is_reward(ref) or self.match_active else None)
        if match is None or match.button != REWARD:
            now = self.clock()
            if sample.missing_until is None:
                sample.missing_until = now + 2
            if now < sample.missing_until:
                self.due = now + 0.25
                return
            self.pending = None
            self.ctx.log("경기 결과 재확인 실패 · 판수 집계 보류")
            if hasattr(self.ctx, "report"):
                self.ctx.report("경기 결과 재확인 실패 · 판수 집계 보류", sample.initial_image)
            return
        sample.missing_until = None
        self._remember_result(REWARD, image)
        if is_reward_summary(ref):
            result = read_reward_result(ref)
            sample.score_attempts += 1
            confirmed = result is not None and result.outcome == sample.last_outcome
            sample.last_outcome = result.outcome if result else None
            sample.score = result.score if result and confirmed else None
            sample.outcome = result.outcome if result and confirmed else None
            if not confirmed and sample.score_attempts < 13:
                self.due = self.clock() + 0.25
                return
        elif sample.score is None and sample.score_attempts < 13:
            sample.score = read_score(ref)
            sample.score_attempts += 1
            if sample.score is None and sample.score_attempts < 13:
                self.due = self.clock() + 0.25
                return
        reading = None
        if self.parking:
            reading = read_points(ref)
            sample.rank_attempts += 1
            confirmed = reading is not None and reading == sample.last_rank
            if not confirmed and sample.rank_attempts < 5:
                sample.last_rank = reading
                self.due = self.clock() + 0.3
                return
            if not confirmed:
                reading = None
        self._record_match(sample.score, image, reading, outcome=sample.outcome)
        # Verify 'Next' is still visible in the settled result before advancing.
        match = self.detector.detect(image, ref, self.clock(), self.last, context_override=REWARD)
        if match:
            self._act(match, image)

    def _record_match(self, score, image, reading=None, *, fallback=False, outcome=None, tier=False):
        sample_image = image
        evidence = self.result_evidence
        if evidence and self.clock() - evidence.captured_at > 90:
            evidence = None
        conflict = ""
        if fallback and score is None:
            ref = reference_frame(image)
            lobby = read_lobby_result(ref)
            tier_outcome = tier_match_outcome(self.lobby_baseline, read_tier_tally(ref)) if tier else None
            if tier_outcome:
                outcome = tier_outcome
                if evidence and evidence.reading and evidence.reading.outcome != outcome:
                    conflict = f"reward={evidence.reading.outcome};tier={outcome}"
                elif evidence and evidence.reading:
                    sample_image, score = evidence.image, evidence.reading.score
                else:
                    self.ctx.log(f"등급 결과 · 직전 로비 전적 차이 {RESULT_NAMES[outcome]} 확인 · 스코어 미확인")
            elif lobby:
                outcome = lobby.outcome
                if evidence and evidence.reading and evidence.reading.outcome != outcome:
                    conflict = f"reward={evidence.reading.outcome};lobby={outcome}"
                else:
                    self.ctx.log(f"로비 최근 전적 {lobby.played}번째 · {RESULT_NAMES[outcome]} 확인 · 스코어 미확인")
            elif evidence:
                sample_image = evidence.image
                result = evidence.reading
                if result:
                    outcome, score = result.outcome, result.score
                    self.ctx.log(f"확인 전 경기 보상 · {RESULT_NAMES[outcome]} 확인")
        if score is not None and outcome:
            scored = 'win' if score[0] > score[1] else 'loss' if score[0] < score[1] else 'draw'
            if scored != outcome:
                conflict = f"reward={outcome};score={score[0]}:{score[1]}"
        if conflict:
            self.ctx.log("경기 결과 근거 불일치 · 미분류 유지 · " + conflict)
            score = outcome = None
        if score is None and outcome is None and evidence and (not tier or evidence.reading):
            sample_image = evidence.image
            self.ctx.log(f"미분류 경기 · 확인 전 화면 보관 ({evidence.label})")
        self._notify_day_rollover()
        result = self.stats.register(score, sample_image, outcome=outcome, conflict=conflict)
        self.result_counted, self.pending = True, None
        self.result_evidence = None
        self.confirm_wait = None
        self.match_active = False
        self.match_seen = False
        self.run_stats = add_result(self.run_stats, result)
        self.run_results.append(dict(outcome=result, score=score))
        if self.parking:
            self._park_result(reading)
        if self.limit and self.run_count >= self.limit:
            self.finish_after = self.required_finish = True
        score_text = (f"{score[0]}:{score[1]}" if score is not None else
                      "미분류" if result == "unclassified" else RESULT_NAMES[result] + " · 스코어 미확인")
        self.ctx.log(f"경기 완료 {score_text} ({result}) · {self.summary()}")
        today_count = self.stats.today["Count"]
        if not self.finish_after and today_count and today_count % 20 == 0:
            self.ctx.notify(f"FC 감독모드 오늘 {today_count}판 진행 알림", self.summary())

    def _lobby(self, image):
        if not self._game_frame():
            self.resync_first = None
            return self.parking and self.resync
        if self.parking and self.resync:
            rank = self.read_rank(image) if self.read_rank else None
            if not self._game_frame():
                self.resync_first = None
                return True
            if rank is None:
                raise ValueError("등급 복귀 후 현재점수 재확인 실패")
            if self.resync_first is None:
                self.resync_first = rank
                self.due = self.clock() + 0.35
                return True
            if self.resync_first != rank:
                raise ValueError("등급 복귀 후 현재점수 연속 판독 불일치")
            self.current_rank, self.resync, self.resync_first = rank, False, None
            self.ctx.log(f"등급 복귀 후 현재 {rank}점 재확인")
            if self._check_limits():
                self.stop(self.parking_reason)
                return True
        return not self.finish_after and self.on_lobby is not None and self.on_lobby()

    def _remember_result(self, button, image):
        if (button.file not in {"click_2", "click_3", "reward_next"}
                or not (self.match_active and self.match_seen or self.pending and button == REWARD)
                or self.result_counted
                or not self._game_frame()):
            return
        reading = read_reward_result(reference_frame(image))
        if (self.result_evidence and self.result_evidence.reading
                and self.clock() - self.result_evidence.captured_at <= 90):
            if not reading or reading == self.result_evidence.reading:
                return
        self.result_evidence = ResultEvidence(image.copy(), self.clock(), button.label, reading)
        folder = self.stats.diagnostics / "captures"
        staged = None
        try:
            folder.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=folder, suffix=".png", delete=False) as file:
                staged = Path(file.name)
                image.save(file, format="PNG")
                file.flush()
                os.fsync(file.fileno())
            os.replace(staged, folder / "match-result-before-confirm.png")
        except OSError as exc:
            self.ctx.log(f"확인 전 결과 화면 저장 실패 · {exc}")
        finally:
            if staged:
                staged.unlink(missing_ok=True)

    def _act(self, match, image):
        button = match.button
        if (button.file.startswith("tier_") or button == REWARD) and not self._game_frame():
            return
        if self.ctx.stop_requested():
            self.stop()
            return
        if (button.file in {"click_2", "click_3"} and self.match_active and self.match_seen
                and not self.result_counted and self._game_frame()):
            now = self.clock()
            if self.confirm_wait is None:
                self.confirm_wait = now + 2
            if now < self.confirm_wait:
                self.status = "경기 결과 화면 전환 대기 중"
                self.due = now + 0.25
                return
        else:
            self.confirm_wait = None
        if button != REWARD:
            self._remember_result(button, image)
        if button.file == "click_1":
            if self._game_frame() and self.match_active and self.match_seen and not self.result_counted:
                lobby = read_lobby_result(reference_frame(image))
                if lobby and lobby == self.lobby_baseline:
                    self.ctx.log("로비 전적에 추가된 경기가 없어 집계를 보류했습니다.")
                    self.match_active = self.match_seen = False
                    self.result_evidence = None
                else:
                    self.ctx.log("경기 진행 후 감독모드 로비 복귀 확인 · 누락된 이번 경기 1판 집계")
                    self._record_match(None, image, fallback=True)
            if self.result_counted and self.finish_after:
                self._finish_match()
                return
            if self._lobby(image):
                return
        if button == REWARD and not self.result_counted:
            self.pending = ResultSampling(initial_image=image.copy())
            self._remember_result(button, image)
            self.status = "경기 결과 화면 안정화 중"
            self.due = self.clock() + 3.5
            return
        if button.file.startswith("tier_") and self.read_tier and not self.tier_disabled and not match.tier:
            now = self.clock()
            if self.tier_wait is None or self.tier_wait[0] != button.file:
                self.tier_wait = (button.file, now + 2)
            if now < self.tier_wait[1]:
                self.status = "승급·강등·잔류 결과 재판독 중"
                self.due = now + 0.35
                return
        self.tier_wait = None
        if button.file == "tier_result" and self.match_active and not self.result_counted:
            self.ctx.log("경기 진행 후 등급 결과 확인 · 누락된 이번 경기 1판 집계")
            self._record_match(None, image, fallback=True, tier=True)
        if match.tier in self.tiers and self.last_tier_notice is None:
            self.last_tier_notice = match.tier
            self.tiers[match.tier] += 1
            if not (button.file == "tier_result" and self.result_counted and self.finish_after):
                self.ctx.notify("감독모드 " + match.tier, self.summary())
        if (
            button.file == "tier_result"
            and self.read_tier
            and not match.tier
            and not self.tier_disabled
            and self.last_tier_sample != self.stats.session["Count"]
            and self.tier_samples < 5
        ):
            directory = self.stats.diagnostics / "captures"
            path = directory / f"tier_result_unknown_{datetime.now():%Y%m%d_%H%M%S_%f}.png"
            try:
                directory.mkdir(parents=True, exist_ok=True)
                image.save(path)
                self.ctx.log(f"승급·강등·잔류 결과 미인식 · 진단 화면 저장 {path.name}")
                if hasattr(self.ctx, "report"):
                    self.ctx.report("승급·강등·잔류 결과 판독 실패", path)
            except OSError as exc:
                self.ctx.log(f"승급·강등·잔류 진단 화면 저장 실패 · {exc}")
            self.tier_samples += 1
            self.last_tier_sample = self.stats.session["Count"]
        if button.file == "click_1" and self._game_frame():
            self.lobby_baseline = read_lobby_result(reference_frame(image))
        if button.action == "click":
            self.ctx.click(match.x, match.y)
        elif button.action != "none":
            self.ctx.key(button.action)
        if button.action != "none":
            self.confirm_wait = None
            if button.file == "click_1":
                self.match_active = False
                self.match_seen = False
                self.result_evidence = None
                self.result_counted = False
                self.last_tier_notice = self.last_tier_sample = None
            elif button.file == "network_confirm":
                self.lobby_baseline = None
                self.match_active = False
                self.match_seen = False
                self.result_evidence = None
            elif button.file in {"click_4", "skip", "s", "esc"} and self._game_frame():
                if not self.match_active:
                    self.result_evidence = None
                    self.last_tier_notice = self.last_tier_sample = None
                    self.ctx.log("경기 진행 확인 · 이번 경기 결과 추적")
                self.match_active = True
                if button.file in {"skip", "s", "esc"}:
                    self.match_seen = True
                self.result_counted = False
            self.action_count += 1
            self._progress(button, image)
        self.last[button.file] = self.clock()
        self.status = f"{button.label} · {button.action}"
        self.ctx.log(f"화면 인식 {self.status}")
        if (button == REWARD or button.file == "tier_result") and self.result_counted and self.finish_after:
            self._finish_match()

    def _tick(self):
        now = self.clock()
        image = self.ctx.capture()
        if image is None:
            self._pause()
            return
        if self.paused:
            if self.resume_at is None:
                self.resume_at = now + 1.5
            if now < self.resume_at:
                self.due = min(now + 0.15, self.resume_at)
                return
            self.paused = False
            self.resume_at = None
            self.previous = None
            self.last.clear()
            self.last_progress = self.last_change = now
            self.ctx.log("FC ONLINE 창으로 돌아와 화면 인식을 재개합니다.")
            self.due = now + 0.3
            return
        self.due = now + 0.65
        ref = reference_frame(image)
        if self.pending:
            self._sample_result(image, ref)
            return
        vis = ref[113:592:16, 194:1062:16].astype(np.int16)
        if self.previous is None or np.mean(np.abs(self.previous - vis).sum(axis=2) > 65) >= 0.01:
            self.last_change = now
        self.previous = vis
        match = None
        if self.match_active or self.result_counted:
            match = self.detector.detect(image, ref, now, self.last, context_override=REWARD)
        if match is None:
            match = self.detector.detect(image, ref, now, self.last, self._tier)
        if match is None and not self.result_counted and self._game_frame() and self.result_reports < 5:
            suspected = is_reward(ref) or self.detector.detect(image, ref, now, {}, context_override=REWARD)
            if suspected:
                if self.result_probe_since is None:
                    self.result_probe_since = now
                elif now - self.result_probe_since >= 1.5 and now - self.last_result_report >= 300:
                    self.ctx.log("경기 결과 후보 화면을 확인하지 못했습니다 · 진단 화면 저장")
                    if hasattr(self.ctx, "report"):
                        self.ctx.report("경기 결과 후보 화면 판독 실패", image)
                    self.last_result_report = now
                    self.result_reports += 1
            else:
                self.result_probe_since = None
        else:
            self.result_probe_since = None
        if match is None or not match.button.file.startswith("tier_"):
            self.tier_wait = None
        if match is None or match.button.file not in {"click_2", "click_3"}:
            self.confirm_wait = None
        if match is None or match.button.file != "click_1":
            self.resync_first = None
        if match:
            self._act(match, image)
        else:
            self.status = "등록 화면 대기 중"
            if now - self.last_progress >= 1200:
                self._stall("20분 동안 다음 조작 화면을 인식하지 못했습니다.", image)

    def _pause(self):
        if not self.paused:
            self.ctx.log("FC 창 대기 · 다른 창에 대한 입력을 멈췄습니다.")
            self.pause_count += 1
        self.paused = True
        self.resume_at = self.pending = self.resync_first = None
        self.confirm_wait = None
        self.result_evidence = None
        self.lobby_baseline = None
        self.status = "FC 창 대기 중"
        self.due = self.clock() + 0.15

    def tick(self):
        if not self.running:
            return
        if self.ctx.stop_requested():
            self.stop()
            return
        self._notify_day_rollover()
        if self.clock() < self.due:
            return
        from .windows import WindowUnavailable

        try:
            self._tick()
        except WindowUnavailable:
            self._pause()
