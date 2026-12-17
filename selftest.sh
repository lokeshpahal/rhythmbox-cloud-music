#!/bin/bash
# Developer check: runs the plugin in a throwaway Rhythmbox that has its own settings and
# is muted, so your real Rhythmbox, its volume and your sign-in are not touched.
# Prints one "cloudmusic: selftest ..." line per step; see cloudmusic/selftest.py.
cd "$(dirname "$0")"
T=$(mktemp -d)
mkdir -p "$T/glib-2.0/settings"
cat > "$T/glib-2.0/settings/keyfile" <<EOF
[org/gnome/rhythmbox/plugins]
active-plugins=['cloudmusic']

[org/gnome/rhythmbox/player]
volume=0.0
EOF
XDG_CONFIG_HOME="$T" GSETTINGS_BACKEND=keyfile \
CLOUDMUSIC_SELFTEST="${1:-daft punk}" \
CLOUDMUSIC_SELFTEST_PLAYLIST="${2:-RDCLAK5uy_kmPRjHDECIcuVwnKsx2Ng7fyNgFKWNJFs}" \
timeout 42 rhythmbox -n --dry-run --rhythmdb-file="$T/db.xml" --playlists-file="$T/playlists.xml" 2>&1 \
  | grep --line-buffered -E "cloudmusic|Traceback|Error|^  File"
rm -rf "$T"
