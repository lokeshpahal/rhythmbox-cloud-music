"""Background helper for the Rhythmbox cloud music plugin.

Rhythmbox starts this with the project's own Python (.venv), so the heavy libraries
never load inside Rhythmbox itself. It listens on 127.0.0.1 only and answers:

  GET  /<token>/search?q=...          -> JSON list of songs from YouTube Music
  GET  /<token>/stream/<id>           -> the song's audio, passed through from YouTube
  GET  /<token>/prepare/<id>          -> look a song up ahead of time so it starts at once
  GET  /<token>/status                -> {"signed_in": true|false}
  GET  /<token>/playlists             -> the signed-in person's playlists
  GET  /<token>/playlist/<id>         -> the songs in one of them
  POST /<token>/signin/headers        -> sign in with request headers copied from a browser
  POST /<token>/signin/oauth/start    -> begin Google's "enter this code" sign-in
  POST /<token>/signin/oauth/finish   -> complete it once the person has approved
  POST /<token>/signout               -> forget the sign-in

Sign-in details are kept in ~/.config/rhythmbox-cloudmusic/, readable only by the owner.
They are never printed or logged.

Rhythmbox plays the /stream/ address like any web radio; the lookup of the real
(short-lived) audio address and the fetching happen here, so the Rhythmbox window
never freezes.
"""
import argparse
import json
import os
import re
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

STREAM_TTL = 3 * 3600  # audio addresses expire after about 6 hours; refresh well before
_streams, _streams_lock = {}, threading.Lock()
_ytm, _ytm_lock = None, threading.Lock()


def ytmusic():
    global _ytm
    with _ytm_lock:
        if _ytm is None:
            from ytmusicapi import YTMusic
            _ytm = YTMusic()
        return _ytm


def seconds(item):
    if item.get("duration_seconds"):
        return int(item["duration_seconds"])
    total = 0
    for part in str(item.get("duration") or "").split(":"):
        total = total * 60 + (int(part) if part.isdigit() else 0)
    return total


def song(r):
    thumbs = r.get("thumbnails") or []
    return {
        "id": r["videoId"],
        "title": r.get("title") or "",
        "artist": ", ".join(a["name"] for a in r.get("artists") or [] if a.get("name")),
        "album": (r.get("album") or {}).get("name") or "",
        "duration": seconds(r),
        "thumb": thumbs[-1]["url"] if thumbs else "",
    }


def search(query, limit=40):
    return [song(r) for r in ytmusic().search(query, filter="songs", limit=limit) if r.get("videoId")]


# ---- signing in, and the signed-in person's playlists ----

CONF = os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "rhythmbox-cloudmusic")
AUTH = os.path.join(CONF, "auth.json")       # browser headers, or a Google sign-in token
CLIENT = os.path.join(CONF, "client.json")   # Google client id + secret (only for the sign-in code route)
_account, _pending = None, None


