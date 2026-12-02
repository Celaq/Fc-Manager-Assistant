import csv
import hashlib
import importlib.util
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit
from zipfile import ZipFile

from PIL import Image


REPOSITORY = "Celaq/fc-manager-diagnostics"
TOKEN = "github_pat_" + "t" * 40
HEADER = ("time", "session", "today", "total", "result", "file")


def module():
    if importlib.util.find_spec("fc_manager.github_diagnostics") is None:
        raise AssertionError("GitHub diagnostics export and upload are not implemented")
    from fc_manager import github_diagnostics
    return github_diagnostics


class GitHubServer:
    """Exercise the actual request/response client without a GitHub credential."""
    def __init__(self):
        self.requests = []
        self.private = True
        self.release = None
        self.uploads = 0
        self.fail_after_upload = False
        self.bad_digest = False
        self.starter_once = False

    def open(self, request, timeout):
        url = urlsplit(request.full_url)
        method = request.get_method()
        self.requests.append((method, url.hostname, url.path))
        data = request.data
        if hasattr(data, "read"):
            data = data.read()
        if method == "GET" and url.path == f"/repos/{REPOSITORY}":
            reply = {"full_name": REPOSITORY, "private": self.private,
                     "permissions": {"push": True}, "default_branch": "main"}
        elif method == "GET" and "/releases/tags/" in url.path:
            if self.release is None:
                raise HTTPError(request.full_url, 404, "not found", {}, io.BytesIO())
            reply = self.release
        elif method == "POST" and url.path.endswith("/releases"):
            payload = json.loads(data)
            assert payload["make_latest"] == "false"
            self.release = {"id": 101, "tag_name": payload["tag_name"], "assets": [],
                            "html_url": f"https://github.com/{REPOSITORY}/releases/tag/{payload['tag_name']}"}
            reply = self.release
        elif method == "POST" and url.hostname == "uploads.github.com":
            assert int(request.get_header("Content-length")) == len(data)
            self.uploads += 1
            asset = {"id": 201, "name": parse_qs(url.query)["name"][0], "state": "uploaded",
                     "size": len(data), "digest": "sha256:" + hashlib.sha256(data).hexdigest()}
            if self.bad_digest:
                asset["digest"] = "sha256:" + "0" * 64
            self.release["assets"].append(asset)
            if self.starter_once:
                self.starter_once = False
                asset.update(state="starter", size=0)
                raise HTTPError(request.full_url, 502, "upstream failure", {}, io.BytesIO())
            if self.fail_after_upload:
                self.fail_after_upload = False
                raise URLError("connection lost after upload")
            reply = asset
        elif method == "DELETE" and url.path.endswith("/releases/assets/201"):
            self.release["assets"] = [asset for asset in self.release["assets"] if asset["id"] != 201]
            reply = {}
        else:
            raise AssertionError(f"Unexpected GitHub request: {method} {request.full_url}")
        return io.BytesIO(json.dumps(reply).encode())


class GitHubDiagnosticsTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.diagnostic = self.root / "오류확인용_보내기"
        self.samples = self.diagnostic / "result_samples"
        self.samples.mkdir(parents=True)
        self.rows = []

    def sample(self, number, outcome="unclassified"):
        name = f"Result_20261203_010203_match{number:04d}_{outcome}.png"
        Image.new("RGB", (128, 72), (number, 50, 100)).save(self.samples / name)
        self.rows.append(["2026-12-03 01:02:03", number, number, number, outcome, name])
        self.index()
        return name

    def index(self):
        with (self.samples / "samples.csv").open("w", encoding="utf-8-sig", newline="") as file:
            writer = csv.writer(file)
            writer.writerow(HEADER)
            writer.writerows(self.rows)

    def client(self, server):
        return module().GitHubAPI(TOKEN, opener=server)

    def service(self, server):
        service = module().GitHubDiagnostics(
            self.root, lambda text: None,
            protect=lambda value: value.encode().hex(),
            unprotect=lambda value: bytes.fromhex(value).decode(),
            api_factory=lambda token, **kwargs: module().GitHubAPI(token, opener=server, **kwargs))
        self.addCleanup(service.close)
        return service

    def finish(self, service):
        service.thread.join(3)
        self.assertFalse(service.busy)

    def test_export_contains_only_unknown_images_and_filtered_rows(self):
        name = self.sample(1)
        self.sample(2, "win")
        (self.root / "settings.json").write_text(TOKEN)
        batch = module().build_bundle(self.diagnostic, {})
        with ZipFile(batch.path) as archive:
            self.assertEqual(set(archive.namelist()),
                             {"manifest.json", "result_samples/samples.csv", "result_samples/" + name})
            records = list(csv.DictReader(io.StringIO(archive.read("result_samples/samples.csv").decode("utf-8-sig"))))
            self.assertEqual([row["file"] for row in records], [name])
            manifest = json.loads(archive.read("manifest.json"))
            self.assertEqual(manifest["samples"], batch.samples)
            self.assertNotIn(TOKEN.encode(), batch.path.read_bytes())
        self.assertTrue((self.samples / name).is_file())
        self.assertEqual(module().build_bundle(self.diagnostic, {}).sha256, batch.sha256)

    def test_export_rejects_unsafe_paths_symlinks_and_incomplete_rows(self):
        name = self.sample(1)
        Image.new("RGB", (4, 4)).save(self.root / "secret_unclassified.png")
        for unsafe in ("../../../secret_unclassified.png", "..\\secret_unclassified.png", "C:secret_unclassified.png"):
            self.rows.append(["2026-12-03 01:02:03", 9, 9, 9, "unclassified", unsafe])
        link = "Result_20261203_010203_match0008_unclassified.png"
        try:
            (self.samples / link).symlink_to(self.root / "secret_unclassified.png")
            self.rows.append(["2026-12-03 01:02:03", 8, 8, 8, "unclassified", link])
        except OSError:
            pass
        self.index()
        partial = "Result_20261203_010203_match0009_unclassified.png"
        Image.new("RGB", (4, 4)).save(self.samples / partial)
        with (self.samples / "samples.csv").open("ab") as file:
            file.write(("2026-12-03 01:02:03,9,9,9,unclassified," + partial).encode())
        batch = module().build_bundle(self.diagnostic, {})
        self.assertEqual(set(batch.samples), {name})

    def test_batch_limit_and_sent_receipts_preserve_remaining_samples(self):
        first, second, third = (self.sample(n) for n in range(1, 4))
        api = module()
        batch = api.build_bundle(self.diagnostic, {}, max_samples=2)
        self.assertEqual(list(batch.samples), [first, second])
        self.assertEqual(batch.remaining, 1)
        following = api.build_bundle(self.diagnostic, batch.samples)
        self.assertEqual(list(following.samples), [third])
        with self.assertRaisesRegex(ValueError, "미분류"):
            api.build_bundle(self.diagnostic, {**batch.samples, **following.samples})
        with self.assertRaisesRegex(ValueError, "크기|용량"):
            api.build_bundle(self.diagnostic, {}, max_bytes=1)

    def test_public_repository_is_rejected_before_remote_mutation(self):
        self.sample(1)
        server = GitHubServer()
        server.private = False
        with self.assertRaisesRegex(ValueError, "비공개"):
            self.client(server).upload(REPOSITORY, module().build_bundle(self.diagnostic, {}))
        self.assertEqual([row[0] for row in server.requests], ["GET"])

    def test_completed_upload_is_reused_after_response_timeout(self):
        self.sample(1)
        batch = module().build_bundle(self.diagnostic, {})
        server = GitHubServer()
        server.fail_after_upload = True
        client = self.client(server)
        with self.assertRaises(RuntimeError):
            client.upload(REPOSITORY, batch)
        url = client.upload(REPOSITORY, batch)
        self.assertTrue(url.startswith(f"https://github.com/{REPOSITORY}/releases/"))
        self.assertEqual(server.uploads, 1)

    def test_invalid_remote_digest_does_not_confirm_upload(self):
        self.sample(1)
        server = GitHubServer()
        server.bad_digest = True
        with self.assertRaisesRegex(RuntimeError, "검증|체크섬"):
            self.client(server).upload(REPOSITORY, module().build_bundle(self.diagnostic, {}))

    def test_encrypted_configuration_and_successful_receipt_survive_restart(self):
        name = self.sample(1)
        server = GitHubServer()
        service = self.service(server)
        service.configure(REPOSITORY, TOKEN)
        self.finish(service)
        self.assertEqual(service.repository, REPOSITORY)
        settings = self.root / "github-diagnostics.json"
        self.assertNotIn(TOKEN, settings.read_text())
        service.upload()
        self.finish(service)
        self.assertIn("완료", service.status)
        saved = json.loads(settings.read_text())
        self.assertIn(name, saved["sent"][REPOSITORY.casefold()])
        other = self.service(server)
        self.assertEqual(other.repository, REPOSITORY)
        other.upload()
        self.finish(other)
        self.assertIn("미분류", other.status)
        self.assertEqual(server.uploads, 1)

    def test_failure_keeps_samples_eligible_and_status_redacts_remote_errors(self):
        self.sample(1)
        server = GitHubServer()
        service = self.service(server)
        service.configure(REPOSITORY, TOKEN)
        self.finish(service)
        server.fail_after_upload = True
        service.upload()
        self.finish(service)
        saved = json.loads((self.root / "github-diagnostics.json").read_text())
        self.assertFalse(saved.get("sent", {}).get(REPOSITORY.casefold()))
        service.upload()
        self.finish(service)
        self.assertIn("완료", service.status)
        self.assertEqual(server.uploads, 1)
        with self.assertRaises(ValueError):
            service.configure("https://github.com/elsewhere/repo", TOKEN)

    def test_corrupt_settings_preserved_and_public_transition_is_blocked(self):
        file = self.root / "github-diagnostics.json"
        file.write_text("broken")
        server = GitHubServer()
        service = self.service(server)
        self.assertIn("설정", service.status)
        self.assertEqual(file.read_text(), "broken")
        service.configure(REPOSITORY, TOKEN)
        self.finish(service)
        self.sample(1)
        server.private = False
        service.upload()
        self.finish(service)
        self.assertIn("비공개", service.status)
        self.assertEqual(server.uploads, 0)

    def test_receipt_write_failure_can_retry_without_another_asset(self):
        name = self.sample(1)
        server = GitHubServer()
        service = self.service(server)
        service.configure(REPOSITORY, TOKEN)
        self.finish(service)
        with patch.object(service, "_store", side_effect=OSError("disk full")):
            service.upload()
            self.finish(service)
        self.assertNotIn(name, service.sent.get(REPOSITORY.casefold(), {}))
        service.upload()
        self.finish(service)
        self.assertIn("완료", service.status)
        self.assertEqual(server.uploads, 1)

    def test_closing_connection_job_rejects_duplicate_jobs_without_saving(self):
        entered, resume = threading.Event(), threading.Event()
        server = GitHubServer()
        original = server.open
        def blocked(request, timeout):
            entered.set()
            resume.wait(2)
            return original(request, timeout)
        server.open = blocked
        service = self.service(server)
        service.configure(REPOSITORY, TOKEN)
        try:
            self.assertTrue(entered.wait(1))
            with self.assertRaisesRegex(ValueError, "작업"):
                service.configure(REPOSITORY, TOKEN)
            service.close()
        finally:
            resume.set()
            self.finish(service)
        self.assertFalse((self.root / "github-diagnostics.json").exists())
        self.assertIn("취소", service.status)

    def test_http_error_never_echoes_server_content_or_token(self):
        server = GitHubServer()
        def denied(request, timeout):
            raise HTTPError(request.full_url, 403, TOKEN, {}, io.BytesIO(TOKEN.encode()))
        server.open = denied
        with self.assertRaisesRegex(RuntimeError, "403") as failure:
            self.client(server).verify_private(REPOSITORY)
        self.assertNotIn(TOKEN, str(failure.exception))

    def test_retry_keeps_pending_batch_when_new_match_and_version_arrive(self):
        first = self.sample(1)
        server = GitHubServer()
        service = self.service(server)
        service.configure(REPOSITORY, TOKEN)
        self.finish(service)
        server.fail_after_upload = True
        service.upload()
        self.finish(service)
        old_asset = server.release["assets"][0]["name"]
        second = self.sample(2)
        restarted = self.service(server)
        with patch.object(module(), "__version__", "3.4.4"):
            restarted.upload()
            self.finish(restarted)
        self.assertIn("완료", restarted.status)
        self.assertEqual(server.uploads, 1)
        self.assertEqual(server.release["assets"][0]["name"], old_asset)
        self.assertEqual(set(restarted.sent[REPOSITORY.casefold()]), {first})
        following = module().build_bundle(self.diagnostic, restarted.sent[REPOSITORY.casefold()])
        self.assertEqual(set(following.samples), {second})

    def test_empty_starter_asset_can_be_retried(self):
        self.sample(1)
        server = GitHubServer()
        server.starter_once = True
        batch = module().build_bundle(self.diagnostic, {})
        client = self.client(server)
        with self.assertRaises(RuntimeError):
            client.upload(REPOSITORY, batch)
        client.upload(REPOSITORY, batch)
        self.assertEqual(server.uploads, 2)
        self.assertEqual(len(server.release["assets"]), 1)
        self.assertEqual(server.release["assets"][0]["state"], "uploaded")

    def test_corrupt_repository_types_do_not_prevent_startup(self):
        path = self.root / "github-diagnostics.json"
        for value in (None, 5, {}, []):
            path.write_text(json.dumps({"repository": value, "EncryptedToken": ""}))
            service = self.service(GitHubServer())
            self.assertIn("설정", service.status)

    def test_root_redirect_and_windows_junction_are_rejected(self):
        self.sample(1)
        api = module()
        with patch.object(Path, "is_junction", lambda path: path == self.samples, create=True):
            with self.assertRaises(ValueError):
                api.build_bundle(self.diagnostic, {})
        original = self.root / "redirected"
        self.diagnostic.rename(original)
        try:
            self.diagnostic.symlink_to(original, target_is_directory=True)
        except OSError:
            return
        with self.assertRaises(ValueError):
            api.build_bundle(self.diagnostic, {})

    def test_installation_guard_blocks_both_configuration_and_upload(self):
        self.sample(1)
        service = self.service(GitHubServer())
        service.configure(REPOSITORY, TOKEN)
        self.finish(service)
        service.available = lambda: False
        for action in (lambda: service.configure(REPOSITORY, TOKEN), service.upload):
            with self.assertRaisesRegex(ValueError, "업데이트"):
                action()


if __name__ == "__main__":
    unittest.main()
