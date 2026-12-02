"""Filtered match evidence, private GitHub releases and current-user credentials."""

import csv
from dataclasses import dataclass
import hashlib
import io
import json
from pathlib import Path
import re
import stat
import tempfile
import threading
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from . import __version__, display_version
from .discord_io import atomic_text, protect, unprotect


DEFAULT_REPOSITORY = "Celaq/fc-manager-diagnostics"
MAX_SAMPLES = 100
MAX_BYTES = 48 * 1024 * 1024
MAX_IMAGE = 8 * 1024 * 1024
HEADER = ("time", "session", "today", "total", "result", "file")
REPOSITORY = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})/[A-Za-z0-9_.-]{1,100}", re.ASCII)
SAMPLE = re.compile(r"Result_[A-Za-z0-9_.-]+_unclassified\.png", re.ASCII)
SHA256 = re.compile(r"[0-9a-f]{64}", re.ASCII)


def repository_name(value):
    if not isinstance(value, str):
        raise ValueError("저장소는 소유자/저장소 이름 형식으로 입력하세요.")
    value = value.strip()
    if not REPOSITORY.fullmatch(value) or value.split("/")[1] in (".", ".."):
        raise ValueError("저장소는 소유자/저장소 이름 형식으로 입력하세요.")
    return value


def _redirected(path):
    """Windows junctions/reparse points need a separate check from POSIX symlinks."""
    if path.is_symlink() or getattr(path, "is_junction", lambda: False)():
        return True
    try:
        attributes = getattr(path.lstat(), "st_file_attributes", 0)
    except FileNotFoundError:
        return False
    return bool(attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)


@dataclass(frozen=True)
class Bundle:
    path: Path
    sha256: str
    samples: dict
    remaining: int


def _zip_entry(archive, name, data):
    info = ZipInfo(name)
    info.create_system = 0
    info.compress_type = ZIP_DEFLATED
    archive.writestr(info, data, compresslevel=6)


def build_bundle(diagnostic, sent, *, max_samples=MAX_SAMPLES, max_bytes=MAX_BYTES):
    """Snapshot completed CSV rows; never walk the diagnostics directory recursively."""
    diagnostic = Path(diagnostic)
    folder = diagnostic / "result_samples"
    index = folder / "samples.csv"
    if any(_redirected(path) for path in (diagnostic, folder, index)):
        raise ValueError("미분류 자료 폴더의 바로가기는 전송할 수 없습니다.")
    try:
        with index.open("rb") as source:
            raw = source.read(16 * 1024 * 1024 + 1)
    except FileNotFoundError:
        raise ValueError("아직 저장된 미분류 경기 자료가 없습니다.") from None
    if len(raw) > 16 * 1024 * 1024:
        raise ValueError("미분류 목록의 크기가 너무 큽니다.")
    # A concurrent append can expose a trailing half-row. Its PNG is considered next time.
    raw = raw[:raw.rfind(b"\n") + 1]
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline=""))
    if tuple(reader.fieldnames or ()) != HEADER:
        raise ValueError("미분류 경기 목록의 형식을 확인하세요.")
    selected, rows, images, seen = {}, [], {}, set()
    size = remaining = oversized = missing = 0
    for row in reader:
        name = row.get("file", "")
        if (row.get("result") != "unclassified" or not isinstance(name, str)
                or not SAMPLE.fullmatch(name) or name in seen or None in row
                or any(not (row.get(key) or "").isdigit() for key in ("session", "today", "total"))):
            continue
        seen.add(name)
        path = folder / name
        if _redirected(path) or not path.is_file():
            missing += 1
            continue
        try:
            with path.open("rb") as source:
                data = source.read(MAX_IMAGE + 1)
        except FileNotFoundError:
            missing += 1
            continue
        if len(data) > MAX_IMAGE or len(data) > max_bytes:
            oversized += 1
            continue
        if not data.startswith(b"\x89PNG\r\n\x1a\n"):
            missing += 1
            continue
        digest = hashlib.sha256(data).hexdigest()
        if sent.get(name) == digest:
            continue
        if len(selected) >= max_samples or size + len(data) > max_bytes:
            remaining += 1
            continue
        selected[name], images[name] = digest, data
        rows.append({key: row[key] for key in HEADER})
        size += len(data)
    if not selected:
        if oversized:
            raise ValueError("미분류 이미지의 크기가 전송 용량 제한을 초과합니다.")
        if missing:
            raise ValueError("미분류 기록에 해당하는 PNG 캡처 파일이 없습니다.")
        raise ValueError("새로 보낼 미분류 경기 자료가 없습니다.")
    table = io.StringIO(newline="")
    writer = csv.DictWriter(table, fieldnames=HEADER)
    writer.writeheader()
    writer.writerows(rows)
    manifest = {"schemaVersion": 1, "version": display_version(__version__), "samples": selected}
    output = diagnostic / "github_uploads"
    if _redirected(output):
        raise ValueError("전송 ZIP 폴더의 바로가기는 사용할 수 없습니다.")
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=output, suffix=".zip", delete=False) as temp:
        staged = Path(temp.name)
    try:
        with ZipFile(staged, "w") as archive:
            _zip_entry(archive, "manifest.json", json.dumps(manifest, ensure_ascii=False, sort_keys=True).encode())
            _zip_entry(archive, "result_samples/samples.csv", table.getvalue().encode("utf-8-sig"))
            for name, data in images.items():
                _zip_entry(archive, "result_samples/" + name, data)
        with staged.open("rb") as file:
            digest = hashlib.file_digest(file, "sha256").hexdigest()
        target = output / f"FC_Manager_unclassified_{digest}.zip"
        staged.replace(target)
        return Bundle(target, digest, selected, remaining)
    finally:
        staged.unlink(missing_ok=True)


