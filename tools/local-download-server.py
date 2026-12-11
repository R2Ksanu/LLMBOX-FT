#!/usr/bin/env python3
"""
Local download server and release packager for LlmodelBox.
Packages built win-x64 binaries into a clean release directory with SHA-256
checksums and serves a lightweight local download website over HTTP.
"""

from __future__ import annotations

import argparse
import datetime
import functools
import glob
import hashlib
import html
import http.server
import json
import os
import platform
import shutil
import socket
import socketserver
import subprocess
import sys
import threading
import time
import traceback
import zipfile
from pathlib import Path

_LOG_LOCK = threading.Lock()
_LOG_FILE: Path | None = None


def configure_log_file(log_path: Path | None) -> Path | None:
    global _LOG_FILE
    if log_path is None:
        _LOG_FILE = None
        return None
    resolved = log_path.resolve()
    resolved.parent.mkdir(parents=True, exist_ok=True)
    _LOG_FILE = resolved
    return resolved


def write_log(level: str, tag: str, message: str, *, to_stderr: bool = False) -> None:
    ts = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    line = f"[{ts}] [{level}] [{tag}] {message}"
    stream = sys.stderr if to_stderr else sys.stdout
    with _LOG_LOCK:
        stream.write(line + "\n")
        stream.flush()
        if _LOG_FILE is not None:
            try:
                with _LOG_FILE.open("a", encoding="utf-8", errors="replace") as fh:
                    fh.write(line + "\n")
                    fh.flush()
            except OSError:
                pass


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def format_bytes(size: int) -> str:
    units = ["B", "KB", "MB", "GB"]
    value = float(size)
    for unit in units:
        if value < 1024.0 or unit == units[-1]:
            return f"{value:.2f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024.0
    return f"{size} B"


def detect_lan_ip() -> str:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("8.8.8.8", 80))
        return sock.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        sock.close()


def detect_git_executable() -> str | None:
    found = shutil.which("git")
    if found:
        return found
    if os.name == "nt":
        candidates = [
            r"C:\Program Files\Git\cmd\git.exe",
            r"C:\Program Files (x86)\Git\cmd\git.exe",
        ]
        local_app = os.environ.get("LOCALAPPDATA", "")
        if local_app:
            candidates.append(os.path.join(local_app, "Programs", "Git", "cmd", "git.exe"))
            candidates.extend(
                sorted(
                    glob.glob(os.path.join(local_app, "GitHubDesktop", "app-*", "resources", "app", "git", "cmd", "git.exe")),
                    reverse=True,
                )
            )
        for cand in candidates:
            if os.path.isfile(cand):
                return cand
    return None


def detect_git_info(repo_root: Path) -> dict[str, str | bool]:
    git_bin = detect_git_executable()
    info: dict[str, str | bool] = {
        "commit": "local",
        "commit_full": "",
        "commit_time": "",
        "commit_subject": "",
        "branch": "main",
        "dirty": False,
    }
    if not git_bin:
        return info

    def _run_git(*git_args: str) -> str:
        return subprocess.check_output(
            [git_bin, "-C", str(repo_root), *git_args],
            stderr=subprocess.DEVNULL,
            text=True,
        ).strip()

    try:
        short_sha = _run_git("rev-parse", "--short", "HEAD")
        if short_sha:
            info["commit"] = short_sha
        info["commit_full"] = _run_git("rev-parse", "HEAD")
        info["commit_time"] = _run_git("show", "-s", "--format=%cI", "HEAD")
        info["commit_subject"] = _run_git("show", "-s", "--format=%s", "HEAD")
        br = _run_git("rev-parse", "--abbrev-ref", "HEAD")
        if br and br != "HEAD":
            info["branch"] = br
        status = _run_git("status", "--porcelain")
        info["dirty"] = bool(status)
    except Exception:
        pass
    return info


def detect_git_commit(repo_root: Path) -> str:
    return str(detect_git_info(repo_root).get("commit", "local"))


