"""Isolated iPhone media transfer transports for CN PlayHub.

VLC is a phone-hosted HTTP multipart receiver. nPlayer is served through a
read-only LAN WebDAV endpoint so nPlayer can download files/folders itself.
No ADB or Android transfer code is used here.
"""
from __future__ import annotations

import email.utils
import http.client
import html
import http.server
import ipaddress
import json
import mimetypes
import os
import posixpath
import secrets
import socket
import threading
import time
import urllib.parse
import xml.etree.ElementTree as ET
from pathlib import Path, PurePosixPath

import psutil
from PySide6.QtCore import QObject, Signal


_CHUNK_SIZE = 128 * 1024
_MAX_PROPFIND_BODY = 64 * 1024
_MAX_PROPFIND_ITEMS = 2500


class IPhoneTransferError(RuntimeError):
    """A safe, user-displayable iPhone transfer error."""


class IPhoneTransferCancelled(IPhoneTransferError):
    """The user cancelled the active iPhone transfer."""


def _private_ipv4_network():
    """Return the selected private IPv4 address and its real interface network."""
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.connect(("192.0.2.1", 9))
        address = probe.getsockname()[0]
    except OSError as exc:
        raise IPhoneTransferError(
            "تعذر تحديد عنوان الشبكة المحلية لهذا الكمبيوتر."
        ) from exc
    finally:
        probe.close()

    ip = ipaddress.ip_address(address)
    if not isinstance(ip, ipaddress.IPv4Address) or not ip.is_private:
        raise IPhoneTransferError(
            "لم يتم العثور على عنوان IPv4 خاص صالح للشبكة المحلية."
        )

    for interface_addresses in psutil.net_if_addrs().values():
        for item in interface_addresses:
            if item.family != socket.AF_INET or item.address != address:
                continue
            if not item.netmask:
                continue
            try:
                network = ipaddress.ip_network(
                    f"{address}/{item.netmask}", strict=False
                )
            except ValueError:
                continue
            return address, network

    raise IPhoneTransferError(
        "تعذر تحديد قناع الشبكة للعنوان المحلي؛ أوقفت مشاركة WebDAV بدل فتحها على شبكة غير محددة."
    )


def _validate_vlc_url(raw_url):
    """Accept only an explicit private-LAN HTTP address from the VLC screen."""
    value = str(raw_url or "").strip()
    try:
        parsed = urllib.parse.urlsplit(value)
        if parsed.scheme.lower() != "http":
            raise ValueError("scheme")
        if not parsed.hostname or parsed.username or parsed.password:
            raise ValueError("host")
        if parsed.query or parsed.fragment:
            raise ValueError("query")
        host_ip = ipaddress.ip_address(parsed.hostname)
        if not isinstance(host_ip, ipaddress.IPv4Address):
            raise ValueError("ipv4")
        if not host_ip.is_private or host_ip.is_loopback or host_ip.is_link_local:
            raise ValueError("private")
        _, local_network = _private_ipv4_network()
        if host_ip not in local_network:
            raise ValueError("subnet")
        port = parsed.port or 80
        if not 1 <= port <= 65535:
            raise ValueError("port")
        path = parsed.path.rstrip("/")
        if any(part in (".", "..") for part in path.split("/")):
            raise ValueError("path")
        return parsed, port, path
    except (ValueError, TypeError) as exc:
        raise IPhoneTransferError(
            "أدخل عنوان HTTP الظاهر داخل VLC على الشبكة المحلية نفسها، مثل http://192.168.1.20:8080. لا تستخدم عنوانًا عامًا أو رابط HTTPS."
        ) from exc


def _safe_relative_path(value):
    text = str(value or "").replace("\\", "/")
    path = PurePosixPath(text)
    if (
        not text
        or path.is_absolute()
        or any(part in ("", ".", "..") for part in path.parts)
        or any("\x00" in part or ":" in part for part in path.parts)
    ):
        raise IPhoneTransferError("اسم أحد الملفات يحتوي على مسار غير آمن.")
    return "/".join(path.parts)


