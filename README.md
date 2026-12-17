# Rhythmbox cloud music

A Rhythmbox plugin that adds a **YouTube Music** page to the side pane: search for a song, artist or album and play the results like any other track (pause, seek, next, cover picture, media keys).

## Your playlists

Press **Sign in** on the YouTube Music page. There are two ways, both explained in the dialog:

- **Copy from your browser**: copy the request headers of a signed-in music.youtube.com tab and paste them in. About 2 minutes; lasts about 2 years.
- **Google sign-in code**: uses your own Google Cloud client ID and secret, then you approve a code on Google's page. About 10 minutes the first time.

After signing in, each of your playlists (Liked Music included) appears as its own entry under **YouTube Music** in the side pane. A playlist's songs load the first time you open it; **Refresh** reloads them. **Sign out** forgets everything.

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
- YouTube needs about 5 seconds to hand out a song's audio address. To hide that wait, the helper looks up the next song in the list while the current one plays, and any song you single-click, so those start in about a second. Only a song you double-click cold has the full wait.

If playback stops working after a YouTube change, run `./install.sh` again: it updates `yt-dlp`.

## Developer check

```bash
./selftest.sh
```

opens a second, throwaway Rhythmbox with its own settings (muted, signed out) for about 40 seconds, so your real Rhythmbox, its volume and your sign-in are not touched. It searches, opens a public playlist from the side pane, plays a song, skips to the next, and checks that a junk sign-in is refused, printing one line per step.

## Not supported

- **Apple Music and Amazon Music.** Both only hand out encrypted (DRM) audio, which Rhythmbox cannot play, and this project does not break DRM.
- **Uploads and editing playlists.** Signed-in use is read-only: it lists and plays your playlists.

This uses unofficial access to YouTube Music, for personal listening. It may break when YouTube changes things, and it is not endorsed by Google.
