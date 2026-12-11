"""Local match comparisons for the desktop analysis tab."""

import tkinter as tk
from tkinter import ttk

from .analysis import insights, recent, summary, time_bands
from .dashboard import FACE

BG, SURFACE, TRACK = "#101419", "#191f26", "#303943"
TEXT, MUTED, ACCENT = "#f0f4f7", "#acb8c4", "#bcfa38"


class AnalysisPage:
    def __init__(self, parent, desktop):
        self.data = desktop.data
        header = ttk.Frame(parent)
        header.pack(fill="x", pady=(0, 6))
        ttk.Label(header, text="최근 50경기 비교", font=(FACE, -18, "bold")).pack(side="left")
        ttk.Button(header, text="새로고침", command=self.refresh).pack(side="right")
        self.info = ttk.Label(header, foreground=MUTED)
        self.info.pack(side="right", padx=12)
        self.chart = tk.Canvas(parent, background=BG, highlightthickness=0, width=1, height=1)
        self.chart.pack(fill="both", expand=True)
        self.chart.bind("<Configure>", self._draw)
        self.refresh()

    def refresh(self):
        self.rows = recent(self.data)
        self.info.configure(
            text=f"로컬 기록 {len(self.rows)}경기   ·   승률은 미분류 제외   ·   평균은 스코어 확인 경기 기준"
        )
        self._draw()

    def _text(self, x, y, value, color=TEXT, size=14, bold=False, **kwargs):
        self.chart.create_text(
            x, y, text=value, fill=color, anchor="w", font=(FACE, -size, "bold" if bold else "normal"), **kwargs
        )

    def _bar(self, x, y, width, rate):
        self.chart.create_rectangle(x, y - 4, x + width, y + 4, fill=TRACK, outline="")
        if rate:
            self.chart.create_rectangle(x, y - 4, x + width * rate, y + 4, fill=ACCENT, outline="")
        value = "—" if rate is None else f"{rate:.1%}"
        self._text(x + width + 10, y, value, ACCENT, bold=True)

    def _draw(self, event=None):
        c = self.chart
        w, h = c.winfo_width(), c.winfo_height()
        c.delete("all")
        if w <= 1 or h <= 1:
            return
        if not self.rows:
            self._text(22, h / 2 - 18, "저장된 경기 기록이 없습니다.", size=18, bold=True)
            self._text(22, h / 2 + 18, "감독모드 경기가 끝나면 승률과 득실점 분석이 표시됩니다.", MUTED)
            return

        # All comparisons use the same 0–100% scale.
        split, top = w * 0.61, h * 0.49
        c.create_rectangle(0, 0, w, top, fill=SURFACE, outline="")
        c.create_rectangle(0, top + 8, split - 4, h, fill=SURFACE, outline="")
        c.create_rectangle(split + 4, top + 8, w, h, fill=SURFACE, outline="")
        font = min(15, max(12, int(w / 61)), max(12, int(h / 24)))
        for x, label in (
            (0.02, "최근 경기"),
            (0.16, "승 / 무 / 패"),
            (0.33, "승률"),
            (0.66, "평균 득점"),
            (0.77, "평균 실점"),
            (0.88, "스코어 확인"),
        ):
            self._text(w * x, top * 0.125, label, MUTED, font - 1)
        for i, limit in enumerate((10, 20, 50)):
            data = summary(self.rows[:limit])
            y = top * (0.375 + 0.25 * i)
            c.create_line(16, y - top / 8, w - 16, y - top / 8, fill=TRACK)
            window = f"{limit}경기" if data["count"] == limit else f"{data['count']} / {limit}경기"
            self._text(0.02 * w, y, window, size=font, bold=True)
            self._text(0.16 * w, y, f"{data['wins']} / {data['draws']} / {data['losses']}", size=font)
            self._bar(0.33 * w, y, 0.23 * w, data["rate"])
            for x, key in ((0.66, "gf"), (0.77, "ga")):
                self._text(x * w, y, "—" if not data["scored"] else f"{data[key]:.2f}", size=font)
            self._text(0.88 * w, y, f"{data['scored']}경기", MUTED, font)

        low, height = top + 8, h - top - 8
        streak = summary(self.rows)["streak"]
        latest = self.rows[0]["outcome"]
        if streak > 1:
            label = {"win": "연승", "draw": "경기 연속 무승부", "loss": "연패"}[latest]
            sequence = f"{streak}{label}"
        else:
            label = {"win": "승리", "draw": "무승부", "loss": "패배", "unclassified": "미분류"}[latest]
            sequence = f"최근 경기 {label}"
        self._text(16, low + 0.15 * height, "현재 흐름", size=font + 1, bold=True)
        self._text(108, low + 0.15 * height, sequence, ACCENT, font + 1, True)
        trend, tip = insights(self.rows)
        self._text(16, low + 0.47 * height, trend, TEXT, font, width=split - 36)
        self._text(16, low + 0.80 * height, tip, MUTED, font, width=split - 36)

        x = split + 20
        self._text(x, low + 0.15 * height, "종료 시간대별 승률  ·  한국 시간", size=font, bold=True)
        for i, data in enumerate(time_bands(self.rows)):
            y = low + (0.36 + 0.165 * i) * height
            self._text(x, y, f"{i * 6:02}–{i * 6 + 6:02}시", MUTED, font - 1)
            self._text(x + 64, y, f"{data['known']}경기", TEXT, font - 1)
            self._bar(x + 120, y, max(16, w - x - 202), data["rate"])
