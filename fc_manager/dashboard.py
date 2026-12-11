"""Desktop navigation and the live match overview."""

import os
from pathlib import Path
import tkinter as tk
from tkinter import ttk, font

from PIL import Image, ImageTk

from .analysis import recent

BG, PANEL, TEXT, MUTED, LIME = "#101419", "#191f26", "#f6f8fa", "#a7b1bf", "#bcfa38"
FACE = "Malgun Gothic" if os.name == "nt" else "Noto Sans CJK KR"


def theme(root):
    root.configure(bg=BG)
    s = ttk.Style(root)
    s.theme_use("clam")
    font.nametofont("TkDefaultFont").configure(family=FACE, size=-14)
    root.option_add("*Font", (FACE, -14))
    s.configure(
        ".",
        background=BG,
        foreground=TEXT,
        fieldbackground=PANEL,
        bordercolor="#303941",
        darkcolor=BG,
        lightcolor=BG,
        arrowcolor=TEXT,
        insertcolor=TEXT,
        selectbackground="#35482b",
    )
    s.configure("TButton", padding=(12, 8), borderwidth=0, background="#252d36", font=(FACE, -14, "bold"))
    s.map(
        "TButton", background=[("disabled", PANEL), ("active", "#35414d")], foreground=[("disabled", "#76818b")]
    )
    s.configure("Start.TButton", background=LIME, foreground=BG)
    s.map(
        "Start.TButton",
        background=[("disabled", PANEL), ("active", "#d2ff72")],
        foreground=[("disabled", "#76818b"), ("!disabled", BG)],
    )
    s.configure("Detail.TLabel", foreground=MUTED)
    s.configure("TLabelframe.Label", foreground=LIME, font=(FACE, -14, "bold"))
    for name in ("TCheckbutton", "TRadiobutton"):
        s.map(
            name,
            background=[("active", BG)],
            indicatorbackground=[("selected", LIME), ("!selected", "#647281")],
        )
    for name in ("TCombobox", "TSpinbox", "TEntry"):
        s.configure(name, padding=5)
        s.map(name, fieldbackground=[("readonly", PANEL)], foreground=[("readonly", TEXT)])
    s.configure("Treeview", rowheight=32, background=PANEL, fieldbackground=PANEL, borderwidth=0)
    s.configure("Treeview.Heading", background="#242d36", padding=7)
    s.map("Treeview", background=[("selected", "#35482b")])
    root.option_add("*TCombobox*Listbox.background", PANEL)
    root.option_add("*TCombobox*Listbox.foreground", TEXT)


def label(parent, text="", color=TEXT, size=14, bold=False, **kw):
    return tk.Label(
        parent,
        text=text,
        bg=parent["bg"],
        fg=color,
        bd=0,
        highlightthickness=0,
        font=(FACE, -size, "bold" if bold else "normal"),
        **kw,
    )


