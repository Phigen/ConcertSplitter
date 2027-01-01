#!/bin/sh
set -eu

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
cd "$SCRIPT_DIR"

VERSION=$(sed -n 's/^APP_VERSION = "\([^"]*\)"$/\1/p' concert_splitter.py)
if [ -z "$VERSION" ]; then
    echo "Erreur : impossible de lire APP_VERSION depuis concert_splitter.py." >&2
    exit 1
fi

PACKAGE_DIR=$(mktemp -d)
trap 'rm -rf "$PACKAGE_DIR"' EXIT HUP INT TERM

install -d \
    "$PACKAGE_DIR/DEBIAN" \
    "$PACKAGE_DIR/usr/bin" \
    "$PACKAGE_DIR/usr/share/concertsplitter" \
    "$PACKAGE_DIR/usr/share/applications" \
    "$PACKAGE_DIR/usr/share/icons/hicolor/512x512/apps"

install -m 0644 concert_splitter.py \
    "$PACKAGE_DIR/usr/share/concertsplitter/concert_splitter.py"
install -m 0644 concertsplitter.png \
    "$PACKAGE_DIR/usr/share/concertsplitter/concertsplitter.png"
install -m 0644 concertsplitter.png \
    "$PACKAGE_DIR/usr/share/icons/hicolor/512x512/apps/concertsplitter.png"

cat > "$PACKAGE_DIR/usr/bin/concertsplitter" <<'LAUNCHER'
#!/bin/sh
exec python3 /usr/share/concertsplitter/concert_splitter.py "$@"
LAUNCHER
chmod 0755 "$PACKAGE_DIR/usr/bin/concertsplitter"

cat > "$PACKAGE_DIR/DEBIAN/control" <<CONTROL
Package: concertsplitter
Version: ${VERSION}
Section: sound
Priority: optional
Architecture: all
Depends: python3, python3-gi, python3-gi-cairo, gir1.2-gtk-3.0, ffmpeg
Maintainer: ConcertSplitter
Description: Studio de découpage et d'extraction de concerts audio
CONTROL

cat > "$PACKAGE_DIR/usr/share/applications/concertsplitter.desktop" <<'DESKTOP'
[Desktop Entry]
Type=Application
Name=ConcertSplitter
Comment=Téléchargeur et découpeur automatique de concerts audio
Exec=/usr/bin/concertsplitter
Icon=concertsplitter
StartupWMClass=concertsplitter
Terminal=false
Categories=AudioVideo;Audio;AudioVideoEditing;
DESKTOP

dpkg-deb --root-owner-group --build "$PACKAGE_DIR" \
    "$SCRIPT_DIR/concertsplitter_${VERSION}_all.deb"