class GitHubError(RuntimeError):
    def __init__(self, status):
        self.status = status
        detail = {401: "토큰이 올바른지, 만료되지 않았는지 확인하세요.",
                  403: "이 저장소의 Contents 읽기·쓰기 권한을 확인하세요.",
                  404: "저장소 이름과 토큰의 해당 저장소 접근 권한을 확인하세요.",
                  409: "저장소에 README 또는 첫 커밋을 추가하세요.",
                  422: "같은 이름의 전송 자료가 있는지 확인하고 다시 시도하세요.",
                  429: "요청이 많습니다. 잠시 후 다시 시도하세요."}.get(status, "잠시 후 다시 시도하세요.")
        super().__init__(f"GitHub HTTP {status} · {detail}")


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Never forward a credential or an evidence body to a redirected host.
        return None


class _UploadReader:
    def __init__(self, file, cancel, progress, size):
        self.file, self.cancel, self.progress, self.size = file, cancel, progress, size
        self.count = 0

    def read(self, amount=-1):
        if self.cancel.is_set():
            raise InterruptedError("GitHub 전송이 취소되었습니다.")
        data = self.file.read(amount)
        self.count += len(data)
        self.progress(f"GitHub 전송 중 · {self.count / 1048576:.1f} / {self.size / 1048576:.1f} MB")
        return data


