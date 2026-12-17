# Rhythmbox cloud music

A Rhythmbox plugin that adds a **YouTube Music** page to the side pane: search for a song, artist or album and play the results like any other track (pause, seek, next, cover picture, media keys).

## Your playlists

Press **Sign in** on the YouTube Music page. There are two ways, both explained in the dialog:

- **Copy from your browser**: copy the request headers of a signed-in music.youtube.com tab and paste them in. About 2 minutes; lasts about 2 years.
- **Google sign-in code**: uses your own Google Cloud client ID and secret, then you approve a code on Google's page. About 10 minutes the first time.

After signing in, a playlist picker appears next to the search box (Liked Music included). **Sign out** forgets everything.

Sign-in details are saved in `~/.config/rhythmbox-cloudmusic/`, readable only by you, and are only ever sent to Google.

## Install

```bash
./install.sh
```

Then restart Rhythmbox. Needs Rhythmbox 3.4+, Python 3 and Node.js (used by yt-dlp to read YouTube's player).

To remove it: untick **Cloud Music** under Rhythmbox's Plugins, and delete `~/.local/share/rhythmbox/plugins/cloudmusic`.

## How it works

- `cloudmusic/cloudmusic.py` is the plugin Rhythmbox loads. It draws the page and creates song entries.
- `cloudmusic/helper.py` is a small background program the plugin starts with the project's own Python (`.venv`). It searches with `ytmusicapi`, finds each song's audio with `yt-dlp`, and passes the audio to Rhythmbox over `127.0.0.1`. It stops when Rhythmbox closes.
- A song takes about 5 seconds to start, which is the time YouTube needs to hand out the audio address.

If playback stops working after a YouTube change, run `./install.sh` again: it updates `yt-dlp`.

## Developer check

```bash
CLOUDMUSIC_SELFTEST="daft punk" rhythmbox -n --dry-run
```

opens a second, throwaway Rhythmbox and prints how many songs the search found. Add `CLOUDMUSIC_SELFTEST_PLAY=1` to also play the first one muted (this sets Rhythmbox's saved volume to 0; turn it back up afterwards), or `CLOUDMUSIC_SELFTEST_DIALOG=1` to open the sign-in dialog and check that a junk sign-in is refused.

## Not supported

- **Apple Music and Amazon Music.** Both only hand out encrypted (DRM) audio, which Rhythmbox cannot play, and this project does not break DRM.
- **Uploads and editing playlists.** Signed-in use is read-only: it lists and plays your playlists.

This uses unofficial access to YouTube Music, for personal listening. It may break when YouTube changes things, and it is not endorsed by Google.