def build_vlc_upload_manifest(selected_paths):
    """Expand selected files/folders into VLC multipart parts with relative names."""
    if isinstance(selected_paths, (str, bytes, os.PathLike)):
        selected_paths = [selected_paths]

    manifest = []
    for raw in selected_paths or []:
        source = Path(str(raw)).expanduser()
        try:
            source = source.resolve(strict=True)
        except OSError as exc:
            raise IPhoneTransferError(f"المصدر غير موجود أو غير قابل للقراءة: {raw}") from exc

        if source.is_symlink():
            raise IPhoneTransferError("لا يُسمح بإرسال رابط رمزي بدل الملف الأصلي.")

        if source.is_file():
            manifest.append((source, _safe_relative_path(source.name)))
            continue

        if not source.is_dir():
            raise IPhoneTransferError(f"المصدر ليس ملفًا أو مجلدًا: {source}")

        root_name = _safe_relative_path(source.name)
        for current, directory_names, file_names in os.walk(
            source, topdown=True, followlinks=False
        ):
            current_path = Path(current)
            safe_directories = []
            for directory_name in directory_names:
                child = current_path / directory_name
                if child.is_symlink():
                    continue
                safe_directories.append(directory_name)
            directory_names[:] = safe_directories

            for file_name in file_names:
                file_path = current_path / file_name
                if file_path.is_symlink() or not file_path.is_file():
                    continue
                relative = file_path.relative_to(source).as_posix()
                archive_name = _safe_relative_path(f"{root_name}/{relative}")
                manifest.append((file_path.resolve(strict=True), archive_name))

    if not manifest:
        raise IPhoneTransferError("المصدر المحدد لا يحتوي على ملفات قابلة للإرسال.")

    # Avoid duplicate relative names when multiple selections contain equal basenames.
    used = set()
    unique_manifest = []
    for path, name in manifest:
        candidate = name
        if candidate.casefold() in used:
            relative = PurePosixPath(name)
            suffix = 2
            while True:
                if relative.suffix:
                    renamed = (
                        relative.with_name(
                            f"{relative.stem}-{suffix}{relative.suffix}"
                        ).as_posix()
                    )
                else:
                    renamed = relative.with_name(
                        f"{relative.name}-{suffix}"
                    ).as_posix()
                if renamed.casefold() not in used:
                    candidate = renamed
                    break
                suffix += 1
        used.add(candidate.casefold())
        unique_manifest.append((path, candidate))

    return unique_manifest


def _multipart_part_header(boundary, filename):
    safe_name = _safe_relative_path(filename)
    # VLC's official iOS multipart parser reads the UTF-8 filename parameter
    # and recreates the relative directory hierarchy in its Documents folder.
    header_name = safe_name.replace('"', "_").replace("\r", "_").replace("\n", "_")
    return (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="files[]"; filename="{header_name}"\r\n'
        f"Content-Type: {mimetypes.guess_type(safe_name)[0] or 'application/octet-stream'}\r\n"
        "\r\n"
    ).encode("utf-8")