class GitHubAPI:
    def __init__(self, token, *, opener=None, cancel=None, progress=None):
        self.token = token
        self.opener = opener or build_opener(_NoRedirect())
        self.cancel = cancel or threading.Event()
        self.progress = progress or (lambda message: None)

    def _request(self, method, path, payload=None, *, host="api.github.com", data=None, length=None):
        if self.cancel.is_set():
            raise InterruptedError("GitHub 작업이 취소되었습니다.")
        headers = {"Authorization": "Bearer " + self.token, "Accept": "application/vnd.github+json",
                   "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "FC-Manager-Assistant"}
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False).encode()
            headers["Content-Type"] = "application/json"
        if length is not None:
            headers.update({"Content-Length": str(length), "Content-Type": "application/zip"})
        request = Request("https://" + host + path, data=data, headers=headers, method=method)
        try:
            with self.opener.open(request, timeout=25) as response:
                raw = response.read(1024 * 1024 + 1)
            if len(raw) > 1024 * 1024:
                raise RuntimeError("GitHub 응답의 크기가 너무 큽니다.")
            result = json.loads(raw) if raw else {}
            if not isinstance(result, dict):
                raise ValueError
            return result
        except HTTPError as exc:
            status = exc.code
            exc.close()
            raise GitHubError(status) from None
        except (URLError, OSError) as exc:
            if self.cancel.is_set() or isinstance(exc, InterruptedError):
                raise InterruptedError("GitHub 작업이 취소되었습니다.") from None
            raise RuntimeError("GitHub 연결이 끊겼거나 응답 시간이 초과됐습니다. 다시 시도하세요.") from None
        except (ValueError, UnicodeError):
            raise RuntimeError("GitHub 응답을 읽지 못했습니다.") from None

    def verify_private(self, repository):
        repository = repository_name(repository)
        info = self._request("GET", f"/repos/{repository}")
        if info.get("private") is not True:
            raise ValueError("개인 캡처는 비공개(Private) 저장소로만 전송할 수 있습니다.")
        if (str(info.get("full_name", "")).casefold() != repository.casefold()
                or info.get("archived") or info.get("disabled")
                or info.get("permissions", {}).get("push") is False):
            raise ValueError("수정 가능한 본인의 비공개 저장소를 선택하세요.")
        return info

    @staticmethod
    def _verify_asset(asset, bundle):
        if (asset.get("name") != bundle.path.name or asset.get("state") != "uploaded"
                or asset.get("size") != bundle.path.stat().st_size
                or asset.get("digest") != "sha256:" + bundle.sha256):
            raise RuntimeError("GitHub 첨부파일의 크기·체크섬 검증에 실패했습니다. 원본은 보존됩니다.")

    def upload(self, repository, bundle):
        repository = repository_name(repository)
        info = self.verify_private(repository)
        prefix = f"/repos/{repository}/releases"
        tag = "diagnostics-" + bundle.sha256[:24]
        try:
            release = self._request("GET", prefix + "/tags/" + tag)
        except GitHubError as exc:
            if exc.status != 404:
                raise
            try:
                release = self._request("POST", prefix, {
                    "tag_name": tag, "target_commitish": info.get("default_branch", "main"),
                    "name": f"FC Manager 미분류 자료 · {len(bundle.samples)}건 · {bundle.sha256[:12]}",
                    "body": f"미분류 경기 캡처와 해당 CSV만 포함합니다.\nZIP SHA-256: {bundle.sha256}",
                    "draft": False, "prerelease": True, "make_latest": "false"})
            except GitHubError as retry:
                if retry.status != 422:
                    raise
                release = self._request("GET", prefix + "/tags/" + tag)
        release_id = release.get("id")
        if not isinstance(release_id, int) or isinstance(release_id, bool) or release_id < 1:
            raise RuntimeError("GitHub 전송 보관함을 확인하지 못했습니다.")
        for asset in release.get("assets", []):
            if asset.get("name") == bundle.path.name:
                if (asset.get("state") == "starter" and asset.get("size") == 0
                        and isinstance(asset.get("id"), int) and not isinstance(asset["id"], bool)
                        and asset["id"] > 0):
                    # GitHub documents empty starters after upstream upload failures.
                    # Delete only this deterministic batch's confirmed-empty placeholder.
                    self._request("DELETE", prefix + f"/assets/{asset['id']}")
                    break
                self._verify_asset(asset, bundle)
                return f"https://github.com/{repository}/releases/tag/{tag}"
        # Recheck visibility immediately before transmitting screenshots.
        self.verify_private(repository)
        size = bundle.path.stat().st_size
        with bundle.path.open("rb") as file:
            reader = _UploadReader(file, self.cancel, self.progress, size)
            asset = self._request("POST", prefix + f"/{release_id}/assets?name=" + quote(bundle.path.name),
                                  host="uploads.github.com", data=reader, length=size)
        self._verify_asset(asset, bundle)
        return f"https://github.com/{repository}/releases/tag/{tag}"


