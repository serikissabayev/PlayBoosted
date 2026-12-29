#!/usr/bin/env bash
# Builds a standalone folder and a .deb package for Ubuntu/Debian (amd64).
# Needs: python3, python3-venv, dpkg-deb (package dpkg). Result: PlayBoosted_<version>_amd64.deb
set -e
cd "$(dirname "$(readlink -f "$0")")"
VENV="${XDG_DATA_HOME:-$HOME/.local/share}/PlayBoosted/venv-build"
VERSION=$(python3 -c "import re;print(re.search(r'APP_VERSION\s*=\s*\"([^\"]+)\"',open('gameboost/config.py').read()).group(1))")

[ -x "$VENV/bin/python" ] || { python3 -m venv "$VENV" || { echo "sudo apt install python3-venv"; exit 1; }; }
"$VENV/bin/python" -m pip install --upgrade pip >/dev/null
"$VENV/bin/python" -m pip install -r requirements.txt pyinstaller

rm -rf build dist
"$VENV/bin/python" -m PyInstaller --noconfirm --clean --windowed --onedir --contents-directory lib \
  --name PlayBoosted --add-data "gameboost/ui/fonts:gameboost/ui/fonts" --add-data "gameboost/ui/app_icon.png:gameboost/ui" --add-data "gameboost/ui/assets:gameboost/ui/assets" main.py

PKG="build/deb/playboosted_${VERSION}_amd64"
rm -rf "$PKG"
mkdir -p "$PKG/DEBIAN" "$PKG/opt/playboosted" "$PKG/usr/bin" "$PKG/usr/share/applications" \
         "$PKG/usr/share/icons/hicolor/256x256/apps" "$PKG/usr/share/doc/playboosted"
cp -a dist/PlayBoosted/. "$PKG/opt/playboosted/"
cp -r legal/*.txt legal/licenses "$PKG/usr/share/doc/playboosted/"
rm -f "$PKG/usr/share/doc/playboosted/licenses/"{pywin32,PresentMon,Mesa}.txt   # Windows only
cp packaging/linux/playboosted.desktop "$PKG/usr/share/applications/playboosted.desktop"
cp packaging/linux/playboosted.png "$PKG/usr/share/icons/hicolor/256x256/apps/playboosted.png"
cat > "$PKG/usr/bin/playboosted" <<'LAUNCH'
#!/bin/sh
# X11/XWayland: the overlay stays on top and the global hotkey works
if [ -n "$DISPLAY" ] && [ -z "$QT_QPA_PLATFORM" ]; then export QT_QPA_PLATFORM=xcb; fi
exec /opt/playboosted/PlayBoosted "$@"
LAUNCH
# root helper: GPU overclock and CPU limit without running the whole app as root and without a password prompt
mkdir -p "$PKG/usr/share/polkit-1/actions"
cp packaging/linux/pb-helper packaging/linux/pb-setup "$PKG/opt/playboosted/"
cp packaging/linux/com.playboosted.helper.policy "$PKG/usr/share/polkit-1/actions/com.playboosted.helper.policy"
chmod 644 "$PKG/usr/share/polkit-1/actions/com.playboosted.helper.policy"
chmod 755 "$PKG/usr/bin/playboosted" "$PKG/opt/playboosted/PlayBoosted" "$PKG/opt/playboosted/pb-helper" "$PKG/opt/playboosted/pb-setup"
SIZE=$(du -sk "$PKG" | cut -f1)
cat > "$PKG/DEBIAN/control" <<CTRL
Package: playboosted
Version: ${VERSION}
Section: utils
Priority: optional
Architecture: amd64
Installed-Size: ${SIZE}
Depends: libc6, libxcb-cursor0, libxkbcommon-x11-0, libegl1, libgl1, libx11-6
Recommends: power-profiles-daemon, pkexec | policykit-1
Suggests: nvidia-utils-535 | nvidia-utils
Maintainer: PlayBoosted <support@example.com>
Description: Game power mode switcher with sensors and FPS overlay
 Detects running games (including Steam/Proton), switches the power profile
 for the duration of the game, shows GPU/CPU sensors and an overlay.
CTRL
cat > "$PKG/DEBIAN/postrm" <<'POSTRM'
#!/bin/sh
set -e
if [ "$1" = "purge" ] || [ "$1" = "remove" ]; then
  update-desktop-database -q /usr/share/applications 2>/dev/null || true
  # ThinkPad: parameter written when the user enabled fan control from the app
  rm -f /etc/modprobe.d/playboosted-thinkpad.conf
  if [ -f /etc/modprobe.d/playboosted-amdgpu.conf ]; then
    rm -f /etc/modprobe.d/playboosted-amdgpu.conf
    update-initramfs -u >/dev/null 2>&1 || true
  fi
fi
exit 0
POSTRM
chmod 755 "$PKG/DEBIAN/postrm"
dpkg-deb --build --root-owner-group "$PKG" "PlayBoosted_${VERSION}_amd64.deb"
echo; echo "DONE: PlayBoosted_${VERSION}_amd64.deb   Install: sudo apt install ./PlayBoosted_${VERSION}_amd64.deb"
