#!/bin/bash
set -e

APP_NAME="ConcertSplitter"
VERSION="2.4.0"
SCRIPT_PY="concert_splitter.py"
ICON_PNG="concertsplitter.png"
ARCH=$(uname -m)

if [ ! -f "$SCRIPT_PY" ]; then
    echo "❌ Erreur : Le fichier '$SCRIPT_PY' est introuvable."
    exit 1
fi

echo "=== 1. Création de l'environnement de compilation ==="
rm -rf build_env
python3 -m venv --system-site-packages build_env
source build_env/bin/activate
pip install --upgrade pip -q
pip install pyinstaller -q

echo "=== 2. Compilation du binaire avec PyInstaller (--onedir) ==="
pyinstaller --onedir --windowed --exclude-module pkg_resources --exclude-module setuptools --name "$APP_NAME" "$SCRIPT_PY"
deactivate

echo "=== 3. Allègement & Compatibilité multi-distributions (Zorin, Mint, Ubuntu) ==="
INTERNAL_DIR="dist/${APP_NAME}/_internal"
rm -rf "${INTERNAL_DIR}/share/icons"
rm -rf "${INTERNAL_DIR}/share/themes"
rm -f "${INTERNAL_DIR}/gi_typelibs"/*4.0.typelib

rm -f "${INTERNAL_DIR}"/libglib-2.0.so*
rm -f "${INTERNAL_DIR}"/libgio-2.0.so*
rm -f "${INTERNAL_DIR}"/libgobject-2.0.so*
rm -f "${INTERNAL_DIR}"/libgmodule-2.0.so*
rm -f "${INTERNAL_DIR}"/libgthread-2.0.so*
rm -f "${INTERNAL_DIR}"/libgtk-3.so*
rm -f "${INTERNAL_DIR}"/libgdk-3.so*
rm -f "${INTERNAL_DIR}"/libgdk_pixbuf-2.0.so*
rm -f "${INTERNAL_DIR}"/libpango*.so*
rm -f "${INTERNAL_DIR}"/libcairo*.so*
rm -f "${INTERNAL_DIR}"/libharfbuzz*.so*
rm -f "${INTERNAL_DIR}"/libfontconfig*.so*
rm -f "${INTERNAL_DIR}"/libfreetype*.so*
rm -f "${INTERNAL_DIR}"/libstdc++.so*
rm -f "${INTERNAL_DIR}"/libgcc_s.so*
rm -f "${INTERNAL_DIR}"/libmount.so*
rm -f "${INTERNAL_DIR}"/libblkid.so*
rm -f "${INTERNAL_DIR}"/libselinux.so*
rm -f "${INTERNAL_DIR}"/libuuid.so*
rm -f "${INTERNAL_DIR}"/libffi.so*

echo "=== 4. Préparation de la structure AppDir ==="
rm -rf "${APP_NAME}.AppDir"
mkdir -p "${APP_NAME}.AppDir/usr"
cp -r "dist/${APP_NAME}" "${APP_NAME}.AppDir/usr/bin"

cat << 'APP_EOF' > "${APP_NAME}.AppDir/AppRun"
#!/bin/sh
HERE="$(dirname "$(readlink -f "${0}")")"
exec "${HERE}/usr/bin/ConcertSplitter" "$@"
APP_EOF
chmod +x "${APP_NAME}.AppDir/AppRun"

cat << DESK_EOF > "${APP_NAME}.AppDir/${APP_NAME}.desktop"
[Desktop Entry]
Type=Application
Name=ConcertSplitter
Comment=Téléchargeur et découpeur automatique de concerts audio
Exec=ConcertSplitter
Icon=concertsplitter
Categories=AudioVideo;Audio;
X-AppImage-Version=${VERSION}
DESK_EOF

if [ -f "$ICON_PNG" ]; then
    cp "$ICON_PNG" "${APP_NAME}.AppDir/concertsplitter.png"
    cp "$ICON_PNG" "${APP_NAME}.AppDir/usr/bin/concertsplitter.png"
fi

echo "=== 5. Récupération de appimagetool ==="
TOOL="appimagetool-${ARCH}.AppImage"
URL_HOST="https://github.com"
URL_PATH="/AppImage/appimagetool/releases/download/continuous/${TOOL}"
if [ ! -f "$TOOL" ]; then
    wget -q --show-progress "${URL_HOST}${URL_PATH}"
    chmod +x "$TOOL"
fi

echo "=== 6. Génération de l'AppImage finale ==="
OUTPUT_FILE="${APP_NAME}-${VERSION}-${ARCH}.AppImage"
rm -f "$OUTPUT_FILE"
ARCH="$ARCH" VERSION="$VERSION" ./"$TOOL" --appimage-extract-and-run "${APP_NAME}.AppDir" "$OUTPUT_FILE"

echo "=== 7. Nettoyage des fichiers temporaires ==="
rm -rf build dist build_env "${APP_NAME}.spec" "${APP_NAME}.AppDir" "$TOOL"

echo ""
ls -lh "$OUTPUT_FILE"
echo "🎉 Succès ! Votre paquet autonome versionné est prêt : $OUTPUT_FILE"