class GitHubDiagnostics:
    def __init__(self, data, log, *, protect=protect, unprotect=unprotect, api_factory=GitHubAPI,
                 available=lambda: True):
        self.path = Path(data) / "github-diagnostics.json"
        self.diagnostic = Path(data) / "오류확인용_보내기"
        self.log, self.protect, self.unprotect = log, protect, unprotect
        self.api_factory = api_factory
        self.available = available
        self.repository = DEFAULT_REPOSITORY
        self.token = self.cipher = self.last_url = ""
        self.sent = {}
        self.busy = self.closed = False
        self.cancel = threading.Event()
        self.thread = None
        self.status = "GitHub 저장소와 토큰을 연결하세요."
        if self.path.is_file():
            try:
                if self.path.stat().st_size > 4 * 1024 * 1024:
                    raise ValueError
                data = json.loads(self.path.read_text("utf-8-sig"))
                self.repository = repository_name(data["repository"])
                self.cipher = data["EncryptedToken"]
                self.token = self.unprotect(self.cipher)
                self._validate_token(self.token)
                sent = data.get("sent", {})
                if not isinstance(sent, dict) or any(not isinstance(rows, dict) for rows in sent.values()):
                    raise ValueError
                self.sent = {repo: {name: digest for name, digest in rows.items()
                                    if SAMPLE.fullmatch(name) and isinstance(digest, str) and SHA256.fullmatch(digest)}
                             for repo, rows in sent.items()}
                self.last_url = data.get("last_url", "")
                self.status = "저장된 GitHub 연결 · 전송할 때 비공개 여부를 다시 확인합니다."
            except (OSError, ValueError, TypeError, KeyError):
                self.token = self.cipher = ""
                self.status = "기존 GitHub 설정을 읽지 못했습니다. 다시 연결하세요."

    @staticmethod
    def _validate_token(token):
        if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_]{20,255}", token, re.ASCII):
            raise ValueError("Contents 읽기·쓰기 권한을 가진 GitHub 토큰을 입력하세요.")

    def _store(self, repository, cipher, sent, last_url):
        atomic_text(self.path, json.dumps({"repository": repository, "EncryptedToken": cipher,
                                          "sent": sent, "last_url": last_url}, ensure_ascii=False, indent=2))

    def _start(self, action):
        if self.busy or self.closed:
            raise ValueError("GitHub 작업을 마친 뒤 다시 시도하세요.")
        if not self.available():
            raise ValueError("업데이트 설치를 마친 뒤 GitHub 작업을 시작하세요.")
        self.busy = True
        self.cancel.clear()
        def work():
            try:
                action()
            except Exception as exc:
                self.status = str(exc).replace(self.token, "[인증 정보]") if self.token else str(exc)
                self.status = re.sub(r"(?:github_pat_|gh[pousr]_)[A-Za-z0-9_]+", "[인증 정보]", self.status)
                self.log("GitHub 자료 전송 · " + self.status)
            finally:
                self.busy = False
        self.thread = threading.Thread(target=work, name="FC GitHub diagnostics", daemon=True)
        self.thread.start()

    def _progress(self, message):
        self.status = message

    def configure(self, repository, token):
        repository = repository_name(repository)
        token = token.strip() or self.token
        self._validate_token(token)
        def connect():
            self.status = "GitHub 비공개 저장소 확인 중"
            self.api_factory(token, cancel=self.cancel).verify_private(repository)
            if self.cancel.is_set():
                raise InterruptedError("GitHub 연결 확인이 취소되었습니다.")
            cipher = self.protect(token)
            self._store(repository, cipher, self.sent, self.last_url)
            self.repository, self.token, self.cipher = repository, token, cipher
            self.status = "GitHub 연결 완료 · 미분류 자료를 전송할 수 있습니다."
            self.log("GitHub 비공개 저장소 연결 완료 · " + repository)
        self._start(connect)

    def upload(self):
        self._validate_token(self.token)
        repository, token = self.repository, self.token
        def send():
            self.status = "미분류 자료 ZIP 준비 중 · " + repository
            batch, pending = self._pending_batch(repository)
            client = self.api_factory(token, cancel=self.cancel, progress=self._progress)
            url = client.upload(repository, batch)
            sent = {**self.sent, repository.casefold(): {**self.sent.get(repository.casefold(), {}), **batch.samples}}
            self._store(repository, self.cipher, sent, url)
            self.sent, self.last_url = sent, url
            pending.unlink(missing_ok=True)
            more = f" · 남은 {batch.remaining}건은 다시 눌러 전송하세요" if batch.remaining else ""
            self.status = f"GitHub 전송 완료 · {repository} · {len(batch.samples)}건{more}"
            self.log(self.status + " · " + url)
        self._start(send)

    def _pending_batch(self, repository):
        output = self.diagnostic / "github_uploads"
        if any(_redirected(path) for path in (self.diagnostic, output)):
            raise ValueError("미분류 전송 폴더의 바로가기는 사용할 수 없습니다.")
        identity = hashlib.sha256(repository.casefold().encode()).hexdigest()
        pending = output / f"pending-{identity}.json"
        sent = self.sent.get(repository.casefold(), {})
        if _redirected(pending):
            raise ValueError("기존 전송 대기 목록의 바로가기는 사용할 수 없습니다.")
        if pending.exists():
            try:
                if pending.stat().st_size > 128 * 1024:
                    raise ValueError
                data = json.loads(pending.read_text("utf-8"))
                digest, samples, remaining = data["sha256"], data["samples"], data["remaining"]
                if (data["repository"].casefold() != repository.casefold()
                        or not isinstance(digest, str) or not SHA256.fullmatch(digest)
                        or not isinstance(samples, dict) or not 1 <= len(samples) <= MAX_SAMPLES
                        or any(not SAMPLE.fullmatch(name) or not isinstance(value, str) or not SHA256.fullmatch(value)
                               for name, value in samples.items())
                        or not isinstance(remaining, int) or remaining < 0):
                    raise ValueError
                archive = output / f"FC_Manager_unclassified_{digest}.zip"
                if _redirected(archive) or archive.stat().st_size > MAX_BYTES + 1024 * 1024:
                    raise ValueError
                with archive.open("rb") as file:
                    if hashlib.file_digest(file, "sha256").hexdigest() != digest:
                        raise ValueError
                with ZipFile(archive) as zipped:
                    expected = {"manifest.json", "result_samples/samples.csv", *("result_samples/" + name for name in samples)}
                    if (len(zipped.namelist()) != len(expected) or set(zipped.namelist()) != expected
                            or zipped.getinfo("manifest.json").file_size > 128 * 1024
                            or json.loads(zipped.read("manifest.json"))["samples"] != samples):
                        raise ValueError
                if not all(sent.get(name) == value for name, value in samples.items()):
                    return Bundle(archive, digest, samples, remaining), pending
                pending.unlink()
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                raise ValueError("기존 전송 대기 ZIP을 확인하지 못했습니다. 진단 폴더의 github_uploads 자료를 보존해 확인하세요.") from None
        batch = build_bundle(self.diagnostic, sent)
        # Persist before creating a release: retries keep this cohort even after a new match/update.
        atomic_text(pending, json.dumps({"repository": repository, "sha256": batch.sha256,
                                        "samples": batch.samples, "remaining": batch.remaining}, ensure_ascii=False))
        return batch, pending

    def close(self):
        self.closed = True
        self.cancel.set()