class Shell:
    def __init__(self, app):
        self.app = app
        root = app.root
        rail = tk.Frame(root, bg="#0a0e12", width=166)
        rail.pack(side="left", fill="y")
        rail.pack_propagate(False)
        brand = tk.Frame(rail, bg=rail["bg"])
        brand.pack(fill="x", padx=15, pady=(16, 13))
        tk.Label(brand, text="FC", fg=LIME, bg=rail["bg"], font=("Arial", -25, "bold italic")).pack(side="left")
        label(brand, "MANAGER", size=16, bold=True).pack(side="left", padx=5)
        self.pages, self.links = {}, {}
        self.current = ""
        main = tk.Frame(root, bg=BG)
        main.pack(fill="both", expand=True, padx=22, pady=14)
        header = tk.Frame(main, bg=BG)
        header.pack(fill="x", pady=(0, 12))
        self.title = label(header, size=24, bold=True)
        self.title.pack(side="left")
        self.profile = tk.Button(
            header,
            bg=PANEL,
            fg=TEXT,
            activebackground="#313a44",
            activeforeground=LIME,
            bd=0,
            highlightthickness=0,
            padx=14,
            pady=6,
            cursor="hand2",
            command=lambda: self.show("프로필"),
        )
        self.profile.pack(side="right")
        label(header, text="프로필", color=MUTED, size=12).pack(side="right", padx=8)
        label(header, textvariable=app.release_status, color=MUTED, size=12).pack(side="right", padx=14)
        footer = tk.Frame(main, bg=BG)
        footer.pack(side="bottom", fill="x", pady=(12, 0))
        app.stop_button = ttk.Button(footer, text="중지   F12", command=app.stop)
        app.finish_button = ttk.Button(footer, command=app.finish)
        app.start_button = ttk.Button(
            footer, text="▶   시작   F9", style="Start.TButton", command=lambda: app.invoke(app.start_manager)
        )
        for btn in (app.stop_button, app.finish_button, app.start_button):
            btn.pack(side="right", padx=(6, 0))
        label(footer, textvariable=app.status, color=MUTED, anchor="w", wraplength=420, size=13).pack(
            side="left", fill="x", expand=True
        )
        body = tk.Frame(main, bg=BG)
        body.pack(fill="both", expand=True)
        for group, names in (
            ("플레이", ("감독모드", "진행 설정", "훈련코치", "자동 시작")),
            ("데이터", ("경기 분석", "넥슨 분석", "전적", "실행 기록")),
            ("관리", ("프로필", "Discord 알림", "GitHub 자료", "도구 및 설정")),
        ):
            label(rail, group, color="#818d9a", size=12, bold=True).pack(anchor="w", padx=21, pady=(8, 4))
            for name in names:
                b = tk.Button(
                    rail,
                    text="    " + name,
                    anchor="w",
                    bg=rail["bg"],
                    fg=MUTED,
                    bd=0,
                    highlightthickness=0,
                    font=(FACE, -14, "bold"),
                    activebackground=PANEL,
                    activeforeground=LIME,
                    cursor="hand2",
                    pady=4,
                    command=lambda n=name: self.show(n),
                )
                b.pack(fill="x", padx=9, pady=1)
                self.links[name] = b
                self.pages[name] = ttk.Frame(body)
        self.hero = tk.Canvas(self.pages["감독모드"], height=228, bg=BG, highlightthickness=0)
        self.hero.pack(fill="x")
        with Image.open(Path(__file__).with_name("pitch.png")) as image:
            self.pitch = image.convert("RGB")
        self.hero.bind("<Configure>", lambda e: self.draw())
        self.size = None
        self.last_total = None
        home = self.pages["감독모드"]
        bar = tk.Frame(home, bg=BG)
        bar.pack(fill="x", pady=(15, 9))
        label(bar, "최근 경기", size=18, bold=True).pack(side="left")
        label(bar, "저장된 전적 전체", size=12, color=MUTED).pack(side="left", padx=12)
        ttk.Button(bar, text="경기 분석  →", command=lambda: self.show("경기 분석")).pack(side="right")
        self.list = tk.Frame(home, bg=PANEL)
        self.list.pack(fill="both", expand=True)
        self.list.pack_propagate(False)
        self.draw_key = None
        self.show("감독모드")

    def show(self, name):
        if self.current:
            self.pages[self.current].pack_forget()
            self.links[self.current].configure(bg="#0a0e12", fg=MUTED)
        self.current = name
        self.links[name].configure(bg="#23321c", fg=LIME)
        self.title.configure(text=name)
        self.pages[name].pack(fill="both", expand=True)
        if name == "경기 분석":
            self.app.analysis.refresh()
        elif name == "감독모드":
            self.refresh()
            self.draw()

    def refresh(self):
        for child in self.list.winfo_children():
            child.destroy()
        try:
            rows = recent(self.app.data, limit=5)
        except (ValueError, OSError) as exc:
            label(self.list, str(exc), color=MUTED).pack(pady=24)
            return
        if not rows:
            label(self.list, "첫 경기가 끝나면 결과와 캡처가 여기에 표시됩니다.", color=MUTED).pack(expand=True)
        if rows:
            titles = tk.Frame(self.list, bg=PANEL)
            titles.pack(fill="x", padx=18, pady=(6, 0))
            for title, width, pad in (("경기 종료", 15, 0), ("결과", 8, 18), ("스코어", 9, 20)):
                label(titles, title, color=MUTED, width=width, anchor="w" if width != 8 else "center").pack(
                    side="left", padx=pad
                )
            label(titles, "경기 화면", color=MUTED, size=12).pack(side="right")
        for item in rows:
            line = tk.Frame(self.list, bg=PANEL)
            line.pack(fill="x", expand=True, padx=18, pady=2)
            name, color = {
                "win": ("승", "#9cedb3"),
                "loss": ("패", "#ff9292"),
                "draw": ("무", TEXT),
                "unclassified": ("미분류", "#ffd073"),
            }[item["outcome"]]
            label(line, item["time"][5:16], color=MUTED, width=15, anchor="w").pack(side="left")
            label(line, name, color=color, bold=True, width=8).pack(side="left", padx=18)
            score = item["score"]
            label(line, f"{score[0]}   –   {score[1]}" if score else "—", bold=True, size=16).pack(
                side="left", padx=20
            )
            if not item["path"]:
                label(line, "캡처 없음", color=MUTED, size=12).pack(side="right")
            if item["path"]:
                tk.Button(
                    line,
                    text="화면 보기   ↗",
                    fg=MUTED,
                    bg=PANEL,
                    activebackground=PANEL,
                    activeforeground=LIME,
                    bd=0,
                    highlightthickness=0,
                    cursor="hand2",
                    command=lambda p=item["path"]: self.app.invoke(lambda: os.startfile(p)),
                ).pack(side="right")

    def update(self):
        total = self.app.state["total"]
        if self.last_total != total:
            self.last_total = dict(total)
            self.refresh()
            if self.current == "경기 분석":
                self.app.analysis.refresh()
        self.draw()

    def draw(self):
        c, app = self.hero, self.app
        w, h = c.winfo_width(), c.winfo_height()
        if w < 50 or self.current != "감독모드":
            return
        key = (
            w,
            h,
            app.state["count"],
            app.state["limit"],
            app.state["running"],
            app.state["armed"],
            str(app.state.get("run_stats")),
            app.limit.get(),
            app.limit_enabled.get(),
            app.parking.get(),
        )
        if key == getattr(self, "draw_key", None):
            return
        self.draw_key = key
        if self.size != (w, h):
            self.photo = ImageTk.PhotoImage(self.pitch.resize((w, h), Image.Resampling.LANCZOS), master=c)
            self.size = (w, h)
        c.delete("all")
        c.create_image(0, 0, image=self.photo, anchor="nw")

        def text(x, y, value, size, color=TEXT):
            c.create_text(x, y, text=value, fill=color, font=(FACE, -size, "bold"), anchor="w")

        state = app.state
        count = state["count"]
        limit = state["limit"]
        if not count and not state["running"]:
            raw = app.limit.get()
            limit = int(raw) if app.limit_enabled.get() and raw.isdecimal() and len(raw) <= 4 else 0
        mode = "주차 모드" if app.parking.get() else "일반 모드"
        status = "진행 중" if state["running"] else "예약 중" if state["armed"] else "대기 중"
        text(25, 29, f"●  {status}     ·     {mode}", 15, LIME)
        text(22, 82, f"{count} / {limit} 판" if limit else f"{count} 판 완료", 44)
        text(25, 129, f"남은 경기  {max(0, limit - count)}판" if limit else "판수 제한 없음", 14, MUTED)
        end = min(430, w // 2)
        c.create_rectangle(25, 155, end, 160, fill="#36413f", outline="")
        if limit:
            text(end - 52, 129, f"{min(100, count * 100 // limit)}%", 14, LIME)
        if limit and count:
            c.create_rectangle(25, 155, 25 + (end - 25) * min(1, count / limit), 160, fill=LIME, outline="")
        stats = state.get("run_stats", state["session"])
        win, draw, loss, unknown = (stats[k] for k in ("Win", "Draw", "Loss", "Unclassified"))
        n = win + draw + loss
        rate = f"{100 * win / n:.1f}%" if n else "—"
        text(25, 194, f"{win}승   {draw}무   {loss}패     ·     미분류 {unknown}     ·     승률 {rate}", 17)
