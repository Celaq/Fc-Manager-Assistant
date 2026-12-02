from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from pathlib import Path
from queue import Queue
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic, sleep
from unittest import TestCase, skipUnless
from unittest.mock import Mock, patch
import os

from fc_manager.controller import Controller, Options, Presence
from fc_manager.migrate import import_existing, import_neighbor
from fc_manager.runtime import Context, assets_directory


class Game:
    def __init__(self):
        self.score = None

    def game_present(self):
        return False

    def focus_game(self, on_wait=None):
        return True

    def focus_game_for_maintenance(self):
        return False

    def poll_hotkeys(self):
        return set()

    def read_tier(self, image):
        return ""

    def read_rank(self, image):
        return self.score

    def capture(self):
        from PIL import Image
        return Image.new("RGB", (1280, 720))

    def pin_client(self):
        return nullcontext()

    def manager_frame_scope(self, game_only):
        return nullcontext()


class IntegrationTests(TestCase):
    def setUp(self):
        self.data = Path(self.enterContext(TemporaryDirectory()))
        self.assets = self.enterContext(assets_directory())
        self.game = Game()
        self.ctx = Context(self.game, self.assets, self.data, Queue(), Event())
        self.controller = Controller(self.ctx)

    def test_double_read_invalidation(self):
        self.game.score = 3000
        self.assertEqual(self.controller._confirm_rank(True), 3000)
        self.game.score = None
        with self.assertRaises(ValueError):
            self.controller._confirm_rank(True)
        with self.assertRaises(ValueError):
            self.controller.manager.start(parking=True, target=4000)

    def test_start_selects_game_before_manager_starts(self):
        calls = []
        def focus(on_wait):
            calls.append("focus")
            return True
        def start(**options):
            calls.append("start")
            self.ctx.cancel.set()
            self.controller.manager.running = True
        with patch.object(self.game, "focus_game", focus), patch.object(self.controller.manager, "start", start):
            self.controller._run_manager(None)
        self.assertEqual(calls, ["focus", "start"])

    def test_unavailable_game_does_not_start_automation(self):
        with patch.object(self.game, "focus_game", side_effect=RuntimeError("game unavailable")), \
                patch.object(self.controller.manager, "start") as start:
            self.controller._work("manager", (Options(), None))
        start.assert_not_called()
        self.assertFalse(self.controller.manager.running)

    def test_manager_start_notifies_once_after_success(self):
        with patch.object(self.ctx, "notify") as notify:
            self.game.focus_game = Mock(side_effect=RuntimeError("game unavailable"))
            self.controller._work("manager", (Options(), None))
            notify.assert_not_called()
            self.game.focus_game.side_effect = None
            self.game.game_present = lambda: True
            with patch.object(self.controller.manager, "tick", side_effect=self.ctx.cancel.set):
                self.controller._work("manager", (Options(limit=20), None))
            notify.assert_called_once()
            self.assertIn("감독모드 시작", notify.call_args.args[0])
            self.assertIn("20판", notify.call_args.args[1])

    def test_periodic_update_checks_notify_while_running_without_installing(self):
        from fc_manager.app import Desktop
        from fc_manager import update
        app = object.__new__(Desktop)
        self.assertTrue(hasattr(app, "poll_updates"))
        app.root, app.discord, app.release_status = Mock(), Mock(), Mock()
        app.update_button, app.buttons = Mock(), Mock()
        app.ctx, app.events = self.ctx, Queue()
        app.install_root, app.active = self.data, "manager"
        app.checking = app.installing = app.closing = False
        release = update.Release("3.5.0", update.asset_url("3.5.0"), "a" * 64, "변경 내용")
        app.available_release = release
        with patch.object(update, "check_for_update", return_value=release), \
                patch.object(update, "prepare_update") as prepare, patch.object(update, "activate_update") as activate:
            app.poll_updates()
            name, value = app.events.get(timeout=2)
            app.handle(name, value)
            prepare.assert_not_called()
            activate.assert_not_called()
        app.discord.notify_update.assert_called_once_with(release)
        app.root.after.assert_called_once_with(30 * 60 * 1000, app.poll_updates)
        self.assertEqual(app.active, "manager")
        app.active = ""
        with patch.object(update, "prepare_update") as prepare, patch.object(update, "activate_update") as activate:
            app.check_update()
            name, value = app.events.get(timeout=2)
            self.assertEqual((name, value), ("installed", release.version))
            prepare.assert_called_once_with(release, self.data)
            activate.assert_called_once_with(release, self.data)
        app.closing = True
        app.poll_updates()
        self.assertEqual(app.root.after.call_count, 1)

    def test_explicit_start_in_armed_reservation_selects_running_game(self):
        self.controller.maintenance.arm(datetime.now(timezone.utc) + timedelta(hours=1))
        self.controller.commands.put(("start", Options()))
        with patch.object(self.game, "game_present", return_value=True), patch.object(self.game, "focus_game") as focus:
            self.controller._controls()
        focus.assert_called_once_with(on_wait=self.ctx.log)
        self.assertTrue(self.controller.manager.running)

    def test_update_install_waits_for_github_transfer(self):
        from fc_manager.app import Desktop
        from fc_manager import update
        app = object.__new__(Desktop)
        app.root, app.buttons, app.release_status = Mock(), Mock(), Mock()
        app.events = Queue()
        app.install_root, app.active = self.data, ""
        app.github = Mock(busy=True)
        app.checking = app.installing = app.closing = False
        app.available_release = update.Release("3.5.0", update.asset_url("3.5.0"), "a" * 64, "")
        with patch.object(update, "prepare_update"), patch.object(update, "activate_update"):
            with self.assertRaisesRegex(ValueError, "GitHub|전송"):
                app.check_update()

    def test_exit_debounce_and_relaunch(self):
        state = Presence(False)
        for now, exists, exited in [(0, False, False), (2, True, False), (3, False, False),
                                    (5, True, False), (7, False, False), (9, False, False),
                                    (10, False, True), (13, False, False)]:
            self.assertEqual(state.exited(exists, now), exited)

    def test_reservation_worker_ownership_and_cancel(self):
        reserve = datetime.now(timezone.utc) + timedelta(hours=1)
        self.game.focus_game = Mock()
        self.controller.launch("manager", (Options(), reserve))
        try:
            with self.assertRaises(ValueError):
                self.controller.launch("bp")
            until = monotonic() + 2
            while not self.controller.maintenance.armed and monotonic() < until:
                sleep(.01)
            self.assertTrue(self.controller.maintenance.armed)
            self.controller.submit("cancel_reservation")
            self.controller.thread.join(2)
            self.assertFalse(self.controller.busy)
            self.assertFalse(self.controller.manager.running)
            self.game.focus_game.assert_not_called()
        finally:
            self.controller.stop()

    def test_migration_retry_preserves_personal_data(self):
        old = self.data / "FC_Manager_v3.3.4"
        new = self.data / "python"
        old.mkdir()
        new.mkdir()
        (old / "FCManager.ps1").touch()
        (old / "settings.json").write_bytes(b"encrypted-old")
        (old / "stats.json").write_bytes(b"scores")
        icons = old / ".coach-icons"
        icons.mkdir()
        (icons / "training_trait_icon_012.png").write_bytes(b"image")
        self.assertEqual(import_neighbor(new), 3)
        (new / "settings.json").write_bytes(b"encrypted-new")
        self.assertEqual(import_existing(old, new), 0)
        self.assertEqual((new / "settings.json").read_bytes(), b"encrypted-new")
        self.assertEqual((old / "settings.json").read_bytes(), b"encrypted-old")

    @skipUnless(os.environ.get("DISPLAY") or os.name == "nt", "graphical desktop required")
    def test_gui_commands_through_normal_entry_points(self):
        import tkinter as tk
        from fc_manager.app import Desktop
        root = tk.Tk()
        app = Desktop(root, self.game, self.assets, self.data)
        try:
            root.update_idletasks()
            self.assertEqual(len(app.coach.boxes), 7)
            self.assertTrue(app.github_upload_button.winfo_exists())
            self.assertEqual(app.github.repository, "Celaq/fc-manager-diagnostics")
            self.assertIn("먼저", app.remote_command("start"))
            app.start_button.invoke()
            self.assertEqual(app.active, "manager")
            app.stop_button.invoke()
            app.control.thread.join(2)
            self.assertFalse(app.control.busy)
        finally:
            app.close()
            root.mainloop()
