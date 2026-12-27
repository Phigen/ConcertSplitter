<div align="center">
  <img src="concertsplitter.png" alt="Logo ConcertSplitter" width="96" height="96">
  <h1>🎵 ConcertSplitter</h1>
  <p>Application de bureau Linux (GTK 3) pour télécharger des concerts en replay et les découper automatiquement en pistes audio avec pochette et métadonnées.</p>
  <p>Application construite avec l'aide de l'IA Gemini (Google).</p>
</div>

<p align="center">
  <img src="screenshot.png" alt="Aperçu de ConcertSplitter" width="800">
</p>

## 💡 Pourquoi ConcertSplitter ?
Transformer un concert diffusé en replay (Arte Concert, France.tv, YouTube...) en un véritable album audio nécessite habituellement de jongler entre **3 ou 4 outils différents** : un téléchargeur vidéo, un éditeur audio comme Audacity pour repérer les silences et découper les morceaux, puis un gestionnaire de tags comme Kid3 pour nommer les pistes et ajouter la pochette.

**ConcertSplitter réunit tout ce flux en une seule fenêtre native Linux :** vous collez le lien, vous vérifiez et ajustez les coupures à l'oreille, vous appliquez une pochette carrée et vous obtenez directement un dossier prêt pour votre lecteur audio ou votre autoradio.


## ✨ Fonctionnalités
- **Téléchargement & Maintenance autonome :** Télécharge automatiquement `yt-dlp` et `FFmpeg` au premier lancement sans configuration manuelle. En cas de blocage d'une plateforme (Arte, YouTube...), un bouton de réparation du moteur apparaît automatiquement.
- **Découpage intelligent :** Par chapitres intégrés ou par détection de silences (avec réglage du seuil et de la durée minimale des morceaux).
- **Prévisualisation, Édition & Calage précis :**
  - Ajustement au seconde près (**`-1s` / `+1s`**) du début et de la fin de chaque piste (idéal pour retirer un jingle d'introduction comme sur Arte ou les applaudissements de fin).
  - Pré-écoute audio instantanée du **début (8 s)** et de la **fin (5 s)** de chaque piste avant extraction.
  - Renommage par double-clic, importation d'une tracklist par copier-coller, fusion de segments consécutifs et suppression des pistes indésirables.
- **Pochette d'album (1:1) :** Récupération automatique de la vignette vidéo, recherche de pochettes officielles en ligne, collage direct depuis le presse-papiers ou sélection d'un fichier local (recadrage carré `800×800 px` intégré).
- **Traitement audio & Tags :** Fondu doux en début/fin de piste (`0,5 s`), normalisation du volume (EBU R128), export en MP3, FLAC, M4A ou Opus avec tags complets (Artiste, Album, Année, Piste).


## 🚀 Installation (Linux x86_64)
1. Téléchargez le fichier `ConcertSplitter-x86_64.AppImage` dans l'onglet **[Releases](../../releases)**.
2. Faites un clic droit sur le fichier > **Propriétés** > **Permissions** > cochez **Autoriser l'exécution du fichier comme un programme** (ou `chmod +x ConcertSplitter-x86_64.AppImage`).
3. Double-cliquez pour lancer l'application.

## 🛠️ Compiler soi-même l'AppImage
Sur Debian / Ubuntu / Linux Mint :
```bash
sudo apt install python3-gi gir1.2-gtk-3.0 python3-venv binutils
chmod +x build_appimage.sh
./build_appimage.sh