class _WebDAVShare:
    """Immutable view of selected files, confined to the requested selection."""

    def __init__(self, selected_paths):
        raw_paths = [Path(str(item)).expanduser() for item in (selected_paths or [])]
        if not raw_paths:
            raise IPhoneTransferError("اختر مجلدًا أو ملفًا أولاً.")

        resolved = []
        for path in raw_paths:
            if path.is_symlink():
                raise IPhoneTransferError("لا يُسمح بمشاركة رابط رمزي.")
            try:
                path = path.resolve(strict=True)
            except OSError as exc:
                raise IPhoneTransferError(f"تعذر قراءة المصدر: {path}") from exc
            if not (path.is_file() or path.is_dir()):
                raise IPhoneTransferError("المصدر المحدد ليس ملفًا أو مجلدًا.")
            resolved.append(path)

        self.root_path = None
        self.file_map = {}
        self.directories = {""}

        if len(resolved) == 1 and resolved[0].is_dir():
            self.root_path = resolved[0]
            return

        if any(path.is_dir() for path in resolved):
            raise IPhoneTransferError(
                "لـ nPlayer اختر مجلدًا واحدًا، أو اختر ملفات من مجلد واحد فقط."
            )

        parent = resolved[0].parent
        if any(path.parent != parent for path in resolved):
            raise IPhoneTransferError(
                "ملفات nPlayer المتعددة يجب أن تكون من المجلد نفسه؛ اختر المجلد كاملًا للحفاظ على البنية."
            )

        for path in resolved:
            relative = _safe_relative_path(path.name)
            self.file_map[relative] = path

    def resolve(self, relative):
        relative = _safe_relative_path(relative) if relative else ""
        if self.root_path is None:
            if relative == "":
                return "directory", None
            path = self.file_map.get(relative)
            if path is not None:
                return "file", path
            if relative in self.directories:
                return "directory", None
            raise FileNotFoundError(relative)

        unresolved = self.root_path / Path(*PurePosixPath(relative).parts)
        if unresolved.is_symlink():
            raise FileNotFoundError(relative)
        candidate = unresolved.resolve()
        try:
            candidate.relative_to(self.root_path)
        except ValueError as exc:
            raise FileNotFoundError(relative) from exc

        if candidate == self.root_path:
            return "directory", candidate
        if candidate.is_symlink():
            raise FileNotFoundError(relative)
        if candidate.is_file():
            return "file", candidate
        if candidate.is_dir():
            return "directory", candidate
        raise FileNotFoundError(relative)

    def children(self, relative):
        kind, path = self.resolve(relative)
        if kind != "directory":
            return []

        if self.root_path is None:
            prefix = relative + "/" if relative else ""
            names = set()
            for name in self.file_map:
                if not name.startswith(prefix):
                    continue
                tail = name[len(prefix):]
                if "/" in tail:
                    names.add(tail.split("/", 1)[0] + "/")
                else:
                    names.add(tail)
            return sorted(names, key=str.casefold)

        result = []
        try:
            with os.scandir(path) as entries:
                for entry in entries:
                    if entry.is_symlink():
                        continue
                    if not (entry.is_file(follow_symlinks=False) or entry.is_dir(follow_symlinks=False)):
                        continue
                    result.append(entry.name + ("/" if entry.is_dir(follow_symlinks=False) else ""))
        except OSError:
            return []
        return sorted(result, key=str.casefold)

    def stat(self, relative):
        kind, path = self.resolve(relative)
        if kind == "directory":
            if path is None:
                return kind, 0, time.time(), ""
            stat = path.stat()
            return kind, 0, stat.st_mtime, str(path)
        stat = path.stat()
        return kind, stat.st_size, stat.st_mtime, str(path)


