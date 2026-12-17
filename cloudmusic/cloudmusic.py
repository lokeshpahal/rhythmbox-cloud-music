"""Rhythmbox plugin: a "YouTube Music" entry in the side pane with search and playback,
plus one entry under it for each of the signed-in person's playlists.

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


def video_id(entry):
    return entry.get_string(RB.RhythmDBPropType.LOCATION).rsplit("/", 1)[-1]


class SongList(RB.Source):
    """What the search page and every playlist page share: a list of songs and a status line."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.ctx = None        # the plugin: shared helper connection, song type, cover pictures
        self.songs = None
        self.request = 0       # number of the newest song-list request; older answers are dropped

    def build(self, ctx, *widgets):
        """Lay out the page: the given widgets and a status line on top, the song list below."""
        self.ctx = ctx
        shell = self.props.shell
        self.status = Gtk.Label(label="", xalign=0)
        self.status.get_style_context().add_class("dim-label")
        self.songs = RB.EntryView(db=shell.props.db, shell_player=shell.props.shell_player,
                                  is_drag_source=True, is_drag_dest=False)
        self.songs.append_column(RB.EntryViewColumn.TITLE, True)
        self.songs.append_column(RB.EntryViewColumn.ARTIST, True)
        self.songs.append_column(RB.EntryViewColumn.ALBUM, True)
        self.songs.append_column(RB.EntryViewColumn.DURATION, True)
        self.songs.set_model(self.props.query_model)
        self.songs.connect("entry-activated", lambda view, entry: shell.props.shell_player.play_entry(entry, self))
        self.songs.connect("selection-changed", self.on_selection_changed)

        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12, margin=6)
        for w in widgets:
            top.pack_start(w, w.get_hexpand(), True, 0)
        top.pack_start(self.status, not any(w.get_hexpand() for w in widgets), True, 0)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.pack_start(top, False, False, 0)
        box.pack_start(self.songs, True, True, 0)
        self.pack_start(box, True, True, 0)
        box.show_all()

    # ---- what Rhythmbox asks a page ----
    def do_get_entry_view(self):
        return self.songs

    def do_can_delete(self):
        return False

    def do_can_copy(self):
        return False

    def do_can_pause(self):
        return True

    # ---- songs ----
    def on_selection_changed(self, view):
        chosen = view.get_selected_entries()
        if len(chosen) == 1:           # a single click: get it ready so a double click starts at once
            self.ctx.prepare(chosen[0])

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

        self.ctx.api.call(path, done)

    def show_songs(self, songs):
        """Replace this page's list. A song is one entry however many pages show it."""
        db = self.props.shell.props.db
        model = self.props.query_model
        for row in list(model):
            model.remove_entry(row[0])
        for s in songs:
            location = f"{self.ctx.helper.base}/stream/{s['id']}"
            e = db.entry_lookup_by_location(location)
            if e is None:
                e = RB.RhythmDBEntry.new(db, self.ctx.entry_type, location)
                db.entry_set(e, RB.RhythmDBPropType.TITLE, s["title"])
                db.entry_set(e, RB.RhythmDBPropType.ARTIST, s["artist"] or "Unknown")
                db.entry_set(e, RB.RhythmDBPropType.ALBUM, s["album"] or "Unknown")
                if s.get("duration"):
                    db.entry_set(e, RB.RhythmDBPropType.DURATION, int(s["duration"]))
                if s.get("thumb"):
                    self.ctx.thumbs[location] = s["thumb"]
            model.add_entry(e, -1)
        db.commit()


