#!/bin/bash
# Installs the plugin for the current user: Python libraries into .venv/, then a link
# from Rhythmbox's plugin folder to this one, then switches the plugin on.
set -e
cd "$(dirname "$0")"
[ -x .venv/bin/python ] || python3 -m venv .venv
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q --upgrade -r requirements.txt
mkdir -p ~/.local/share/rhythmbox/plugins
ln -sfn "$PWD/cloudmusic" ~/.local/share/rhythmbox/plugins/cloudmusic
python3 - <<'EOF'
from gi.repository import Gio
s = Gio.Settings.new("org.gnome.rhythmbox.plugins")
active = list(s.get_strv("active-plugins"))
if "cloudmusic" not in active:
    s.set_strv("active-plugins", active + ["cloudmusic"])
    Gio.Settings.sync()
EOF
echo "Installed. Restart Rhythmbox and look for 'YouTube Music' in the side pane."
