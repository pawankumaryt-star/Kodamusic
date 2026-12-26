#!/usr/bin/env python3
"""PN STREAM APK download page, served in the Base44 preview.

The Android app has no web UI of its own, so this stdlib-only server exists for
one job: put the project's APK behind a direct download link inside the preview,
and show which build is being handed out.

Where the APK comes from, first match wins:

  1. ``APK_FILE`` - an explicit path.
  2. The newest ``*.apk`` in ``/apk`` (named volume) or ``preview/apk/`` (drop
     zone in the repo).
  3. The newest APK asset of the latest GitHub release for ``GITHUB_REPO``,
     fetched once in the background and cached in ``/apk``.

Having no APK is a supported state: the page says so and shows how to publish
one. Nothing here builds the app - packaging belongs to CI, see RELEASING.md.
"""

import hashlib
import json
import os
import re
import shutil
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from string import Template

PORT = int(os.environ.get("PORT", "3000"))
GRADLE = Path(os.environ.get("APP_GRADLE", "/src/app/build.gradle.kts"))
GITHUB_REPO = os.environ.get("GITHUB_REPO", "PawanKumar0p/PN-STREAM")
PUBLIC_SUFFIX = os.environ.get("PUBLIC_HOST_SUFFIX", "").strip()

APK_DIRS = [Path("/apk"), Path("/srv/apk")]
API_TIMEOUT = 10
DOWNLOAD_TIMEOUT = 60

_state = {"attempt": 0.0, "note": "", "busy": False, "release": ""}
_lock = threading.Lock()


# --------------------------------------------------------------------------- #
# Build metadata
# --------------------------------------------------------------------------- #
def read_version():
    version, code = "5.0", ""
    try:
        text = GRADLE.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return version, code
    found = re.search(r'versionName\s*=\s*"([^"]+)"', text)
    if found:
        version = found.group(1)
    found = re.search(r"versionCode\s*=\s*(\d+)", text)
    if found:
        code = found.group(1)
    return version, code


def human_size(size):
    if size >= 1024 * 1024 * 1024:
        return f"{size / (1024 ** 3):.2f} GB"
    if size >= 1024 * 1024:
        return f"{size / (1024 * 1024):.1f} MB"
    if size >= 1024:
        return f"{size / 1024:.0f} KB"
    return f"{size} B"


_sha_cache = {}


def sha256_of(path):
    stat = path.stat()
    key = (str(path), stat.st_size, int(stat.st_mtime))
    if key in _sha_cache:
        return _sha_cache[key]
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    value = digest.hexdigest()
    _sha_cache[key] = value
    return value


# --------------------------------------------------------------------------- #
# APK resolution
# --------------------------------------------------------------------------- #
def newest_local_apk():
    candidates = []
    for directory in APK_DIRS:
        try:
            candidates.extend(p for p in directory.glob("*.apk") if p.is_file())
        except OSError:
            continue
    if not candidates:
        return None
    return max(candidates, key=lambda p: p.stat().st_mtime)


def _asset_rank(asset):
    name = str(asset.get("name", "")).lower()
    if "universal" in name:
        return (0, name)
    if "arm64" in name:
        return (1, name)
    return (2, name)