class PlaylistSource(SongList):
    """One playlist, shown under YouTube Music in the side pane. Its songs load when first opened."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.playlist_id = None
        self.loaded = False

    def setup(self, ctx, playlist_id):
        self.playlist_id = playlist_id
        refresh = Gtk.Button(label="Refresh")
        refresh.connect("clicked", lambda b: self.load())
        self.build(ctx, refresh)

    def do_selected(self):
        if not self.loaded:
            self.load()

    def load(self, then=None):
        self.loaded = True
        self.load_songs("/playlist/" + urllib.parse.quote(self.playlist_id), "Opening…",
                        lambda n: f"{n} songs", then)


class YTMusicSource(SongList):
    """The main page: search, and the Sign in button that brings in the playlists."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.children = []
        self.built = False

    def setup(self, ctx):
        self.search = Gtk.SearchEntry(placeholder_text="Search YouTube Music for a song, artist or album", hexpand=True)
        self.search.connect("activate", lambda entry: self.run_search(entry.get_text().strip()))
        self.sign = Gtk.Button(label="Sign in")
        self.sign.connect("clicked", self.on_sign_clicked)
        self.build(ctx, self.search, self.sign)
        self.built = True
        GLib.timeout_add(1500, self.check_signed_in, 0)   # give the helper a moment to start

    def do_selected(self):
        if self.built:
            self.search.grab_focus()

    def run_search(self, text, then=None):
        if text:
            self.load_songs("/search?q=" + urllib.parse.quote(text), "Searching…",
                            lambda n: f"{n} songs for “{text}”" if n else f"Nothing found for “{text}”", then)

    # ---- signing in and playlists ----
    def check_signed_in(self, tries):
        def done(answer):
            if failed(answer):                      # helper not up yet: try a few more times
                if tries < 5:
                    GLib.timeout_add(1500, self.check_signed_in, tries + 1)
            elif answer.get("signed_in"):
                self.ctx.api.call("/playlists", self.on_playlists)
        self.ctx.api.call("/status", done)
        return False

    def on_playlists(self, answer):
        if failed(answer):
            log("playlists failed:", failed(answer))
            self.status.set_text("Could not read your playlists. Try signing out and in again.")
            answer = []
        self.set_playlists(answer, signed_in=True)

    def set_playlists(self, playlists, signed_in):
        """Put one entry per playlist under this page in the side pane (replacing the old ones)."""
        shell = self.props.shell
        self.remove_playlists()
        for p in playlists:
            child = GObject.new(PlaylistSource, shell=shell, name=p["title"], plugin=self.props.plugin,
                                query_model=RB.RhythmDBQueryModel.new_empty(shell.props.db),
                                entry_type=self.ctx.entry_type, icon=Gio.ThemedIcon.new("playlist-symbolic"))
            child.setup(self.ctx, p["id"])
            shell.append_display_page(child, self)
            self.children.append(child)
        if playlists:      # a row that has just gained its first children starts collapsed: open it
            shell.props.display_page_tree.toggle_expanded(self)
        self.sign.set_label("Sign out" if signed_in else "Sign in")

    def remove_playlists(self):
        for child in self.children:
            child.delete_thyself()
        self.children = []

    def on_sign_clicked(self, button):
        if button.get_label() == "Sign out":
            self.ctx.api.call("/signout", lambda answer: self.set_playlists([], signed_in=False), {})
            return self.status.set_text("Signed out.")
        return SignInDialog(self.props.shell.props.window, self.ctx.api, self.signed_in)

    def signed_in(self, playlists):
        self.set_playlists(playlists, signed_in=True)
        self.status.set_text(f"Signed in. Your {len(playlists)} playlists are in the side pane.")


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
        self.api = Api(self.helper)
        self.thumbs = {}       # song address -> cover picture address
        self.art = RB.ExtDB(name="album-art")
        self.entry_type = db.entry_type_get_by_name("cloudmusic-ytmusic")
        if not self.entry_type:
            self.entry_type = YTMusicEntryType()
            db.register_entry_type(self.entry_type)
        self.source = GObject.new(YTMusicSource, shell=shell, name="YouTube Music", plugin=self,
                                  query_model=RB.RhythmDBQueryModel.new_empty(db), entry_type=self.entry_type,
                                  icon=Gio.ThemedIcon.new("folder-music-symbolic"))
        shell.register_entry_type_for_source(self.source, self.entry_type)
        self.source.setup(self)
        shell.append_display_page(self.source, RB.DisplayPageGroup.get_by_id("shared"))
        self.playing_changed = shell.props.shell_player.connect("playing-song-changed", self.on_playing_changed)
        log("ready, helper at port", (self.helper.base or "").split(":")[-1].split("/")[0])
        if os.environ.get("CLOUDMUSIC_SELFTEST"):
            import selftest
            selftest.run(self)

    def do_deactivate(self):
        shell = self.object
        shell.props.shell_player.disconnect(self.playing_changed)
        self.source.remove_playlists()
        shell.props.db.entry_delete_by_type(self.entry_type)
        shell.props.db.commit()
        self.source.delete_thyself()
        self.source = None
        self.helper.stop()

    def ours(self, entry):
        return entry is not None and entry.get_entry_type() == self.entry_type

    def prepare(self, entry):
        """Ask the helper to look a song up now, so it starts at once when it is played."""
        if self.ours(entry):
            self.api.call("/prepare/" + video_id(entry), lambda answer: None)

    def on_playing_changed(self, player, entry):
        if not self.ours(entry):
            return
        try:                                   # get the song after this one ready while this one plays
            page = player.get_playing_source()
            self.prepare(page.props.query_model.get_next_from_entry(entry) if page else None)
        except Exception as e:
            log("preparing next song:", e)
        thumb = self.thumbs.get(entry.get_string(RB.RhythmDBPropType.LOCATION))
        if thumb:                              # cover picture for the playing song
            try:
                key = RB.ExtDBKey.create_storage("album", entry.get_string(RB.RhythmDBPropType.ALBUM))
                key.add_field("artist", entry.get_string(RB.RhythmDBPropType.ARTIST))
                self.art.store_uri(key, RB.ExtDBSourceType.SEARCH, thumb.replace("w120-h120", "w544-h544"))
            except Exception as e:
                log("cover picture:", e)
