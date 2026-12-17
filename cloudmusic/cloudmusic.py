"""Rhythmbox plugin: a "YouTube Music" entry in the side pane with search and playback.

All network work is done by helper.py, which this plugin starts as a separate
process (see that file). Here we only draw the page and hand Rhythmbox song
entries whose address points at the helper.
"""
import json
import os
import secrets
import socket
import subprocess
import sys
import urllib.parse

import gi
gi.require_version("Gtk", "3.0")
gi.require_version("RB", "3.0")
gi.require_version("Peas", "1.0")
gi.require_version("Soup", "3.0")
from gi.repository import Gio, GLib, GObject, Gtk, Peas, RB, Soup

HERE = os.path.dirname(os.path.realpath(__file__))
ROOT = os.path.dirname(HERE)


def log(*a):
    print("cloudmusic:", *a, file=sys.stderr, flush=True)


class Helper:
    """Starts and stops helper.py and knows its address."""

    def __init__(self):
        self.proc, self.base = None, None

    def start(self):
        python = os.path.join(ROOT, ".venv", "bin", "python")
        if not os.path.exists(python):
            raise RuntimeError("Run ./install.sh in the plugin's folder first (its Python libraries are missing).")
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        token = secrets.token_urlsafe(16)
        self.proc = subprocess.Popen([python, os.path.join(HERE, "helper.py"), "--port", str(port)],
                                     env=dict(os.environ, CLOUDMUSIC_TOKEN=token), stdout=subprocess.DEVNULL)
        self.base = f"http://127.0.0.1:{port}/{token}"

    def stop(self):
        if self.proc:
            self.proc.terminate()
            self.proc = None


class Api:
    """Talks to the helper without ever blocking the Rhythmbox window."""

    def __init__(self, helper):
        self.helper = helper
        self.session = Soup.Session()

    def call(self, path, done, body=None):
        """GET path (or POST body as JSON); done(answer) gets the decoded JSON, or {"error": ...}."""
        msg = Soup.Message.new("GET" if body is None else "POST", self.helper.base + path)
        if body is not None:
            msg.set_request_body_from_bytes("application/json", GLib.Bytes.new(json.dumps(body).encode()))

        def finished(session, result, *_):
            try:
                answer = json.loads(session.send_and_read_finish(result).get_data().decode())
            except Exception as e:
                answer = {"error": getattr(e, "message", None) or str(e)}
            done(answer)

        self.session.send_and_read_async(msg, GLib.PRIORITY_DEFAULT, None, finished)


def failed(answer):
    return answer.get("error") if isinstance(answer, dict) else None


CODE_HELP = (
    "One-time setup, about 10 minutes, in your own Google account:\n"
    "1. Open console.cloud.google.com and create a project.\n"
    "2. Enable “YouTube Data API v3” for it.\n"
    "3. Under Credentials, create an OAuth client ID of type “TVs and Limited Input devices”.\n"
    "4. Paste its client ID and client secret below."
)
HEADERS_HELP = (
    "1. In Firefox or Chrome, open music.youtube.com and make sure you are signed in.\n"
    "2. Press Ctrl+Shift+I, open the Network tab, and type /browse in its filter box.\n"
    "3. Click Library on the page. A “browse?…” line appears (Status 200, POST).\n"
    "4. Firefox: right-click it → Copy Value → Copy Request Headers.\n"
    "    Chrome: click it → Headers → copy everything under Request Headers.\n"
    "5. Paste below. This stays on your computer and works for about 2 years."
)