class IPhoneTransferService(QObject):
    """Separate iPhone transport service; does not use ADB or Android engines."""

    stateChanged = Signal(dict)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._lock = threading.RLock()
        self._cancel_event = threading.Event()
        self._worker = None
        self._server = None
        self._server_thread = None
        self._share_url = ""
        self._state = {
            "status": "idle",
            "message": "اختر VLC أو nPlayer لبدء نقل iPhone.",
            "selected_count": 0,
            "selected_summary": "لم يتم اختيار ملفات",
            "url": "",
            "percent": 0,
            "sent_bytes": 0,
            "total_bytes": 0,
            "target": "",
        }
        self._share_bytes_sent = 0
        self._share_lock = threading.Lock()

    def state(self):
        with self._lock:
            return dict(self._state)

    @property
    def share_url(self):
        with self._lock:
            return self._share_url

    def set_selection(self, paths):
        values = [str(Path(item)) for item in (paths or [])]
        with self._lock:
            state = dict(self._state)
            state["selected_count"] = len(values)
            if not values:
                state["selected_summary"] = "لم يتم اختيار ملفات"
            elif len(values) == 1:
                state["selected_summary"] = Path(values[0]).name
            else:
                state["selected_summary"] = f"{len(values)} ملفات/مجلدات محددة"
            state["message"] = "تم تحديث اختيار الملفات."
            self._state = state
        self.stateChanged.emit(dict(state))
        return state

    def _emit_state(self, **updates):
        with self._lock:
            state = dict(self._state)
            state.update(updates)
            self._state = state
        self.stateChanged.emit(dict(state))
        return state

    def _ensure_idle(self):
        with self._lock:
            if self._worker is not None and self._worker.is_alive():
                raise IPhoneTransferError("هناك عملية iPhone قيد التنفيذ بالفعل.")
            if self._server is not None:
                raise IPhoneTransferError(
                    "أوقف مشاركة nPlayer الحالية قبل بدء عملية أخرى."
                )

    def start_vlc_upload(self, receiver_url, selected_paths, passcode=""):
        self._ensure_idle()
        parsed, port, base_path = _validate_vlc_url(receiver_url)
        manifest = build_vlc_upload_manifest(selected_paths)
        total_bytes = sum(path.stat().st_size for path, _ in manifest)

        self._cancel_event.clear()
        self._emit_state(
            status="starting",
            target="VLC",
            message=f"الاتصال بخادم VLC؛ {len(manifest)} ملفًا، {total_bytes} بايت.",
            percent=0,
            sent_bytes=0,
            total_bytes=total_bytes,
            url=parsed.geturl(),
        )

        worker = threading.Thread(
            target=self._vlc_upload_worker,
            args=(parsed, port, base_path, manifest, str(passcode or "").strip(), total_bytes),
            name="CN-PlayHub-iPhone-VLC",
            daemon=True,
        )
        with self._lock:
            self._worker = worker
        worker.start()
        return self.state()

    def _vlc_upload_worker(self, parsed, port, base_path, manifest, passcode, total_bytes):
        sent = 0
        started = time.monotonic()
        try:
            # VLC keeps its Wi-Fi Sharing listener open while the app is active.
            # Authenticate once from the same PC address before starting uploads.
            probe = http.client.HTTPConnection(parsed.hostname, port, timeout=45)
            try:
                probe_path = (base_path or "") + "/"
                if passcode:
                    auth_query = urllib.parse.urlencode({"code": passcode})
                    auth_path = "/public/auth.html?" + auth_query
                    probe.request(
                        "GET", auth_path,
                        headers={"Accept": "application/json", "Connection": "close"},
                    )
                    auth_response = probe.getresponse()
                    auth_body = auth_response.read()
                    if auth_response.status != 200:
                        raise IPhoneTransferError(
                            f"رفض VLC التحقق من كلمة المرور (HTTP {auth_response.status})."
                        )
                    try:
                        auth_result = json.loads(auth_body.decode("utf-8", errors="replace"))
                    except (ValueError, UnicodeDecodeError) as exc:
                        raise IPhoneTransferError(
                            "لم يُرجع VLC نتيجة تحقق مفهومة لكلمة المرور."
                        ) from exc
                    if auth_result.get("result") != "ok":
                        raise IPhoneTransferError(
                            "كلمة مرور Wi-Fi في VLC غير صحيحة أو تم حظر المحاولة."
                        )
                else:
                    probe.request(
                        "GET", probe_path,
                        headers={"Accept": "text/html", "Connection": "close"},
                    )
                    probe_response = probe.getresponse()
                    probe_response.read()
                    if probe_response.status == 401:
                        raise IPhoneTransferError(
                            "VLC محمي بكلمة مرور Wi-Fi. أدخل رمز VLC في خانة كلمة المرور ثم أعد الإرسال."
                        )
                    if probe_response.status >= 500:
                        raise IPhoneTransferError(
                            f"خادم VLC غير جاهز (HTTP {probe_response.status})."
                        )
            finally:
                probe.close()

            upload_path = (base_path or "") + "/upload.json"
            if not upload_path.startswith("/"):
                upload_path = "/" + upload_path

            # VLC's own uploader uses one HTTP request per selected file.
            # Its iOS handler finalizes/moves the current file when that request
            # ends, so never put an entire folder into one multi-part request.
            for path, archive_name in manifest:
                if self._cancel_event.is_set():
                    raise IPhoneTransferCancelled("ألغى المستخدم نقل VLC.")

                boundary = "----CNPlayHub" + secrets.token_hex(18)
                part_header = _multipart_part_header(boundary, archive_name)
                closing = f"\r\n--{boundary}--\r\n".encode("ascii")
                expected_size = path.stat().st_size
                content_length = len(part_header) + expected_size + len(closing)

                connection = http.client.HTTPConnection(
                    parsed.hostname, port, timeout=45
                )
                try:
                    connection.putrequest("POST", upload_path)
                    connection.putheader(
                        "Content-Type", f"multipart/form-data; boundary={boundary}"
                    )
                    connection.putheader("Content-Length", str(content_length))
                    connection.putheader("Accept", "application/json")
                    connection.putheader("Connection", "close")
                    connection.endheaders()
                    connection.send(part_header)

                    with path.open("rb") as source:
                        remaining_in_file = expected_size
                        while remaining_in_file > 0:
                            if self._cancel_event.is_set():
                                raise IPhoneTransferCancelled("ألغى المستخدم نقل VLC.")
                            chunk = source.read(min(_CHUNK_SIZE, remaining_in_file))
                            if not chunk:
                                raise IPhoneTransferError(
                                    f"تغير حجم الملف أثناء النقل: {path.name}. أُوقف الإرسال لحماية بقية الملفات."
                                )
                            connection.send(chunk)
                            remaining_in_file -= len(chunk)
                            sent += len(chunk)
                            elapsed = max(time.monotonic() - started, 0.001)
                            speed = sent / elapsed
                            remaining = max(0, total_bytes - sent)
                            eta = int(remaining / speed) if speed > 0 else 0
                            percent = int(min(100, sent * 100 / max(total_bytes, 1)))
                            self._emit_state(
                                status="sending",
                                message=f"يرسل VLC: {archive_name}",
                                percent=percent,
                                sent_bytes=sent,
                                total_bytes=total_bytes,
                                speed=self._format_size(speed) + "/s",
                                eta=self._format_eta(eta),
                            )
                        if source.read(1):
                            raise IPhoneTransferError(
                                f"زاد حجم الملف أثناء النقل: {path.name}. أُوقف الإرسال."
                            )

                    if self._cancel_event.is_set():
                        raise IPhoneTransferCancelled("ألغى المستخدم نقل VLC.")
                    connection.send(closing)
                    response = connection.getresponse()
                    response_body = response.read(64 * 1024)
                    if response.status < 200 or response.status >= 300:
                        detail = response_body.decode("utf-8", errors="replace").strip()
                        raise IPhoneTransferError(
                            f"رفض VLC استقبال الملف {archive_name} (HTTP {response.status}). {detail[:240]}"
                        )
                finally:
                    connection.close()

            self._emit_state(
                status="completed",
                message=f"اكتمل إرسال {len(manifest)} ملفًا إلى مكتبة VLC.",
                percent=100,
                sent_bytes=total_bytes,
                total_bytes=total_bytes,
                speed="",
                eta="00:00",
            )
        except IPhoneTransferCancelled as exc:
            self._emit_state(
                status="cancelled",
                message=str(exc),
                percent=int(min(99, sent * 100 / max(total_bytes, 1))),
                sent_bytes=sent,
                total_bytes=total_bytes,
            )
        except Exception as exc:
            self._emit_state(
                status="error",
                message=str(exc) or type(exc).__name__,
                sent_bytes=sent,
                total_bytes=total_bytes,
            )
        finally:
            with self._lock:
                if self._worker is threading.current_thread():
                    self._worker = None

    def start_nplayer_share(self, selected_paths):
        self._ensure_idle()
        self._cancel_event.clear()
        share = _WebDAVShare(selected_paths)
        local_ip, local_network = _private_ipv4_network()
        token = secrets.token_urlsafe(28)

        service = self

        class WebDAVHTTPServer(http.server.ThreadingHTTPServer):
            allow_reuse_address = True
            daemon_threads = True
            block_on_close = False

        class WebDAVHandler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            server_version = "CNPlayHub-WebDAV/1.0"

            def log_message(self, format_string, *args):
                return

            def _send_empty(self, status, headers=None):
                self.send_response(status)
                for name, value in (headers or {}).items():
                    self.send_header(name, value)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def _client_allowed(self):
                try:
                    client_ip = ipaddress.ip_address(self.client_address[0])
                    return client_ip in local_network
                except ValueError:
                    return False

            def _relative_path(self):
                parsed_path = urllib.parse.urlsplit(self.path).path
                prefix = "/" + token
                if parsed_path != prefix and not parsed_path.startswith(prefix + "/"):
                    raise FileNotFoundError("invalid token")
                relative_encoded = parsed_path[len(prefix):].lstrip("/")
                relative = urllib.parse.unquote(relative_encoded)
                if "\\" in relative or "\x00" in relative:
                    raise FileNotFoundError("invalid path")
                components = PurePosixPath(relative).parts if relative else ()
                if any(part in (".", "..") for part in components):
                    raise FileNotFoundError("invalid path")
                return "/".join(components)

            def _resource_href(self, relative, kind):
                base = "/" + token + "/"
                if relative:
                    base += urllib.parse.quote(relative, safe="/")
                if kind == "directory" and not base.endswith("/"):
                    base += "/"
                return base

            def do_OPTIONS(self):
                if not self._client_allowed():
                    return self._send_empty(403)
                try:
                    self._relative_path()
                except FileNotFoundError:
                    return self._send_empty(404)
                self._send_empty(200, {
                    "Allow": "OPTIONS, GET, HEAD, PROPFIND",
                    "DAV": "1",
                    "MS-Author-Via": "DAV",
                })

            def do_PROPFIND(self):
                if not self._client_allowed():
                    return self._send_empty(403)
                try:
                    relative = self._relative_path()
                except FileNotFoundError:
                    return self._send_empty(404)

                try:
                    length = int(self.headers.get("Content-Length", "0") or "0")
                except ValueError:
                    return self._send_empty(400)
                if length < 0 or length > _MAX_PROPFIND_BODY:
                    return self._send_empty(413)
                if length:
                    self.rfile.read(length)

                depth = str(self.headers.get("Depth", "1")).strip().lower()
                if depth not in ("0", "1", "infinity"):
                    return self._send_empty(400)
                try:
                    kind, size, modified, _ = share.stat(relative)
                    entries = [(relative, kind, size, modified)]
                    if kind == "directory" and depth != "0":
                        names = share.children(relative)
                        for name in names:
                            child_relative = posixpath.join(relative, name.rstrip("/"))
                            child_kind, child_size, child_modified, _ = share.stat(child_relative)
                            entries.append((
                                child_relative, child_kind, child_size, child_modified
                            ))
                        if depth == "infinity":
                            cursor = 0
                            while cursor < len(entries) and len(entries) < _MAX_PROPFIND_ITEMS:
                                parent_rel, parent_kind, _, _ = entries[cursor]
                                cursor += 1
                                if parent_kind != "directory":
                                    continue
                                for child_name in share.children(parent_rel):
                                    child_rel = posixpath.join(parent_rel, child_name.rstrip("/"))
                                    if any(item[0] == child_rel for item in entries):
                                        continue
                                    child_kind, child_size, child_modified, _ = share.stat(child_rel)
                                    entries.append((child_rel, child_kind, child_size, child_modified))
                                    if len(entries) >= _MAX_PROPFIND_ITEMS:
                                        break
                    entries = entries[:_MAX_PROPFIND_ITEMS]
                except (FileNotFoundError, OSError):
                    return self._send_empty(404)

                ET.register_namespace("D", "DAV:")
                multistatus = ET.Element("{DAV:}multistatus")
                for item_path, item_kind, item_size, item_modified in entries:
                    response = ET.SubElement(multistatus, "{DAV:}response")
                    ET.SubElement(
                        response, "{DAV:}href"
                    ).text = self._resource_href(item_path, item_kind)
                    propstat = ET.SubElement(response, "{DAV:}propstat")
                    prop = ET.SubElement(propstat, "{DAV:}prop")
                    resource_type = ET.SubElement(prop, "{DAV:}resourcetype")
                    if item_kind == "directory":
                        ET.SubElement(resource_type, "{DAV:}collection")
                    else:
                        ET.SubElement(prop, "{DAV:}getcontentlength").text = str(item_size)
                        ET.SubElement(prop, "{DAV:}getcontenttype").text = (
                            mimetypes.guess_type(item_path)[0] or "application/octet-stream"
                        )
                    ET.SubElement(prop, "{DAV:}getlastmodified").text = (
                        email.utils.formatdate(item_modified, usegmt=True)
                    )
                    ET.SubElement(prop, "{DAV:}displayname").text = (
                        PurePosixPath(item_path).name if item_path else "CN PlayHub"
                    )
                    ET.SubElement(prop, "{DAV:}supportedlock")
                    ET.SubElement(propstat, "{DAV:}status").text = "HTTP/1.1 200 OK"

                body = ET.tostring(
                    multistatus, encoding="utf-8", xml_declaration=True
                )
                self.send_response(207, "Multi-Status")
                self.send_header("Content-Type", "application/xml; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("DAV", "1")
                self.end_headers()
                self.wfile.write(body)

            def _serve_file(self, send_body):
                if not self._client_allowed():
                    return self._send_empty(403)
                try:
                    relative = self._relative_path()
                    kind, _, _, path_string = share.stat(relative)
                except (FileNotFoundError, OSError):
                    return self._send_empty(404)
                if kind != "file" or not path_string:
                    return self._send_empty(403)

                path = Path(path_string)
                try:
                    file_size = path.stat().st_size
                    modified = path.stat().st_mtime
                except OSError:
                    return self._send_empty(404)

                start = 0
                end = max(0, file_size - 1)
                range_header = self.headers.get("Range", "")
                if range_header:
                    if not range_header.startswith("bytes=") or "," in range_header:
                        return self._send_empty(416, {"Content-Range": f"bytes */{file_size}"})
                    value = range_header[6:].strip()
                    try:
                        first, last = value.split("-", 1)
                        if first:
                            start = int(first)
                            end = int(last) if last else end
                        else:
                            suffix = int(last)
                            if suffix <= 0:
                                raise ValueError()
                            start = max(0, file_size - suffix)
                        if start < 0 or end < start or start >= file_size:
                            raise ValueError()
                        end = min(end, file_size - 1)
                    except (ValueError, TypeError):
                        return self._send_empty(416, {"Content-Range": f"bytes */{file_size}"})

                content_length = 0 if file_size == 0 else end - start + 1
                status = 206 if range_header else 200
                self.send_response(status)
                self.send_header("Content-Type", mimetypes.guess_type(path.name)[0] or "application/octet-stream")
                self.send_header("Content-Length", str(content_length))
                self.send_header("Last-Modified", email.utils.formatdate(modified, usegmt=True))
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Connection", "close")
                if range_header:
                    self.send_header(
                        "Content-Range", f"bytes {start}-{end}/{file_size}"
                    )
                self.end_headers()

                if not send_body or content_length == 0:
                    return

                remaining = content_length
                try:
                    with path.open("rb") as source:
                        source.seek(start)
                        while remaining > 0:
                            if service._cancel_event.is_set():
                                self.close_connection = True
                                return
                            chunk = source.read(min(_CHUNK_SIZE, remaining))
                            if not chunk:
                                break
                            self.wfile.write(chunk)
                            remaining -= len(chunk)
                            service._share_progress(len(chunk))
                except (BrokenPipeError, ConnectionResetError, OSError):
                    return

            def do_GET(self):
                self._serve_file(True)

            def do_HEAD(self):
                self._serve_file(False)

            def do_PUT(self):
                self._send_empty(405, {"Allow": "OPTIONS, GET, HEAD, PROPFIND"})

            def do_MKCOL(self):
                self._send_empty(405, {"Allow": "OPTIONS, GET, HEAD, PROPFIND"})

            def do_DELETE(self):
                self._send_empty(405, {"Allow": "OPTIONS, GET, HEAD, PROPFIND"})

        server = WebDAVHTTPServer((local_ip, 0), WebDAVHandler)
        server.timeout = 0.5
        port = int(server.server_address[1])
        share_url = f"http://{local_ip}:{port}/{token}/"

        with self._lock:
            self._server = server
            self._server_thread = threading.Thread(
                target=server.serve_forever,
                kwargs={"poll_interval": 0.25},
                name="CN-PlayHub-iPhone-nPlayer-WebDAV",
                daemon=True,
            )
            self._share_url = share_url
            self._share_bytes_sent = 0
            self._state.update({
                "status": "share_ready",
                "target": "nPlayer",
                "url": share_url,
                "percent": 0,
                "sent_bytes": 0,
                "total_bytes": 0,
                "message": (
                    "خادم WebDAV المحلي جاهز. في nPlayer افتح Network ثم + ثم WebDAV، "
                    "وأضف العنوان. افتح المجلد واضغط مطولًا على الملف أو المجلد ثم Download."
                ),
            })
            self._server_thread.start()
            state = dict(self._state)
        self.stateChanged.emit(state)
        return state

    def _share_progress(self, amount):
        with self._share_lock:
            self._share_bytes_sent += max(0, int(amount))
            sent = self._share_bytes_sent
        self._emit_state(
            status="serving",
            message="nPlayer ينزّل الملفات من الكمبيوتر.",
            sent_bytes=sent,
            percent=-1,
        )

    def report_error(self, message):
        return self._emit_state(
            status="error",
            target="",
            message=str(message or "تعذر بدء نقل iPhone."),
        )

    def stop(self):
        self._cancel_event.set()
        with self._lock:
            server = self._server
            self._server = None
            self._server_thread = None
            self._share_url = ""
        if server is not None:
            try:
                server.shutdown()
                server.server_close()
            except (OSError, RuntimeError):
                pass
        self._emit_state(
            status="stopped",
            target="",
            url="",
            message="تم إيقاف اتصال iPhone ومشاركة WebDAV.",
        )

    @staticmethod
    def _format_size(value):
        amount = max(0.0, float(value or 0))
        units = ("B", "KB", "MB", "GB", "TB")
        for unit in units:
            if amount < 1024 or unit == units[-1]:
                return f"{amount:.1f} {unit}"
            amount /= 1024
        return f"{amount:.1f} TB"

    @staticmethod
    def _format_eta(seconds):
        seconds = max(0, int(seconds or 0))
        hours, remainder = divmod(seconds, 3600)
        minutes, seconds = divmod(remainder, 60)
        if hours:
            return f"{hours:02d}:{minutes:02d}:{seconds:02d}"
        return f"{minutes:02d}:{seconds:02d}"
