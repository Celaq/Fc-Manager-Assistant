"""Local named settings. Login, notification and diagnostic credentials stay global."""

import json
from pathlib import Path
from tkinter import StringVar, messagebox, ttk

from .coach import _replace_file, validate_preferences


FLAGS = ("parking", "floor_enabled", "limit_enabled", "club", "mission", "game_only")
NUMBERS = {"target": (1, 99999, "목표점수"), "minimum": (0, 99999, "최저점수"), "limit": (1, 9999, "판수")}


def _check_name(name):
    if not isinstance(name, str) or not name.isprintable() or not 1 <= len(name) <= 24 or name.strip() != name:
        raise ValueError("계정 이름은 1~24자로 입력하세요.")


def _load(path):
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    try:
        active, profiles = data["active"], data["profiles"]
        if not isinstance(profiles, dict) or active not in profiles:
            raise ValueError("선택한 계정이 없습니다.")
        for name, settings in profiles.items():
            _check_name(name)
            if set(settings) != {*FLAGS, *NUMBERS, "rows", "cp"} or any(
                type(settings[k]) is not bool for k in FLAGS
            ):
                raise ValueError("진행 설정 오류")
            for key, (low, high, label) in NUMBERS.items():
                if type(settings[key]) is not int or not low <= settings[key] <= high:
                    raise ValueError(f"{label} 설정 오류")
            validate_preferences(settings["rows"], settings["cp"])
            if len(settings["rows"]) != 7:
                raise ValueError("코치 조합 수 오류")
        return active, profiles
    except (KeyError, TypeError) as exc:
        raise ValueError("계정 설정 형식 오류") from exc


class Profiles:
    def __init__(self, parent, desktop):
        self.desktop = desktop
        self.path = Path(desktop.data) / "profiles.json"
        self.name = StringVar(parent, "기본")
        self.new_name = StringVar(parent)
        self.notice = StringVar(parent)
        self.profiles = {"기본": None}
        self.recover = False
        try:
            active, self.profiles = _load(self.path)
        except FileNotFoundError:
            pass  # Seed the first save from the current UI, including legacy coach preferences.
        except (OSError, ValueError) as exc:
            self.recover = True
            self.notice.set(f"계정 설정 읽기 실패 · 다음 저장 시 원본을 profiles.json.bak에 보관합니다. {exc}")
        else:
            self.name.set(active)
            self._apply(self.profiles[active])
        desktop.coach.on_save = self._save_coach

        group = ttk.LabelFrame(parent, text="계정별 설정", padding=16)
        group.pack(fill="x")
        ttk.Label(group, text="게임에서 로그인한 계정에 맞춰 설정을 직접 선택하세요.").pack(anchor="w")
        row = ttk.Frame(group)
        row.pack(fill="x", pady=(16, 8))
        ttk.Label(row, text="현재 계정", width=12).pack(side="left")
        self.selector = ttk.Combobox(row, width=24, state="readonly")
        self.selector.pack(side="left")
        self.selector.bind("<<ComboboxSelected>>", self._select)
        self.save_button = desktop.button(row, "설정 저장", self.save, "Start.TButton")
        self.delete_button = desktop.button(row, "계정 설정 삭제", self.delete)
        row = ttk.Frame(group)
        row.pack(fill="x", pady=(0, 12))
        ttk.Label(row, text="새 계정 이름", width=12).pack(side="left")
        self.entry = ttk.Entry(row, width=26, textvariable=self.new_name)
        self.entry.pack(side="left")
        self.create_button = desktop.button(row, "현재 설정으로 추가", self.create)
        ttk.Label(
            group,
            text="계정 전환 시 기존 설정을 저장하고 시작점수를 초기화합니다. 주차 전에 점수를 다시 확인하세요.",
            style="Detail.TLabel",
            wraplength=720,
        ).pack(anchor="w")
        ttk.Label(
            group,
            text="감독모드 옵션과 훈련코치 조합·CP 한도만 저장합니다. 게임 로그인 정보는 입력하지 마세요.",
            style="Detail.TLabel",
            wraplength=720,
        ).pack(anchor="w", pady=(4, 12))
        ttk.Label(group, textvariable=self.notice, wraplength=720).pack(anchor="w")
        self.refresh_state()

    def _busy(self):
        d = self.desktop
        return d.active or d.installing or d.closing or d.control.busy

    def refresh_state(self):
        busy = self._busy()
        self.selector.configure(values=list(self.profiles), state="disabled" if busy else "readonly")
        self.selector.set(self.name.get())
        for widget in (self.entry, self.create_button, self.save_button, self.delete_button):
            widget.state(["disabled"] if busy else ["!disabled"])
        if len(self.profiles) == 1:
            self.delete_button.state(["disabled"])

    def _current(self, coach=None):
        d = self.desktop
        rows, cp = coach or d.coach.preferences()
        options = {key: getattr(d, key).get() for key in FLAGS}
        for key, bounds in NUMBERS.items():
            options[key] = d.integer(getattr(d, key), *bounds)
        return dict(options, rows=rows, cp=cp)

    def _apply(self, settings):
        for key in (*FLAGS, *NUMBERS):
            getattr(self.desktop, key).set(settings[key])
        self.desktop.coach.apply_preferences(settings["rows"], settings["cp"])

    def _commit(self, active, profiles):
        if self._busy():
            raise ValueError("진행 중인 작업을 먼저 중지하세요.")
        if self.recover:
            _replace_file(self.path.with_suffix(".json.bak"), self.path.read_bytes())
        encoded = json.dumps({"active": active, "profiles": profiles}, ensure_ascii=False, indent=2)
        _replace_file(self.path, encoded.encode("utf-8"))
        self.recover = False
        self.profiles = profiles
        if active != self.name.get():
            self.name.set(active)
            self._apply(profiles[active])
            d = self.desktop
            manager = d.control.manager
            manager.rank_read_at = manager.starting_rank = manager.current_rank = None
            d.display_snapshot(d.control.snapshot())
            d.status.set(f"{active} · 계정 설정 전환 완료")
            self.notice.set(f"{active} 설정을 불러왔습니다.")
        else:
            self.notice.set(f"{active} 설정을 저장했습니다.")
        self.refresh_state()

    def _save_coach(self, rows, limit):
        self.save((rows, limit))

    def save(self, coach=None):
        active = self.name.get()
        self._commit(active, {**self.profiles, active: self._current(coach)})

    def create(self):
        name = self.new_name.get().strip()
        _check_name(name)
        if any(name.casefold() == old.casefold() for old in self.profiles):
            raise ValueError("이미 등록된 계정 이름입니다.")
        current = self._current()
        self._commit(name, {**self.profiles, self.name.get(): current, name: current})
        self.new_name.set("")

    def _select(self, event):
        selected = self.selector.get()
        self.selector.set(self.name.get())
        self.desktop.invoke(lambda: self.switch(selected))

    def switch(self, name):
        if name not in self.profiles:
            raise ValueError("등록되지 않은 계정입니다.")
        if name != self.name.get():
            self._commit(name, {**self.profiles, self.name.get(): self._current()})

    def delete(self):
        if len(self.profiles) == 1:
            raise ValueError("계정 설정이 하나 이상 필요합니다.")
        active = self.name.get()
        if messagebox.askyesno("계정 설정 삭제", f"‘{active}’의 설정을 삭제할까요?", parent=self.desktop.root):
            remaining = {k: v for k, v in self.profiles.items() if k != active}
            self._commit(next(iter(remaining)), remaining)