def atomic_copy(src: Path, dst: Path) -> None:
    tmp = dst.with_name(f".{dst.name}.{os.getpid()}.tmp")
    try:
        shutil.copy2(src, tmp)
        os.replace(tmp, dst)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def atomic_write_text(dst: Path, content: str) -> None:
    tmp = dst.with_name(f".{dst.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(content, encoding="utf-8")
        os.replace(tmp, dst)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def prepare_release(
    build_dir: Path,
    release_dir: Path,
    repo_root: Path,
    package_label: str,
    commit: str = "",
    branch: str = "main",
) -> dict:
    exe_source = build_dir / "LlmodelBox.exe"
    if not exe_source.is_file():
        raise FileNotFoundError(f"Expected executable not found: {exe_source}")

    release_dir.mkdir(parents=True, exist_ok=True)

    exe_target = release_dir / "LlmodelBox.exe"
    if exe_source.resolve() != exe_target.resolve():
        atomic_copy(exe_source, exe_target)

    zip_target = release_dir / "LlmodelBox-win-x64.zip"
    zip_tmp = release_dir / f".LlmodelBox-win-x64.{os.getpid()}.zip.tmp"
    try:
        with zipfile.ZipFile(zip_tmp, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for item in sorted(build_dir.rglob("*")):
                if item.is_file() and item.suffix.lower() != ".pdb":
                    rel = item.relative_to(build_dir)
                    zf.write(item, arcname=str(rel).replace("\\", "/"))

            # Include clean runtime catalog & docs if present (never personal settings/chat/logs)
            for extra_name in ("models.json", "README.md"):
                extra = repo_root / extra_name
                if extra.is_file():
                    zf.write(extra, arcname=extra_name)
        os.replace(zip_tmp, zip_target)
    finally:
        if zip_tmp.exists():
            try:
                zip_tmp.unlink()
            except OSError:
                pass

    exe_sha = sha256_file(exe_target)
    zip_sha = sha256_file(zip_target)

    atomic_write_text(
        release_dir / "SHA256SUMS.txt",
        f"{exe_sha}  LlmodelBox.exe\n{zip_sha}  LlmodelBox-win-x64.zip\n",
    )

    git_info = detect_git_info(repo_root)
    resolved_commit = commit.strip() if commit and commit.strip() else str(git_info.get("commit", "local"))
    resolved_branch = branch.strip() if branch and branch.strip() else str(git_info.get("branch", "main"))
    is_single_file = not (build_dir / "LlmodelBox.dll").is_file()
    meta = {
        "package_label": package_label,
        "is_single_file": is_single_file,
        "build_host": f"{platform.system()} ({platform.machine()})",
        "target_rid": "win-x64",
        "branch": resolved_branch,
        "commit": resolved_commit,
        "commit_full": str(git_info.get("commit_full", "")),
        "commit_time": str(git_info.get("commit_time", "")),
        "commit_subject": str(git_info.get("commit_subject", "")),
        "dirty": bool(git_info.get("dirty", False)),
        "built_at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
        "exe_name": exe_target.name,
        "exe_size": exe_target.stat().st_size,
        "exe_size_human": format_bytes(exe_target.stat().st_size),
        "exe_sha256": exe_sha,
        "zip_name": zip_target.name,
        "zip_size": zip_target.stat().st_size,
        "zip_size_human": format_bytes(zip_target.stat().st_size),
        "zip_sha256": zip_sha,
    }
    atomic_write_text(release_dir / "release_meta.json", json.dumps(meta, indent=2) + "\n")
    write_log(
        "INFO",
        "prepare",
        f"Staged {exe_target.name} ({meta['exe_size_human']}, sha256={exe_sha[:12]}) & {zip_target.name} ({meta['zip_size_human']}) commit={resolved_commit} branch={resolved_branch} dirty={meta['dirty']}",
    )
    return meta


def load_release_meta(release_dir: Path, fallback: dict | None = None) -> dict:
    meta_file = release_dir / "release_meta.json"
    if meta_file.is_file():
        try:
            return json.loads(meta_file.read_text(encoding="utf-8"))
        except Exception:
            pass
    if fallback is not None:
        return fallback

    exe_target = release_dir / "LlmodelBox.exe"
    zip_target = release_dir / "LlmodelBox-win-x64.zip"
    if exe_target.is_file() and zip_target.is_file():
        return {
            "package_label": "win-x64 Release",
            "build_host": f"{platform.system()} ({platform.machine()})",
            "target_rid": "win-x64",
            "branch": "main",
            "commit": "local",
            "built_at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
            "exe_name": exe_target.name,
            "exe_size": exe_target.stat().st_size,
            "exe_size_human": format_bytes(exe_target.stat().st_size),
            "exe_sha256": sha256_file(exe_target),
            "zip_name": zip_target.name,
            "zip_size": zip_target.stat().st_size,
            "zip_size_human": format_bytes(zip_target.stat().st_size),
            "zip_sha256": sha256_file(zip_target),
        }
    raise FileNotFoundError(f"No release artifacts found in: {release_dir}")


def render_index_html(meta: dict) -> bytes:
    esc = html.escape
    branch = meta.get("branch", "main")
    commit = meta.get("commit", "local")
    is_single_file = bool(meta.get("is_single_file", True))

    if is_single_file:
        subtitle_html = (
            "Built for Windows (x64) as a self-contained single-file executable. "
            "Download <code>LlmodelBox.exe</code> directly and run it on Windows."
        )
        downloads_html = f"""      <div class="dl-card">
        <div>
          <div class="dl-title">{esc(meta["exe_name"])} (Standalone)</div>
          <div class="dl-info">Size: {esc(meta["exe_size_human"])} | SHA-256: {esc(meta["exe_sha256"][:24])}...</div>
        </div>
        <a class="btn" href="/download/LlmodelBox.exe">Download .exe</a>
      </div>

      <div class="dl-card">
        <div>
          <div class="dl-title">{esc(meta["zip_name"])}</div>
          <div class="dl-info">Size: {esc(meta["zip_size_human"])} | SHA-256: {esc(meta["zip_sha256"][:24])}...</div>
        </div>
        <a class="btn btn-secondary" href="/download/LlmodelBox-win-x64.zip">Download .zip</a>
      </div>"""
    else:
        subtitle_html = (
            "Built in <strong>Framework-Dependent (light)</strong> mode. "
            "Extract <code>LlmodelBox-win-x64.zip</code> before running <code>LlmodelBox.exe</code> "
            "(it requires <code>LlmodelBox.dll</code> and .NET 8 Desktop Runtime). "
            "For a single clickable <code>.exe</code>, build with <code>--package standalone</code>."
        )
        downloads_html = f"""      <div class="dl-card">
        <div>
          <div class="dl-title">{esc(meta["zip_name"])} (Required Bundle)</div>
          <div class="dl-info">Size: {esc(meta["zip_size_human"])} | SHA-256: {esc(meta["zip_sha256"][:24])}...</div>
        </div>
        <a class="btn" href="/download/LlmodelBox-win-x64.zip">Download .zip</a>
      </div>"""

    page = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>LlmodelBox // Local Release Portal</title>
  <style>
    :root {{
      --bg: #0b0e14;
      --card: #121722;
      --border: #232b3b;
      --text: #e6edf3;
      --muted: #8b949e;
      --accent: #3b82f6;
      --accent-hover: #2563eb;
      --surface: #0f141d;
      --mono: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
      --sans: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      min-height: 100vh;
      background: radial-gradient(circle at top, #131b2b 0%, var(--bg) 55%);
      color: var(--text);
      font-family: var(--sans);
      display: flex;
      align-items: center;
      justify-content: center;
      padding: 24px;
    }}
    .wrap {{
      width: 100%;
      max-width: 780px;
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 14px;
      padding: 28px;
      box-shadow: 0 24px 60px rgba(0, 0, 0, 0.45);
    }}
    .badge {{
      display: inline-block;
      font-family: var(--mono);
      font-size: 12px;
      color: #93c5fd;
      background: rgba(59, 130, 246, 0.12);
      border: 1px solid rgba(59, 130, 246, 0.3);
      border-radius: 999px;
      padding: 4px 10px;
      margin-bottom: 12px;
    }}
    h1 {{
      margin: 0 0 8px 0;
      font-size: 26px;
      letter-spacing: -0.02em;
    }}
    .subtitle {{
      margin: 0 0 22px 0;
      color: var(--muted);
      font-size: 14px;
      line-height: 1.5;
    }}
    .meta-grid {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(160px, 1fr));
      gap: 12px;
      margin-bottom: 22px;
    }}
    .meta-box {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 12px 14px;
    }}
    .meta-label {{
      font-size: 11px;
      text-transform: uppercase;
      letter-spacing: 0.06em;
      color: var(--muted);
      margin-bottom: 4px;
    }}
    .meta-value {{
      font-family: var(--mono);
      font-size: 13px;
      color: var(--text);
      word-break: break-word;
    }}
    .downloads {{
      display: grid;
      gap: 12px;
      margin-bottom: 20px;
    }}
    .dl-card {{
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 14px;
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 16px;
    }}
    .dl-title {{
      font-family: var(--mono);
      font-size: 15px;
      font-weight: 600;
      margin-bottom: 4px;
    }}
    .dl-info {{
      font-size: 12px;
      color: var(--muted);
      font-family: var(--mono);
      word-break: break-all;
    }}
    .btn {{
      display: inline-block;
      text-decoration: none;
      font-size: 13px;
      font-weight: 600;
      padding: 10px 16px;
      border-radius: 8px;
      background: var(--accent);
      color: #ffffff;
      white-space: nowrap;
    }}
    .btn:hover {{ background: var(--accent-hover); }}
    .btn-secondary {{
      background: #1f2937;
      border: 1px solid var(--border);
      color: var(--text);
    }}
    .btn-secondary:hover {{ background: #293548; }}
    .footer {{
      display: flex;
      justify-content: space-between;
      flex-wrap: wrap;
      gap: 10px;
      border-top: 1px solid var(--border);
      padding-top: 14px;
      font-size: 12px;
      color: var(--muted);
    }}
    .footer a {{
      color: #93c5fd;
      text-decoration: none;
      font-family: var(--mono);
    }}
    .footer a:hover {{ text-decoration: underline; }}
  </style>
</head>
<body>
  <main class="wrap">
    <div class="badge">LOCAL ARTIFACT SERVER // WIN-X64 // {esc(branch)}@{esc(commit)}</div>
    <h1>LlmodelBox Release Download</h1>
    <p class="subtitle">
      {subtitle_html}
    </p>

    <section class="meta-grid">
      <div class="meta-box">
        <div class="meta-label">Packaging</div>
        <div class="meta-value">{esc(meta["package_label"])}</div>
      </div>
      <div class="meta-box">
        <div class="meta-label">Source Commit</div>
        <div class="meta-value">{esc(branch)} ({esc(commit)})</div>
      </div>
      <div class="meta-box">
        <div class="meta-label">Build Host</div>
        <div class="meta-value">{esc(meta["build_host"])}</div>
      </div>
      <div class="meta-box">
        <div class="meta-label">Built At</div>
        <div class="meta-value">{esc(meta["built_at"])}</div>
      </div>
    </section>

    <section class="downloads">
{downloads_html}
    </section>

    <footer class="footer">
      <span>Press Ctrl+C in the builder terminal to stop this server.</span>
      <span><a href="/download/SHA256SUMS.txt">SHA256SUMS.txt</a> &middot; <a href="/health">/health</a></span>
    </footer>
  </main>
</body>
</html>
"""
    return page.encode("utf-8")


class ReleaseHandler(http.server.BaseHTTPRequestHandler):
    def __init__(self, *args, release_dir: Path, fallback_meta: dict | None, **kwargs):
        self.release_dir = release_dir
        self.fallback_meta = fallback_meta
        super().__init__(*args, **kwargs)

    @staticmethod
    def _now_str() -> str:
        return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

    def log_message(self, format: str, *args) -> None:
        msg = format % args if args else format
        safe_msg = "".join(ch if 32 <= ord(ch) < 127 else "?" for ch in msg)
        write_log("INFO", "http", f"{self.address_string()} - {safe_msg}")

    def log_error(self, format: str, *args) -> None:
        raw = getattr(self, "raw_requestline", b"")
        if raw and (raw[0] in (0x16, 0x15, 0x17) or any(b < 32 and b not in (9, 10, 13) for b in raw[:16])):
            write_log(
                "WARN",
                "http",
                f"{self.address_string()} - Ignored TLS/non-HTTP request (connect via http:// or terminate TLS at proxy)",
            )
            return
        msg = format % args if args else format
        safe_msg = "".join(ch if 32 <= ord(ch) < 127 else "?" for ch in msg)
        write_log("ERROR", "http", f"{self.address_string()} - {safe_msg}", to_stderr=True)

    def log_request(self, code: int | str = "-", size: int | str = "-") -> None:
        req_line = getattr(self, "requestline", "") or ""
        if any(ord(ch) < 32 or ord(ch) >= 127 for ch in req_line):
            return
        self.log_message('"%s" %s %s', req_line, str(code), str(size))

    def _send_no_cache_headers(self, etag: str | None = None) -> None:
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0")
        self.send_header("Pragma", "no-cache")
        self.send_header("Expires", "0")
        if etag:
            self.send_header("ETag", f'"{etag}"')

    def _send_bytes(self, status: int, content_type: str, body: bytes, send_body: bool = True) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self._send_no_cache_headers()
        self.end_headers()
        if send_body:
            self.wfile.write(body)

    def _handle_request(self, send_body: bool) -> None:
        path = self.path.split("?", 1)[0]
        if path in ("/", "/index.html"):
            meta = load_release_meta(self.release_dir, self.fallback_meta)
            self._send_bytes(200, "text/html; charset=utf-8", render_index_html(meta), send_body)
            return

        if path == "/health":
            meta = load_release_meta(self.release_dir, self.fallback_meta)
            body = json.dumps(meta, indent=2).encode("utf-8")
            self._send_bytes(200, "application/json; charset=utf-8", body, send_body)
            return

        allowed_files = {
            "/download/LlmodelBox.exe": ("LlmodelBox.exe", "application/vnd.microsoft.portable-executable"),
            "/download/LlmodelBox-win-x64.zip": ("LlmodelBox-win-x64.zip", "application/zip"),
            "/download/SHA256SUMS.txt": ("SHA256SUMS.txt", "text/plain; charset=utf-8"),
        }

        if path in allowed_files:
            filename, mime = allowed_files[path]
            file_path = self.release_dir / filename
            if not file_path.is_file():
                write_log("WARN", "download", f"404 missing artifact for {self.address_string()}: {file_path}")
                self.send_error(404, "Artifact not found")
                return

            meta = load_release_meta(self.release_dir, self.fallback_meta)
            etag = ""
            if filename == "LlmodelBox.exe":
                etag = str(meta.get("exe_sha256", ""))
            elif filename == "LlmodelBox-win-x64.zip":
                etag = str(meta.get("zip_sha256", ""))

            size = file_path.stat().st_size
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(size))
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
            self._send_no_cache_headers(etag=etag or None)
            self.end_headers()
            if send_body:
                started = time.monotonic()
                sent = 0
                write_log("INFO", "download", f"START {filename} ({size} bytes) -> {self.address_string()}")
                with file_path.open("rb") as fh:
                    while True:
                        chunk = fh.read(1024 * 256)
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        sent += len(chunk)
                elapsed = max(0.001, time.monotonic() - started)
                write_log("INFO", "download", f"COMPLETE {filename} ({sent} bytes in {elapsed:.2f}s) -> {self.address_string()}")
            return

        write_log("WARN", "http", f"404 unhandled path '{path}' from {self.address_string()}")
        self.send_error(404, "Not found")

    def do_GET(self) -> None:
        try:
            self._handle_request(send_body=True)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError) as exc:
            write_log("WARN", "download", f"ABORTED GET {self.path} by {self.address_string()}: {exc}")
        except Exception as exc:
            write_log("ERROR", "http", f"Unhandled exception in GET {self.path}: {exc}\n{traceback.format_exc()}", to_stderr=True)
            try:
                self.send_error(500, "Internal Server Error")
            except OSError:
                pass

    def do_HEAD(self) -> None:
        try:
            self._handle_request(send_body=False)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except Exception as exc:
            write_log("ERROR", "http", f"Unhandled exception in HEAD {self.path}: {exc}\n{traceback.format_exc()}", to_stderr=True)


class ReusableTCPServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    allow_reuse_address = True
    daemon_threads = True


class ReusableDualStackTCPServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    allow_reuse_address = True
    daemon_threads = True
    address_family = socket.AF_INET6

    def server_bind(self) -> None:
        self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
        super().server_bind()


def create_http_server(host: str, port: int, handler_cls) -> socketserver.TCPServer:
    if host in ("0.0.0.0", "::", "") and getattr(socket, "has_ipv6", False):
        try:
            return ReusableDualStackTCPServer(("::", port), handler_cls)
        except OSError:
            pass
    bind_host = host or "0.0.0.0"
    if ":" in bind_host and getattr(socket, "has_ipv6", False):
        return ReusableDualStackTCPServer((bind_host, port), handler_cls)
    return ReusableTCPServer((bind_host, port), handler_cls)


def main() -> int:
    parser = argparse.ArgumentParser(description="Package and serve LlmodelBox release artifacts locally.")
    parser.add_argument("--build-dir", default="", help="Directory containing the built LlmodelBox.exe")
    parser.add_argument("--release-dir", required=True, help="Directory to stage release artifacts")
    parser.add_argument("--repo-root", default=".", help="Repository root directory")
    parser.add_argument("--package-label", default="win-x64 Release", help="Human-readable packaging label")
    parser.add_argument("--commit", default="", help="Git commit hash for display")
    parser.add_argument("--branch", default="main", help="Git branch name for display")
    parser.add_argument("--host", default="0.0.0.0", help="Bind address (default: 0.0.0.0)")
    parser.add_argument("--port", type=int, default=8080, help="HTTP port (default: 8080)")
    parser.add_argument("--prepare-only", action="store_true", help="Only create zip and checksums, do not start server")
    parser.add_argument("--serve-only", action="store_true", help="Serve an existing release directory without repackaging")
    parser.add_argument("--log-file", default="", help="Append structured logs and error traces to this file (default: <repo-root>/log.txt)")
    args = parser.parse_args()

    release_dir = Path(args.release_dir).resolve()
    repo_root = Path(args.repo_root).resolve()
    if args.log_file:
        default_log = Path(args.log_file)
    elif (repo_root / "src").is_dir():
        default_log = repo_root / "log.txt"
    elif release_dir.parent.name.lower() == "dist" and (release_dir.parent.parent / "src").is_dir():
        default_log = release_dir.parent.parent / "log.txt"
    else:
        default_log = release_dir / "log.txt"
    configured_log = configure_log_file(default_log)
    write_log("INFO", "server", f"Invoked local-download-server.py (serve_only={args.serve_only}, prepare_only={args.prepare_only}, port={args.port}, log={configured_log})")

    meta: dict | None = None
    if not args.serve_only:
        if not args.build_dir:
            write_log("ERROR", "prepare", "--build-dir is required unless --serve-only is set", to_stderr=True)
            parser.error("--build-dir is required unless --serve-only is set")
        build_dir = Path(args.build_dir).resolve()
        try:
            meta = prepare_release(
                build_dir=build_dir,
                release_dir=release_dir,
                repo_root=repo_root,
                package_label=args.package_label,
                commit=args.commit,
                branch=args.branch,
            )
        except Exception as exc:
            write_log("ERROR", "prepare", f"Failed preparing release from {build_dir}: {exc}\n{traceback.format_exc()}", to_stderr=True)
            return 1
        print(f"Prepared release in: {release_dir}")
        print(f"  - {meta['exe_name']} ({meta['exe_size_human']}) SHA-256: {meta['exe_sha256']}")
        print(f"  - {meta['zip_name']} ({meta['zip_size_human']}) SHA-256: {meta['zip_sha256']}")

        if args.prepare_only:
            return 0
    else:
        exe_path = release_dir / "LlmodelBox.exe"
        if not exe_path.is_file():
            write_log(
                "ERROR",
                "server",
                f"Staged release executable not found at {exe_path}. Run build.ps1 / build.sh without --serve-only first.",
                to_stderr=True,
            )
            return 1
        try:
            meta = load_release_meta(release_dir)
        except Exception as exc:
            write_log("ERROR", "server", f"Failed reading metadata from {release_dir}: {exc}\n{traceback.format_exc()}", to_stderr=True)
            return 1

    handler_cls = functools.partial(ReleaseHandler, release_dir=release_dir, fallback_meta=meta)
    lan_ip = detect_lan_ip()
    try:
        httpd = create_http_server(args.host, args.port, handler_cls)
    except OSError as exc:
        write_log(
            "ERROR",
            "server",
            f"Failed to bind HTTP download server on {args.host}:{args.port}: {exc} (check if another process uses port {args.port})",
            to_stderr=True,
        )
        return 1

    with httpd:
        write_log(
            "INFO",
            "server",
            f"Listening on {args.host}:{args.port} serving {release_dir} (commit={meta.get('commit','?')}, branch={meta.get('branch','?')}, built_at={meta.get('built_at','?')}, exe_sha256={str(meta.get('exe_sha256',''))[:12]})",
        )
        print("")
        print("Local Download Website is running:")
        print(f"  Local:   http://localhost:{args.port}/")
        print(f"  IPv4:    http://127.0.0.1:{args.port}/")
        if lan_ip != "127.0.0.1":
            print(f"  Network: http://{lan_ip}:{args.port}/")
        codespace_name = os.environ.get("CODESPACE_NAME", "").strip()
        if codespace_name:
            cs_domain = os.environ.get("GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN", "app.github.dev").strip() or "app.github.dev"
            print(f"  Codespaces: https://{codespace_name}-{args.port}.{cs_domain}/")
            print(f"  Note: If *.{cs_domain} returns HTTP 404, set port {args.port} Visibility to Public in the Ports tab (or run: gh codespace ports visibility {args.port}:public -c {codespace_name}).")
        print(f"  Log file: {configured_log}")
        print("Press Ctrl+C to stop.")
        print("")
        sys.stdout.flush()
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            write_log("INFO", "server", "Server stopped by KeyboardInterrupt.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