class SignInDialog(Gtk.Dialog):
    """Two ways to sign in; whichever succeeds calls on_done(playlists)."""

    def __init__(self, parent, api, on_done):
        super().__init__(title="Sign in to YouTube Music", transient_for=parent, modal=True)
        self.api, self.on_done = api, on_done
        self.set_default_size(560, -1)
        self.add_button("Close", Gtk.ResponseType.CLOSE)
        self.connect("response", lambda d, r: d.destroy())

        # --- sign-in code from Google ---
        self.client_id = Gtk.Entry(placeholder_text="Client ID")
        self.client_secret = Gtk.Entry(placeholder_text="Client secret", visibility=False)
        get_code = Gtk.Button(label="Get sign-in code")
        get_code.connect("clicked", self.on_get_code)
        self.code_link = Gtk.LinkButton(uri="https://www.google.com/device", label="", no_show_all=True)
        self.code_done = Gtk.Button(label="I have approved it in the browser", no_show_all=True)
        self.code_done.connect("clicked", self.on_code_done)
        code_page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin=12)
        for w in (Gtk.Label(label=CODE_HELP, xalign=0, wrap=True), self.client_id, self.client_secret,
                  get_code, self.code_link, self.code_done):
            code_page.pack_start(w, False, False, 0)

        # --- request headers copied from the browser ---
        self.headers = Gtk.TextView(wrap_mode=Gtk.WrapMode.CHAR, monospace=True)
        scroll = Gtk.ScrolledWindow(min_content_height=110, shadow_type=Gtk.ShadowType.IN)
        scroll.add(self.headers)
        use_headers = Gtk.Button(label="Sign in with these")
        use_headers.connect("clicked", self.on_use_headers)
        headers_page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin=12)
        headers_page.pack_start(Gtk.Label(label=HEADERS_HELP, xalign=0, wrap=True), False, False, 0)
        headers_page.pack_start(scroll, True, True, 0)
        headers_page.pack_start(use_headers, False, False, 0)

        tabs = Gtk.Notebook()
        tabs.append_page(headers_page, Gtk.Label(label="Copy from your browser"))
        tabs.append_page(code_page, Gtk.Label(label="Google sign-in code"))
        self.message = Gtk.Label(label="", xalign=0, wrap=True, margin=12)
        self.get_content_area().pack_start(tabs, True, True, 0)
        self.get_content_area().pack_start(self.message, False, False, 0)
        self.show_all()

    def finish(self, answer):
        if failed(answer):
            return self.message.set_text(failed(answer))
        if answer.get("pending"):
            return self.message.set_text("Google has not seen your approval yet. Finish in the browser, then press the button again.")
        self.on_done(answer.get("playlists") or [])
        self.destroy()

    def on_use_headers(self, button):
        buf = self.headers.get_buffer()
        text = buf.get_text(buf.get_start_iter(), buf.get_end_iter(), False)
        self.message.set_text("Checking…")
        self.api.call("/signin/headers", self.finish, {"headers": text})

    def on_get_code(self, button):
        self.message.set_text("Asking Google for a code…")
        self.api.call("/signin/oauth/start", self.on_code,
                      {"id": self.client_id.get_text(), "secret": self.client_secret.get_text()})

    def on_code(self, answer):
        if failed(answer):
            return self.message.set_text(failed(answer))
        self.code_link.set_uri(answer["url"])
        self.code_link.set_label(f"Open Google and confirm the code {answer['code']}")
        self.code_link.show()
        self.code_done.show()
        self.message.set_text("Approve the request in your browser, then come back here.")

    def on_code_done(self, button):
        self.message.set_text("Checking…")
        self.api.call("/signin/oauth/finish", self.finish, {})


class YTMusicEntryType(RB.RhythmDBEntryType):
    def __init__(self):
        RB.RhythmDBEntryType.__init__(self, name="cloudmusic-ytmusic", save_to_disk=False)

    def do_can_sync_metadata(self, entry):
        return False

    def do_sync_metadata(self, entry, changes):
        return