def private_write(path, text):
    os.makedirs(CONF, mode=0o700, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(text)


def signed_in():
    return os.path.exists(AUTH)


def account():
    """A YouTube Music connection that acts as the signed-in person."""
    global _account
    with _ytm_lock:
        if _account is None:
            if not signed_in():
                raise RuntimeError("Not signed in.")
            from ytmusicapi import OAuthCredentials, YTMusic
            if os.path.exists(CLIENT):
                with open(CLIENT) as f:
                    c = json.load(f)
                _account = YTMusic(AUTH, oauth_credentials=OAuthCredentials(c["id"], c["secret"]))
            else:
                _account = YTMusic(AUTH)
        return _account


def signout():
    global _account, _pending
    with _ytm_lock:
        _account = _pending = None
    for f in (AUTH, CLIENT):
        if os.path.exists(f):
            os.remove(f)
    return {"signed_in": False}


def check_signin():
    """Prove the new sign-in works by reading the playlists; forget it if it does not."""
    try:
        return {"signed_in": True, "playlists": playlists()}
    except Exception as e:
        signout()
        raise RuntimeError(f"YouTube Music did not accept that sign-in ({str(e)[:200]}).")


def signin_headers(raw):
    import ytmusicapi
    signout()
    try:
        headers = ytmusicapi.setup(headers_raw=raw.replace("\r\n", "\n").strip())
    except Exception as e:
        raise RuntimeError(str(e))
    private_write(AUTH, headers)
    return check_signin()


def oauth_start(client_id, client_secret):
    global _pending
    from ytmusicapi import OAuthCredentials
    creds = OAuthCredentials(client_id.strip(), client_secret.strip())
    code = creds.get_code()
    if "user_code" not in code:
        raise RuntimeError("Google did not accept that client ID: " + str(code.get("error_description") or code.get("error") or code)[:200])
    _pending = (creds, code)
    return {"url": f"{code['verification_url']}?user_code={code['user_code']}", "code": code["user_code"]}


def oauth_finish():
    global _pending
    from pathlib import Path
    from ytmusicapi.auth.oauth import RefreshingToken
    if not _pending:
        raise RuntimeError("Get a sign-in code first.")
    creds, code = _pending
    raw = creds.token_from_code(code["device_code"])
    if "access_token" not in raw:
        if raw.get("error") == "authorization_pending":
            return {"pending": True}
        raise RuntimeError("Google refused the sign-in: " + str(raw.get("error_description") or raw.get("error"))[:200])
    signout()
    token = RefreshingToken(credentials=creds, access_token=raw["access_token"], refresh_token=raw["refresh_token"],
                            scope=raw["scope"], token_type=raw["token_type"],
                            expires_in=raw.get("refresh_token_expires_in", raw["expires_in"]))
    token.update(raw)
    private_write(CLIENT, json.dumps({"id": creds.client_id, "secret": creds.client_secret}))
    private_write(AUTH, "{}")          # create it owner-only first; the library then fills it in
    token.local_cache = Path(AUTH)
    return check_signin()


def playlists():
    out = [{"id": p["playlistId"], "title": p.get("title") or "Untitled", "count": p.get("count")}
           for p in account().get_library_playlists(limit=None) if p.get("playlistId")]
    if not any(p["id"] == "LM" for p in out):
        out.insert(0, {"id": "LM", "title": "Liked Music", "count": None})
    return out


def playlist_songs(client, playlist_id):
    data = client.get_playlist(playlist_id, limit=None)
    return [song(t) for t in data.get("tracks") or [] if t.get("videoId") and t.get("isAvailable", True)]


YDL_OPTS = {
    "quiet": True, "no_warnings": True, "noplaylist": True, "skip_download": True,
    # m4a/AAC first: GStreamer seeks in it reliably. Opus/webm is the fallback.
    "format": "bestaudio[ext=m4a]/bestaudio/best",
    "js_runtimes": {"node": {}, "deno": {}},
}
CHUNK = 1 << 20   # ask YouTube for 1 MB at a time, like its own player does


_resolving, _preparing = {}, threading.Semaphore(2)


def resolve(video_id, fresh=False):
    """The real audio address for a song, plus what is needed to fetch it."""
    with _streams_lock:
        hit = _streams.get(video_id)
        if hit and hit["until"] > time.time() and not fresh:
            return hit
        mine = _resolving.setdefault(video_id, threading.Lock())
    with mine:   # one lookup per song at a time: a play request waits for a running "prepare"
        with _streams_lock:
            hit = _streams.get(video_id)
            if hit and hit["until"] > time.time() and not fresh:
                return hit
        import yt_dlp
        with yt_dlp.YoutubeDL(YDL_OPTS) as ydl:
            info = ydl.extract_info(f"https://music.youtube.com/watch?v={video_id}", download=False)
        if not info.get("url"):
            raise RuntimeError("no playable audio found")
        hit = {"url": info["url"], "headers": dict(info.get("http_headers") or {}),
               "size": info.get("filesize") or info.get("filesize_approx") or 0,
               "mime": "audio/webm" if info.get("ext") == "webm" else "audio/mp4",
               "until": time.time() + STREAM_TTL}
        with _streams_lock:
            _streams[video_id] = hit
        return hit


def prepare(video_id):
    """Look a song up before it is needed, so it starts at once when played. At most two at a time."""
    if not _preparing.acquire(blocking=False):
        return {"prepared": False}
    try:
        resolve(video_id)
        return {"prepared": True}
    finally:
        _preparing.release()


def fetch(ydl, src, start, end):
    from yt_dlp.networking import Request
    return ydl.urlopen(Request(src["url"], headers={**src["headers"], "Range": f"bytes={start}-{end}"}))


def serve_stream(handler, video_id):
    """Pass the audio through to Rhythmbox, a piece at a time, honouring seeks (Range requests).

    Going through here instead of redirecting lets us retry when YouTube refuses at first.
    """
    import yt_dlp
    m = re.match(r"bytes=(\d+)-(\d*)", handler.headers.get("Range") or "")
    start = int(m.group(1)) if m else 0
    with yt_dlp.YoutubeDL(YDL_OPTS) as ydl:
        # A brand-new address is refused (403) for about two seconds, then works. So wait and
        # ask again; only if that keeps failing, look the song up afresh once.
        first, src, why = None, resolve(video_id), ""
        for attempt in range(12):
            if attempt == 8:
                src = resolve(video_id, fresh=True)
            try:
                first = fetch(ydl, src, start, start + CHUNK - 1)
                break
            except Exception as e:
                why = str(e)
                time.sleep(0.6)
        if first is None:
            print(f"cloudmusic helper: {video_id}: {why}", file=sys.stderr, flush=True)
        if first is None:
            return handler.send_json({"error": "YouTube refused the stream"}, 502)
        size = src["size"]
        cr = re.match(r"bytes \d+-\d+/(\d+)", first.headers.get("Content-Range") or "")
        if cr:
            size = int(cr.group(1))
        end = min(int(m.group(2)), size - 1) if m and m.group(2) else size - 1
        handler.send_response(206 if m else 200)
        handler.send_header("Content-Type", src["mime"])
        handler.send_header("Accept-Ranges", "bytes")
        handler.send_header("Content-Length", str(end - start + 1))
        if m:
            handler.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        handler.end_headers()
        if handler.command == "HEAD":
            return
        pos, resp = start, first
        try:
            while pos <= end:
                if resp is None:
                    resp = fetch(ydl, src, pos, min(pos + CHUNK - 1, end))
                while pos <= end:
                    data = resp.read(min(65536, end - pos + 1))
                    if not data:
                        break
                    handler.wfile.write(data)
                    pos += len(data)
                resp.close()
                resp = None
        except (BrokenPipeError, ConnectionResetError):
            pass   # Rhythmbox moved on (next song, seek, stop)


class Handler(BaseHTTPRequestHandler):
    token = ""

    def log_message(self, *a):
        pass

    def send_json(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        parts = u.path.strip("/").split("/")
        if len(parts) < 2 or parts[0] != self.token:
            return self.send_json({"error": "forbidden"}, 403)
        try:
            if parts[1] == "ping":
                return self.send_json({"ok": True})
            if parts[1] == "search":
                q = urllib.parse.parse_qs(u.query).get("q", [""])[0].strip()
                return self.send_json(search(q) if q else [])
            if parts[1] == "status":
                return self.send_json({"signed_in": signed_in()})
            if parts[1] == "playlists":
                return self.send_json(playlists())
            if parts[1] == "playlist" and len(parts) == 3 and re.fullmatch(r"[\w-]{2,80}", parts[2]):
                # signed out, public playlists still open (used by the developer check)
                return self.send_json(playlist_songs(account() if signed_in() else ytmusic(), parts[2]))
            if parts[1] == "prepare" and len(parts) == 3 and re.fullmatch(r"[\w-]{6,20}", parts[2]):
                return self.send_json(prepare(parts[2]))
            if parts[1] == "stream" and len(parts) == 3 and re.fullmatch(r"[\w-]{6,20}", parts[2]):
                return serve_stream(self, parts[2])
            return self.send_json({"error": "not found"}, 404)
        except Exception as e:  # report the reason to the plugin instead of dropping the connection
            print(f"cloudmusic helper: {self.path.split('/', 2)[-1]}: {e}", file=sys.stderr, flush=True)
            return self.send_json({"error": str(e)}, 502)

    do_HEAD = do_GET

    def do_POST(self):
        parts = urllib.parse.urlparse(self.path).path.strip("/").split("/")
        if len(parts) < 2 or parts[0] != self.token:
            return self.send_json({"error": "forbidden"}, 403)
        action = "/".join(parts[1:])
        try:
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(n) or b"{}") if 0 < n < (1 << 20) else {}
            if action == "signin/headers":
                return self.send_json(signin_headers(body.get("headers") or ""))
            if action == "signin/oauth/start":
                return self.send_json(oauth_start(body.get("id") or "", body.get("secret") or ""))
            if action == "signin/oauth/finish":
                return self.send_json(oauth_finish())
            if action == "signout":
                return self.send_json(signout())
            return self.send_json({"error": "not found"}, 404)
        except Exception as e:   # the message goes to the dialog; request bodies are never logged
            return self.send_json({"error": str(e)}, 400)


def exit_with_parent(parent):
    """Stop when Rhythmbox goes away, even if it crashed and never told us."""
    while True:
        time.sleep(2)
        if os.getppid() != parent:
            os._exit(0)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--token", default=os.environ.get("CLOUDMUSIC_TOKEN", ""))
    ap.add_argument("--stay", action="store_true", help="keep running without a parent (for testing)")
    args = ap.parse_args()
    Handler.token = args.token
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    if not args.stay:
        threading.Thread(target=exit_with_parent, args=(os.getppid(),), daemon=True).start()
    print(f"PORT {server.server_address[1]}", flush=True)
    server.serve_forever()
