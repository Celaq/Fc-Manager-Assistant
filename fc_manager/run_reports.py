"""Personal webhook summaries for consecutive automation runs in one app session."""


class RunReports:
    def __init__(self, ctx):
        self.ctx = ctx
        self.hires = self.spent = 0

    def _notify(self, title, message):
        try:
            self.ctx.notify(title, message)
        except Exception as exc:
            self.ctx.log(f"종료 리포트 알림 실패 · {exc}")

    def coach(self, hired, spent, reason):
        self.hires += int(hired)
        self.spent += spent
        self._notify(
            "훈련코치 모집 종료 리포트", f"코치 영입 {int(hired)}명 · 소모 {spent} CP\n종료 사유 · {reason}"
        )

    def manager(self, title, row, tiers, reason, rank=None, results=None, *, today=None):
        if (
            reason == "사용자 중지"
            and not row["Count"]
            and not any(tiers.values())
            and not self.hires
            and not self.spent
        ):
            return
        classified = row["Win"] + row["Draw"] + row["Loss"]
        rate = f"{100 * row['Win'] / classified:.1f}%" if classified else "—"
        lines = [
            f"이번 실행 {row['Count']}판 · {row['Win']}승 {row['Draw']}무 {row['Loss']}패",
            f"승률 {rate} (분류 {classified}판 기준) · 미분류 {row['Unclassified']}판",
            f"승급 {tiers['승급']}회 · 강등 {tiers['강등']}회 · 잔류 {tiers['잔류']}회",
            f"직전 감독모드 리포트 이후 코치 영입 {self.hires}명 · 소모 {self.spent} CP",
        ]
        if today is not None:
            lines.insert(0, f"오늘 {today['Count']}판 · {today['Win']}승 {today['Draw']}무 {today['Loss']}패 · 미분류 {today['Unclassified']}판")
        if results:
            from .analysis import insights, summary

            latest = results[::-1]
            totals = summary(latest)
            if totals["scored"]:
                lines.append(
                    f"평균 득점 {totals['gf']:.2f} · 실점 {totals['ga']:.2f} (스코어 확인 {totals['scored']}판)"
                )
            trend, tip = insights(latest)
            if len(latest) >= 20:
                lines.append(trend)
            if summary(latest[:10])["scored"] >= 5:
                lines.append(tip)
        if rank is not None:
            lines.append(f"랭킹 점수 {rank}점")
        lines.append(f"종료 사유 · {reason}")
        self._notify(title, "\n".join(lines))
        self.hires = self.spent = 0
