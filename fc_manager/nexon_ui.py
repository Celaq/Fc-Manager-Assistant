"""Korean manual lookup page. Only the Tk thread touches widgets."""

from pathlib import Path
from queue import Empty, Queue
import threading
import tkinter as tk
from tkinter import ttk

from . import nexon
from .manager_stats import RESULT_NAMES


def _value(value, suffix=""):
    if value is None:
        return "—"
    return (f"{value:.1f}" if type(value) is float else str(value)) + suffix


def _table(parent, columns):
    panel = ttk.Frame(parent)
    panel.pack(side="left", fill="both", expand=True)
    tree = ttk.Treeview(
        panel, show="headings", selectmode="browse", height=4, columns=[name for name, _ in columns]
    )
    scroll = ttk.Scrollbar(panel, command=tree.yview)
    scroll.pack(side="right", fill="y")
    tree.configure(yscrollcommand=scroll.set)
    for name, width in columns:
        tree.heading(name, text=name)
        tree.column(name, width=width, minwidth=35, anchor="center")
    tree.pack(fill="both", expand=True)
    return tree


class NexonPage:
    def __init__(self, parent, desktop):
        self.parent, self.desktop = parent, desktop
        self.path = Path(desktop.data) / "nexon.json"
        self.results = Queue()
        self.busy = False
        self.rows, self.names = [], {}
        self.status = tk.StringVar(
            parent, "본인 구단주명과 넥슨 Open API 키를 입력하세요. 키는 현재 Windows 계정으로 암호화됩니다."
        )
        try:
            nickname, key = nexon.load_settings(self.path)
        except nexon.NexonError as exc:
            nickname, key = "", ""
            self.status.set(str(exc))
        self.nickname = tk.StringVar(parent, nickname)
        self.key = tk.StringVar(parent, key)
        self.repair = tk.BooleanVar(parent, False)
        self.summary = tk.StringVar(parent, "최근 감독모드 10경기 · 경기 선택 시 선수별 기록을 표시합니다.")
        self.advice = tk.StringVar(parent)
        bar = ttk.Frame(parent)
        bar.pack(fill="x")
        self.controls = []
        for title, var, width, mask in (("구단주명", self.nickname, 14, ""), ("API 키", self.key, 21, "*")):
            ttk.Label(bar, text=title).pack(side="left")
            entry = ttk.Entry(bar, textvariable=var, width=width, show=mask)
            entry.pack(side="left", padx=(4, 12), expand=True, fill="x")
            self.controls.append(entry)
        for title, callback, style in (
            ("저장 및 조회", self.refresh, "Start.TButton"),
            ("설정 삭제", self.clear, "TButton"),
        ):
            button = ttk.Button(bar, text=title, command=callback, style=style)
            button.pack(side="left", padx=2)
            self.controls.append(button)
        options = ttk.Frame(parent)
        options.pack(fill="x", pady=4)
        repair = ttk.Checkbutton(options, text="이 계정으로 미분류 보정", variable=self.repair)
        repair.pack(side="left")
        self.controls.append(repair)
        ttk.Label(options, text="조회 후 보정 후보를 확인합니다.", style="Detail.TLabel").pack(
            side="left", padx=8
        )
        ttk.Label(options, text="Data based on NEXON Open API", style="Detail.TLabel").pack(side="right")
        ttk.Label(parent, textvariable=self.status, style="Detail.TLabel", wraplength=770).pack(anchor="w")
        ttk.Label(parent, textvariable=self.summary).pack(anchor="w", pady=5)
        ttk.Label(parent, textvariable=self.advice, foreground="#bcfa38", wraplength=770).pack(
            side="bottom", anchor="w", pady=4
        )
        tables = ttk.Frame(parent)
        tables.pack(fill="both", expand=True)
        self.matches = _table(
            tables,
            [
                ("한국 시간", 115),
                ("결과", 46),
                ("스코어", 60),
                ("점유율", 62),
                ("슛/허용", 72),
                ("패스 성공", 83),
            ],
        )
        self.players = _table(tables, [("선수 (카드 ID)", 158), ("평점", 48), ("골", 40), ("도움", 45)])
        self.matches.bind("<<TreeviewSelect>>", self.select)

    def clear(self):
        if self.busy:
            return
        try:
            self.path.unlink(missing_ok=True)
        except OSError:
            self.status.set("설정 파일을 삭제할 수 없습니다.")
            return
        self.nickname.set("")
        self.key.set("")
        self.repair.set(False)
        self.display([])
        self.status.set("저장한 구단주명과 API 키를 삭제했습니다.")

    def refresh(self):
        if self.busy:
            return
        nickname, key = self.nickname.get().strip(), self.key.get().strip()
        if not nickname or not key or not key.isascii() or not key.isprintable() or " " in key:
            self.status.set("구단주명과 유효한 API 키를 입력하세요.")
            return
        repair = self.repair.get()
        self.repair.set(False)
        self.busy = True
        for widget in self.controls:
            widget.state(["disabled"])
        self.display([])
        self.status.set("감독모드 경기와 선수 기록을 조회하고 있습니다…")
        threading.Thread(target=self.fetch, args=(nickname, key, repair), daemon=True).start()
        self.parent.after(80, self.poll)

    def fetch(self, nickname, key, repair):
        try:
            rows, skipped = nexon.recent_matches(nickname, key)
            message = f"{nickname} · 정상 종료 {len(rows)}경기 · 제외 {skipped}경기"
            try:
                nexon.save_settings(self.path, nickname, key)
                message += " · 설정 저장됨"
            except (OSError, ValueError):
                message += " · 설정 저장 실패"
            names = self.names
            if not names and any(row["players"] for row in rows):
                try:
                    names = nexon.player_names()
                except nexon.NexonError:
                    message += " · 선수명 대신 카드 ID 표시"
            summaries = []
            if repair:
                summaries = [
                    dict(
                        nickname=nickname,
                        **{k: row[k] for k in ("match_id", "ouid", "time", "score", "outcome")},
                    )
                    for row in rows
                ]
            self.results.put((message, rows, names, summaries))
        except nexon.NexonError as exc:
            self.results.put((str(exc), [], self.names, []))
        except Exception:
            self.results.put(("경기 데이터를 처리할 수 없습니다.", [], self.names, []))

    def poll(self):
        try:
            message, rows, self.names, summaries = self.results.get_nowait()
        except Empty:
            self.parent.after(80, self.poll)
            return
        self.busy = False
        for widget in self.controls:
            widget.state(["!disabled"])
        self.status.set(message)
        self.display(rows)
        if summaries:
            self.desktop.events.put(("nexon_matches", summaries))

    def display(self, rows):
        self.rows = rows
        self.matches.delete(*self.matches.get_children())
        self.players.delete(*self.players.get_children())
        self.advice.set(nexon.advice(rows))
        self.summary.set("표시할 경기 없음")
        if not rows:
            return
        s = nexon.summary(rows)
        self.summary.set(
            f"{s['win']}승 {s['draw']}무 {s['loss']}패    경기당 평균  ·  점유율 {_value(s['possession'], '%')}"
            f"    슛 {_value(s['shots'])}    패스 성공률 {_value(s['pass_rate'], '%')}    |    경기 선택 → 선수 기록"
        )
        for i, row in enumerate(rows):
            gf, ga = row["score"]
            self.matches.insert(
                "",
                "end",
                iid=str(i),
                values=(
                    row["time"][5:16],
                    RESULT_NAMES[row["outcome"]],
                    f"{gf} - {ga}",
                    _value(row["possession"], "%"),
                    f"{_value(row['shots'])}/{_value(row['against'])}",
                    _value(row["pass_rate"], "%"),
                ),
            )
        self.matches.selection_set("0")

    def select(self, event=None):
        self.players.delete(*self.players.get_children())
        selection = self.matches.selection()
        if not selection:
            return
        for player in self.rows[int(selection[0])]["players"]:
            spid = player["spid"]
            name = self.names.get(spid)
            self.players.insert(
                "",
                "end",
                values=(
                    f"{name} ({spid})" if name else spid,
                    _value(player["rating"]),
                    _value(player["goals"]),
                    _value(player["assists"]),
                ),
            )
