"""Private GitHub diagnostics settings; all network work belongs to the service."""

from tkinter import StringVar, ttk
import webbrowser


def build_github_tab(parent, service):
    panel = ttk.Frame(parent, padding=12)
    panel.pack(fill="both", expand=True)
    settings = ttk.LabelFrame(panel, text="미분류 경기 자료 · 비공개 GitHub", padding=12)
    settings.pack(fill="x")
    settings.columnconfigure(1, weight=1)
    repository = StringVar(panel, value=service.repository)
    token = StringVar(panel)
    status = StringVar(panel, value=service.status)
    active = StringVar(panel)
    ttk.Label(settings, text="저장소").grid(row=0, column=0, sticky="w", padx=(0, 8), pady=5)
    repo_entry = ttk.Entry(settings, textvariable=repository)
    repo_entry.grid(row=0, column=1, sticky="ew", pady=5)
    ttk.Label(settings, text="GitHub 토큰").grid(row=1, column=0, sticky="w", padx=(0, 8), pady=5)
    token_entry = ttk.Entry(settings, textvariable=token, show="*")
    token_entry.grid(row=1, column=1, sticky="ew", pady=5)
    ttk.Label(settings, text="토큰 칸을 비워 두면 저장된 연결을 사용합니다.", style="Detail.TLabel").grid(
        row=2, column=0, columnspan=2, sticky="w", pady=(0, 8))
    actions = ttk.Frame(settings)
    actions.grid(row=3, column=0, columnspan=2, sticky="w")

    def run(action):
        try:
            action()
        except (ValueError, OSError, RuntimeError) as exc:
            service.status = str(exc)
        status.set(service.status)

    connect = ttk.Button(actions, text="연결 확인 및 저장",
                         command=lambda: run(lambda: service.configure(repository.get(), token.get())))
    connect.pack(side="left", padx=(0, 8))
    def destination_saved():
        return repository.get().strip().casefold() == service.repository.casefold()

    def send():
        if not destination_saved():
            raise ValueError("저장소 이름을 바꾸셨습니다. 먼저 연결 확인 및 저장을 누르세요.")
        service.upload()

    upload = ttk.Button(actions, text="미분류 자료 GitHub로 보내기", command=lambda: run(send))
    upload.pack(side="left")
    ttk.Label(settings, textvariable=status, wraplength=740).grid(
        row=4, column=0, columnspan=2, sticky="w", pady=(10, 0))
    ttk.Label(settings, textvariable=active, wraplength=740, style="Detail.TLabel").grid(
        row=5, column=0, columnspan=2, sticky="w", pady=(5, 0))
    help_box = ttk.LabelFrame(panel, text="처음 연결할 때", padding=12)
    help_box.pack(fill="x", pady=(12, 0))
    text = ("1. 본인 계정에 Private 저장소를 만들고 README를 추가합니다.\n"
            "2. GitHub 토큰에서 해당 저장소만 선택하고 Contents를 Read and write로 설정합니다.\n"
            "3. 위에 저장소 이름과 토큰을 입력한 뒤 연결 확인 및 저장을 누릅니다.\n\n"
            "버튼을 누르면 아직 보내지 않은 미분류 화면과 해당 경기 기록만 ZIP으로 전송합니다. "
            "한 번에 최대 100건이며 원본과 ZIP은 진단 폴더에 보관합니다. "
            "전송 후 이 대화에서 확인을 요청하시면 됩니다. "
            "Codex의 GitHub 연결에도 해당 비공개 저장소 접근 권한이 필요합니다.")
    ttk.Label(help_box, text=text, wraplength=750, justify="left").pack(anchor="w")
    links = ttk.Frame(help_box)
    links.pack(fill="x", pady=(10, 0))
    ttk.Button(links, text="GitHub 저장소 만들기", command=lambda: webbrowser.open(
        "https://github.com/new?name=fc-manager-diagnostics&visibility=private")).pack(side="left", padx=(0, 8))
    ttk.Button(links, text="GitHub 토큰 발급", command=lambda: webbrowser.open(
        "https://github.com/settings/personal-access-tokens/new")).pack(side="left")

    def refresh():
        status.set(service.status)
        active.set("현재 전송 대상: " + service.repository if service.token else "GitHub 연결이 필요합니다.")
        blocked = service.busy or service.closed or not service.available()
        state = ["disabled"] if blocked else ["!disabled"]
        for widget in (connect, upload, repo_entry, token_entry):
            widget.state(state)
        upload.state(["disabled"] if blocked or not destination_saved() else ["!disabled"])
        if not service.closed:
            panel.after(500, refresh)
    refresh()
    return panel
