"""Developer check, run by ../selftest.sh inside a throwaway Rhythmbox. Not used in normal running.

Searches, opens a public playlist as a side-pane entry, plays its first song, skips to the
next one (which should start at once because it was prepared), and submits junk to the
sign-in dialog (which must be refused). Each step prints a "cloudmusic: selftest ..." line.
"""
import os
import sys

from gi.repository import GLib


def log(*a):
    print("cloudmusic: selftest", *a, file=sys.stderr, flush=True)


def after(seconds, fn):
    def once():
        fn()
        return False
    GLib.timeout_add_seconds(seconds, once)


def run(plugin):
    player = plugin.object.props.shell_player
    main = plugin.source

    def position():
        try:
            return player.get_playing_time()[1]
        except GLib.Error:
            return None

    def open_playlist(found):
        log("search found", found, "songs")
        main.set_playlists([{"id": os.environ["CLOUDMUSIC_SELFTEST_PLAYLIST"], "title": "Selftest playlist"}], signed_in=False)
        child = main.children[0]
        plugin.object.props.display_page_tree.select(child)   # opening it loads its songs

        def play():
            model = child.props.query_model
            log("playlist entry opened by selecting it:", child.loaded, "and shows", len(model), "songs")
            if not len(model):
                return
            player.play_entry(model[0][0], child)
            after(12, lambda: (log("first song position:", position(), "s"), player.do_next()))
            after(16, lambda: log("next song position 4 s after skipping:", position(), "s"))
        after(6, play)

    def dialog():
        d = main.on_sign_clicked(main.sign)
        d.headers.get_buffer().set_text("accept: */*")
        d.on_use_headers(None)
        after(4, lambda: (log("dialog says:", d.message.get_text()), d.destroy()))

    after(3, lambda: main.run_search(os.environ["CLOUDMUSIC_SELFTEST"], open_playlist))
    after(30, dialog)