def fetch_latest_release():
    """Download the newest release APK into the cache volume. Best effort."""
    with _lock:
        if _state["busy"]:
            return None
        _state["busy"] = True
        _state["attempt"] = time.time()
    try:
        target = APK_DIRS[0]
        try:
            target.mkdir(parents=True, exist_ok=True)
        except OSError:
            return None

        api = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
        request = urllib.request.Request(
            api,
            headers={
                "User-Agent": "pn-stream-preview",
                "Accept": "application/vnd.github+json",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=API_TIMEOUT) as response:
                release = json.load(response)
        except urllib.error.HTTPError as error:
            _state["note"] = (
                "no release has been published for this repository yet"
                if error.code == 404
                else f"GitHub answered {error.code} for the releases API"
            )
            return None
        except Exception:
            _state["note"] = "could not reach GitHub"
            return None

        assets = [
            asset
            for asset in (release.get("assets") or [])
            if str(asset.get("name", "")).lower().endswith(".apk")
        ]
        if not assets:
            _state["note"] = "the latest release carries no APK"
            return None

        asset = sorted(assets, key=_asset_rank)[0]
        destination = target / Path(str(asset["name"])).name
        request = urllib.request.Request(
            asset["browser_download_url"], headers={"User-Agent": "pn-stream-preview"}
        )
        try:
            with urllib.request.urlopen(request, timeout=DOWNLOAD_TIMEOUT) as response:
                with destination.open("wb") as handle:
                    shutil.copyfileobj(response, handle)
        except Exception:
            destination.unlink(missing_ok=True)
            _state["note"] = "could not download the release APK"
            return None

        tag = str(release.get("tag_name", "")).strip()
        _state["release"] = tag
        _state["note"] = f"fetched release {tag}".strip()
        return destination
    finally:
        with _lock:
            _state["busy"] = False


def resolve_apk():
    explicit = os.environ.get("APK_FILE", "").strip()
    if explicit:
        path = Path(explicit)
        if path.is_file():
            return path
    found = newest_local_apk()
    if found:
        return found
    return fetch_latest_release()


def prefetch_in_background():
    threading.Thread(target=fetch_latest_release, daemon=True).start()


# --------------------------------------------------------------------------- #
# Page
# --------------------------------------------------------------------------- #
PAGE = Template(
    """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>PN STREAM - Download</title>
<style>
  :root {
    --ink: #F5F3FF;
    --muted: #A8A2C6;
    --accent: #6C5CE7;
    --accent-soft: #9C8CFF;
    --card: rgba(255, 255, 255, .055);
    --line: rgba(255, 255, 255, .10);
  }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    min-height: 100vh;
    display: flex;
    align-items: center;
    justify-content: center;
    padding: 32px 20px;
    background:
      radial-gradient(900px 520px at 50% -8%, #2B1F73 0%, rgba(43, 31, 115, 0) 62%),
      radial-gradient(600px 400px at 100% 100%, #1A1140 0%, rgba(26, 17, 64, 0) 70%),
      #07060D;
    color: var(--ink);
    font: 16px/1.55 -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
    -webkit-font-smoothing: antialiased;
  }
  .wrap { width: 100%; max-width: 448px; }
  .card {
    background: linear-gradient(180deg, var(--card), rgba(255, 255, 255, .015));
    border: 1px solid var(--line);
    border-radius: 28px;
    padding: 34px 26px 26px;
    text-align: center;
    box-shadow: 0 34px 90px -34px rgba(0, 0, 0, .95);
  }
  .logo {
    width: 88px;
    height: 88px;
    display: block;
    margin: 0 auto 18px;
    border-radius: 22px;
    background: #000;
    box-shadow: 0 14px 34px -14px rgba(108, 92, 231, .95);
  }
  h1 {
    margin: 0 0 4px;
    font-size: 29px;
    font-weight: 800;
    letter-spacing: -.025em;
  }
  .tag { margin: 0 0 20px; color: var(--muted); font-size: 14.5px; }
  .chip {
    display: inline-block;
    margin-bottom: 22px;
    padding: 6px 13px;
    border-radius: 999px;
    border: 1px solid rgba(156, 140, 255, .38);
    background: rgba(108, 92, 231, .16);
    color: var(--accent-soft);
    font-size: 12.5px;
    font-weight: 700;
    letter-spacing: .01em;
  }
  .chip.idle {
    border-color: var(--line);
    background: rgba(255, 255, 255, .05);
    color: var(--muted);
  }
  .btn {
    display: block;
    padding: 17px 20px;
    border-radius: 18px;
    background: linear-gradient(180deg, var(--accent-soft), var(--accent));
    color: #0A0718;
    font-size: 17px;
    font-weight: 800;
    letter-spacing: -.01em;
    text-decoration: none;
  }
  .btn:hover { filter: brightness(1.07); }
  .btn:active { transform: translateY(1px); }
  .meta { margin-top: 14px; font-size: 12.5px; color: var(--muted); word-break: break-all; }
  .meta code { color: #CFC8F5; font-size: 11.5px; }
  .link {
    margin-top: 20px;
    padding: 12px 14px;
    border: 1px dashed var(--line);
    border-radius: 14px;
    text-align: left;
  }
  .link .label {
    display: block;
    margin-bottom: 4px;
    font-size: 11px;
    text-transform: uppercase;
    letter-spacing: .08em;
    color: var(--muted);
  }
  .link .row { display: flex; gap: 10px; align-items: center; }
  .link code {
    flex: 1;
    font-size: 12px;
    color: #DCD6FF;
    word-break: break-all;
  }
  .copy {
    flex: none;
    padding: 7px 12px;
    border-radius: 9px;
    border: 1px solid rgba(156, 140, 255, .38);
    background: rgba(108, 92, 231, .18);
    color: var(--accent-soft);
    font: inherit;
    font-size: 12px;
    font-weight: 700;
    cursor: pointer;
  }
  .empty { margin: 0 0 18px; color: #D9D4F2; font-size: 14px; }
  pre {
    margin: 0 0 18px;
    padding: 14px;
    border-radius: 14px;
    background: rgba(0, 0, 0, .5);
    border: 1px solid var(--line);
    color: #CFC8F5;
    font-size: 12.5px;
    line-height: 1.7;
    text-align: left;
    overflow-x: auto;
  }
  .foot { margin: 20px 0 0; font-size: 12px; color: var(--muted); line-height: 1.65; }
  .foot code { color: #CFC8F5; }
</style>
</head>
<body>
<div class="wrap">
  <div class="card">
    <img class="logo" src="/icon.png" alt="PN STREAM">
    <h1>PN STREAM</h1>
    <p class="tag">Music and video, in one Android app.</p>
    $body
  </div>
</div>
<script>
  var copy = document.querySelector(".copy");
  if (copy) {
    copy.addEventListener("click", function () {
      var text = document.getElementById("direct").textContent.trim();
      var done = function () {
        copy.textContent = "Copied";
        setTimeout(function () { copy.textContent = "Copy"; }, 1600);
      };
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(text).then(done, function () {});
      } else {
        var box = document.createElement("textarea");
        box.value = text;
        document.body.appendChild(box);
        box.select();
        try { document.execCommand("copy"); done(); } catch (e) {}
        document.body.removeChild(box);
      }
    });
  }
</script>
</body>
</html>
"""
)

READY_BODY = Template(
    """    <div class="chip">Version $version &middot; build $code</div>
    <a class="btn" href="/download/apk" target="_blank" rel="noopener">Download APK</a>
    <div class="meta">$filename &middot; $size</div>
    <div class="meta">SHA-256 <code>$sha</code></div>
    <div class="link">
      <span class="label">Direct link</span>
      <div class="row">
        <code id="direct">$direct_url</code>
        <button class="copy" type="button">Copy</button>
      </div>
    </div>
    $note
    <p class="foot">Android 11 or newer. The app holds no install permission, so Android asks before installing.</p>
"""
)

DEBUG_NOTE = (
    '    <p class="foot">Debug build: signed with the debug key and installed as '
    "<code>com.ivor.ivormusic.debug</code>, beside the release app.</p>\n"
)

# Dropped beside a release APK that was packaged here rather than published by
# CI. Its signature is a development key, which is the one thing a downloader
# has to know before installing: an official release will not install over it.
LOCAL_MARKER = Path("/apk/.local-build")

LOCAL_NOTE = (
    '    <p class="foot">Release build, minified. Signed with a development key '
    "for this preview, so install it fresh; official releases are signed by CI "
    "and will need this one removed first.</p>\n"
)


def build_note(apk):
    name = apk.name.lower()
    if "debug" in name:
        return DEBUG_NOTE
    if LOCAL_MARKER.is_file():
        return LOCAL_NOTE
    return ""

EMPTY_BODY = Template(
    """    <div class="chip idle">No APK published yet</div>
    <p class="empty">This fork has no build to hand out yet. Packaging happens in CI: push a version tag and the release APK appears here on its own.</p>
    <pre>git tag v$version
git push origin v$version</pre>
    <p class="foot">Or drop an <code>.apk</code> into <code>preview/apk/</code> and reload.<br>$note</p>
"""
)


def public_base(handler):
    if PUBLIC_SUFFIX:
        return f"https://3000-{PUBLIC_SUFFIX}"
    host = handler.headers.get("Host") or f"localhost:{PORT}"
    return f"https://{host}"


def render_page(handler):
    version, code = read_version()
    apk = resolve_apk()
    if apk is None:
        note = _state["note"] or "Checked the release feed and the drop zone."
        body = EMPTY_BODY.safe_substitute(
            version=version,
            code=code,
            note=note,
        )
    else:
        stat = apk.stat()
        body = READY_BODY.safe_substitute(
            version=version,
            code=code,
            filename=apk.name,
            size=human_size(stat.st_size),
            sha=sha256_of(apk),
            direct_url=f"{public_base(handler)}/download/apk",
            note=build_note(apk),
        )
    return PAGE.safe_substitute(body=body)


def render_message(title, message):
    return PAGE.safe_substitute(
        body=f'    <div class="chip idle">{title}</div>\n'
        f'    <p class="empty">{message}</p>\n'
        f'    <a class="btn" href="/">Back to the download page</a>\n'
    )


# --------------------------------------------------------------------------- #
# HTTP
# --------------------------------------------------------------------------- #
class Handler(BaseHTTPRequestHandler):
    server_version = "PNStreamPreview/1.0"

    def log_message(self, fmt, *args):
        print(f"{self.address_string()} - {fmt % args}", flush=True)

    def _send_html(self, status, html):
        payload = html.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        path = self.path.split("?")[0]

        if path == "/healthz":
            payload = b"ok"
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return

        if path in ("/icon.png", "/favicon.ico"):
            icon = Path("/src/icon.png")
            if path == "/favicon.ico" or not icon.is_file():
                self.send_response(204)
                self.end_headers()
                return
            payload = icon.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(payload)
            return

        if path == "/refresh":
            prefetch_in_background()
            self.send_response(303)
            self.send_header("Location", "/")
            self.end_headers()
            return

        if path in ("/", "/index.html"):
            self._send_html(200, render_page(self))
            return

        if path in ("/download", "/download/apk", "/PN-STREAM.apk"):
            self.serve_apk()
            return

        self._send_html(
            404,
            render_message(
                "Nothing here",
                "The download page lives at <code>/</code> and the file at "
                "<code>/download/apk</code>.",
            ),
        )

    def do_HEAD(self):
        """A download manager probes the link before fetching it."""
        path = self.path.split("?")[0]
        apk = None
        if path in ("/download", "/download/apk", "/PN-STREAM.apk"):
            apk = resolve_apk()
        self.send_response(200 if apk else 404)
        if apk:
            self.send_header("Content-Type", "application/vnd.android.package-archive")
            self.send_header(
                "Content-Disposition", f'attachment; filename="{apk.name}"'
            )
            self.send_header("Content-Length", str(apk.stat().st_size))
        else:
            self.send_header("Content-Length", "0")
        self.end_headers()

    def serve_apk(self):
        apk = resolve_apk()
        if apk is None:
            self._send_html(
                404,
                render_message(
                    "No APK published yet",
                    "Packaging happens in CI. Push a version tag, or drop an "
                    "<code>.apk</code> into <code>preview/apk/</code>.",
                ),
            )
            return

        size = apk.stat().st_size
        self.send_response(200)
        self.send_header("Content-Type", "application/vnd.android.package-archive")
        self.send_header("Content-Disposition", f'attachment; filename="{apk.name}"')
        self.send_header("Content-Length", str(size))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            with apk.open("rb") as handle:
                shutil.copyfileobj(handle, self.wfile, 256 * 1024)
        except (BrokenPipeError, ConnectionResetError):
            pass


def main():
    for directory in APK_DIRS:
        try:
            directory.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
    prefetch_in_background()
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print(f"PN STREAM download page on http://0.0.0.0:{PORT}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
