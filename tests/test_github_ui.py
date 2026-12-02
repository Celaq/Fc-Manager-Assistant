from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from fc_manager import github_ui


class Variable:
    def __init__(self, parent, value=""):
        self.value = value

    def get(self):
        return self.value

    def set(self, value):
        self.value = value


class Widget:
    created = []

    def __init__(self, parent, **options):
        self.options = options
        self.states = set()
        self.callbacks = []
        self.created.append(self)

    def pack(self, **kwargs):
        pass

    def grid(self, **kwargs):
        pass

    def columnconfigure(self, *args, **kwargs):
        pass

    def state(self, states):
        for state in states:
            if state.startswith("!"):
                self.states.discard(state[1:])
            else:
                self.states.add(state)

    def after(self, delay, callback):
        self.callbacks.append(callback)


class GitHubUITests(unittest.TestCase):
    def setUp(self):
        Widget.created = []
        self.service = SimpleNamespace(repository="Celaq/fc-manager-diagnostics", token="saved-token",
            status="ready", busy=False, closed=False, available=lambda: True, upload=Mock(), configure=Mock())
        widgets = SimpleNamespace(**{name: Widget for name in ("Frame", "LabelFrame", "Label", "Entry", "Button")})
        self.enterContext(patch.object(github_ui, "ttk", widgets))
        self.enterContext(patch.object(github_ui, "StringVar", Variable))
        self.panel = github_ui.build_github_tab(None, self.service)
        self.upload = next(widget for widget in Widget.created
                           if widget.options.get("text") == "미분류 자료 GitHub로 보내기")

    def test_unsaved_destination_never_sends_to_previous_repository(self):
        entry = next(widget for widget in Widget.created if "textvariable" in widget.options)
        entry.options["textvariable"].set("Celaq/another-private-repository")
        # Covers the interval before the periodic widget refresh too.
        self.upload.options["command"]()
        self.service.upload.assert_not_called()
        self.assertIn("저장소", self.service.status)
        self.panel.callbacks[-1]()
        self.assertIn("disabled", self.upload.states)

    def test_saved_destination_sends_and_active_target_is_visible(self):
        self.upload.options["command"]()
        self.service.upload.assert_called_once_with()
        displayed = [widget.options["textvariable"].get() for widget in Widget.created
                     if "textvariable" in widget.options]
        self.assertIn("현재 전송 대상: " + self.service.repository, displayed)

    def test_installation_disables_tab_actions(self):
        self.service.available = lambda: False
        self.panel.callbacks[-1]()
        for widget in Widget.created:
            if widget.options.get("text") in ("연결 확인 및 저장", "미분류 자료 GitHub로 보내기"):
                self.assertIn("disabled", widget.states)