class YTMusicSource(RB.Source):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.helper = None
        self.api = None
        self.request = 0       # number of the newest song-list request; older answers are dropped
        self.playlist_ids = []
        self.thumbs = {}       # song address -> cover picture address
        self.built = False
        self.songs = None

    def setup(self, helper):
        self.helper = helper
        self.api = Api(helper)
        shell = self.props.shell
        db = shell.props.db

        self.search = Gtk.SearchEntry(placeholder_text="Search YouTube Music for a song, artist or album", hexpand=True)
        self.search.connect("activate", self.on_search)
        self.status = Gtk.Label(label="", xalign=0)
        self.status.get_style_context().add_class("dim-label")

        self.songs = RB.EntryView(db=db, shell_player=shell.props.shell_player,
                                  is_drag_source=True, is_drag_dest=False)
        self.songs.append_column(RB.EntryViewColumn.TITLE, True)
        self.songs.append_column(RB.EntryViewColumn.ARTIST, True)
        self.songs.append_column(RB.EntryViewColumn.ALBUM, True)
        self.songs.append_column(RB.EntryViewColumn.DURATION, True)
        self.songs.set_model(self.props.query_model)
        self.songs.connect("entry-activated", self.on_entry_activated)

        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12, margin=6)
        self.playlists = Gtk.ComboBoxText(no_show_all=True, tooltip_text="Your YouTube Music playlists")
        self.playlists_changed = self.playlists.connect("changed", self.on_playlist_chosen)
        self.sign = Gtk.Button(label="Sign in")
        self.sign.connect("clicked", self.on_sign_clicked)
        top.pack_start(self.search, True, True, 0)
        top.pack_start(self.playlists, False, False, 0)
        top.pack_start(self.status, False, False, 0)
        top.pack_end(self.sign, False, False, 0)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.pack_start(top, False, False, 0)
        box.pack_start(self.songs, True, True, 0)
        self.pack_start(box, True, True, 0)
        box.show_all()

        self.art = RB.ExtDB(name="album-art")
        shell.props.shell_player.connect("playing-song-changed", self.on_playing_changed)
        self.built = True
        GLib.timeout_add(1500, self.check_signed_in, 0)   # give the helper a moment to start

    # ---- what Rhythmbox asks a page ----
    def do_get_entry_view(self):
        return self.songs

    def do_can_delete(self):
        return False

    def do_can_copy(self):
        return False

    def do_can_pause(self):
        return True

    def do_selected(self):
        if self.built:
            self.search.grab_focus()

    # ---- search ----
    def on_search(self, entry):
        self.run_search(entry.get_text().strip())

    def run_search(self, text, then=None):
        if not text:
            return
        self.choose_playlist(-1)
        self.load_songs("/search?q=" + urllib.parse.quote(text), "Searching…",
                        lambda n: f"{n} songs for “{text}”" if n else f"Nothing found for “{text}”", then)

    def load_songs(self, path, busy, summary, then=None):
        """Fetch a list of songs from the helper and show it. Only the newest request counts."""
        self.request += 1
        mine = self.request
        self.status.set_text(busy)

        def done(answer):
            if mine != self.request:
                return
            if failed(answer):
                log(path.split("?")[0], "failed:", failed(answer))
                return self.status.set_text("That did not work: " + failed(answer)[:120])
            self.show_songs(answer)
            self.status.set_text(summary(len(answer)))
            if then:
                then(len(answer))

        self.api.call(path, done)

    # ---- signing in and playlists ----
    def check_signed_in(self, tries):
        def done(answer):
            if failed(answer):                      # helper not up yet: try a few more times
                if tries < 5:
                    GLib.timeout_add(1500, self.check_signed_in, tries + 1)
            elif answer.get("signed_in"):
                self.api.call("/playlists", self.on_playlists)
        self.api.call("/status", done)
        return False

    def on_playlists(self, answer):
        if failed(answer):
            log("playlists failed:", failed(answer))
            self.status.set_text("Could not read your playlists. Try signing out and in again.")
            answer = []
        self.set_playlists(answer, signed_in=True)

    def set_playlists(self, playlists, signed_in):
        self.playlists.handler_block(self.playlists_changed)
        self.playlists.remove_all()
        self.playlist_ids = [p["id"] for p in playlists]
        for p in playlists:
            self.playlists.append_text(p["title"] + (f"  ({p['count']})" if p.get("count") else ""))
        self.playlists.handler_unblock(self.playlists_changed)
        self.playlists.set_visible(bool(playlists))
        self.sign.set_label("Sign out" if signed_in else "Sign in")

    def choose_playlist(self, index):
        self.playlists.handler_block(self.playlists_changed)
        self.playlists.set_active(index)
        self.playlists.handler_unblock(self.playlists_changed)

    def on_playlist_chosen(self, combo):
        i = combo.get_active()
        if 0 <= i < len(self.playlist_ids):
            name = combo.get_active_text().rsplit("  (", 1)[0]
            self.load_songs("/playlist/" + urllib.parse.quote(self.playlist_ids[i]), f"Opening {name}…",
                            lambda n: f"{n} songs in {name}")

    def on_sign_clicked(self, button):
        if button.get_label() == "Sign out":
            self.api.call("/signout", lambda answer: self.set_playlists([], signed_in=False), {})
            return self.status.set_text("Signed out.")
        return SignInDialog(self.props.shell.props.window, self.api, self.signed_in)

    def signed_in(self, playlists):
        self.set_playlists(playlists, signed_in=True)
        self.status.set_text(f"Signed in. {len(playlists)} playlists.")

    def show_songs(self, songs):
        db = self.props.shell.props.db
        etype = self.props.entry_type
        playing = self.props.shell.props.shell_player.get_playing_entry()
        keep = playing.get_string(RB.RhythmDBPropType.LOCATION) if playing and playing.get_entry_type() == etype else None
        model = self.props.query_model
        for row in list(model):          # clear the old results, but never the song that is playing
            if row[0].get_string(RB.RhythmDBPropType.LOCATION) != keep:
                db.entry_delete(row[0])
        db.commit()
        for s in songs:
            location = f"{self.helper.base}/stream/{s['id']}"
            if location == keep or db.entry_lookup_by_location(location):
                continue
            e = RB.RhythmDBEntry.new(db, etype, location)
            db.entry_set(e, RB.RhythmDBPropType.TITLE, s["title"])
            db.entry_set(e, RB.RhythmDBPropType.ARTIST, s["artist"] or "Unknown")
            db.entry_set(e, RB.RhythmDBPropType.ALBUM, s["album"] or "Unknown")
            if s.get("duration"):
                db.entry_set(e, RB.RhythmDBPropType.DURATION, int(s["duration"]))
            if s.get("thumb"):
                self.thumbs[location] = s["thumb"]
            model.add_entry(e, -1)
        db.commit()

    def on_entry_activated(self, view, entry):
        self.props.shell.props.shell_player.play_entry(entry, self)

    # ---- cover picture for the playing song ----
    def on_playing_changed(self, player, entry):
        if not entry or entry.get_entry_type() != self.props.entry_type:
            return
        thumb = self.thumbs.get(entry.get_string(RB.RhythmDBPropType.LOCATION))
        if not thumb:
            return
        try:
            key = RB.ExtDBKey.create_storage("album", entry.get_string(RB.RhythmDBPropType.ALBUM))
            key.add_field("artist", entry.get_string(RB.RhythmDBPropType.ARTIST))
            self.art.store_uri(key, RB.ExtDBSourceType.SEARCH, thumb.replace("w120-h120", "w544-h544"))
        except Exception as e:
            log("cover picture:", e)


class CloudMusicPlugin(GObject.Object, Peas.Activatable):
    __gtype_name__ = "CloudMusicPlugin"
    object = GObject.Property(type=GObject.Object)

    def do_activate(self):
        shell = self.object
        db = shell.props.db
        self.helper = Helper()
        try:
            self.helper.start()
        except Exception as e:
            log(e)
        self.entry_type = db.entry_type_get_by_name("cloudmusic-ytmusic")
        if not self.entry_type:
            self.entry_type = YTMusicEntryType()
            db.register_entry_type(self.entry_type)
        model = RB.RhythmDBQueryModel.new_empty(db)
        self.source = GObject.new(YTMusicSource, shell=shell, name="YouTube Music", plugin=self,
                                  query_model=model, entry_type=self.entry_type,
                                  icon=Gio.ThemedIcon.new("folder-music-symbolic"))
        shell.register_entry_type_for_source(self.source, self.entry_type)
        self.source.setup(self.helper)
        shell.append_display_page(self.source, RB.DisplayPageGroup.get_by_id("shared"))
        log("ready, helper at port", (self.helper.base or "").split(":")[-1].split("/")[0])

        test = os.environ.get("CLOUDMUSIC_SELFTEST")   # e.g. CLOUDMUSIC_SELFTEST="daft punk" rhythmbox -n --dry-run
        if test:
            GLib.timeout_add_seconds(3, lambda: self.source.run_search(test, self.selftest) and False)
        if os.environ.get("CLOUDMUSIC_SELFTEST_DIALOG"):
            GLib.timeout_add_seconds(5, self.selftest_dialog)

    def selftest_dialog(self):
        """Developer check: open the sign-in dialog and submit junk, which must be refused with a message."""
        dialog = self.source.on_sign_clicked(self.source.sign)
        dialog.headers.get_buffer().set_text("accept: */*")
        dialog.on_use_headers(None)
        GLib.timeout_add_seconds(4, lambda: log("selftest dialog says:", dialog.message.get_text()) and False)
        return False

    def selftest(self, found):
        """Developer check: report the search, and with CLOUDMUSIC_SELFTEST_PLAY=1 play the first song muted."""
        log("selftest found", found, "songs")
        if not found or not os.environ.get("CLOUDMUSIC_SELFTEST_PLAY"):
            return
        player = self.object.props.shell_player
        player.set_volume(0.0)
        player.play_entry(self.source.props.query_model[0][0], self.source)
        GLib.timeout_add_seconds(14, lambda: log("selftest playing:", player.get_playing()[1],
                                                 "position:", player.get_playing_time()[1], "s") and False)

    def do_deactivate(self):
        db = self.object.props.db
        db.entry_delete_by_type(self.entry_type)
        db.commit()
        self.source.delete_thyself()
        self.source = None
        self.helper.stop()


GObject.type_register(YTMusicSource)
