<div align="center">
  <img src="concertsplitter.png" alt="Logo ConcertSplitter" width="96" height="96">
  <h1>🎵 ConcertSplitter</h1>
  <p>Application de bureau Linux (GTK 3) au design moderne avec onde sonore interactive pour télécharger des concerts en replay et les découper automatiquement en pistes audio avec pochette et métadonnées.</p>
</div>

<p align="center">
  <img src="screenshot.png" alt="Aperçu de ConcertSplitter v2.0.0" width="850">
</p>

## 💡 Pourquoi ConcertSplitter ?
Transformer un concert diffusé en replay (Arte Concert, France.tv, YouTube...) en un véritable album audio nécessite habituellement de jongler entre **3 ou 4 outils différents** : un téléchargeur vidéo, un éditeur audio comme Audacity pour repérer les silences et découper les morceaux, puis un gestionnaire de tags comme Kid3 pour nommer les pistes et ajouter la pochette.

**ConcertSplitter réunit tout ce flux en une seule fenêtre native Linux :** vous collez le lien, vous visualisez les silences sur l'onde sonore, vous ajustez les coupures à l'oreille, vous appliquez une pochette carrée et vous obtenez directement un dossier prêt pour votre lecteur audio ou votre autoradio.

## ✨ Fonctionnalités
- **Interface moderne en vue scindée (Split-View) :** Panneau latéral dédié aux réglages (source, méthode de découpage, pochette, tags) et large espace de travail panoramique adaptatif (fenêtré ou plein écran).
- **Onde sonore interactive & Zoom piste :**
  - Visualisation en temps réel de l'amplitude sonore de tout le concert avec repères verticaux de découpe pour repérer instantanément les silences et les applaudissements.
  - **Navigation et découpe directe à la souris :** Simple clic pour sélectionner une piste, double-clic pour la couper en deux à l'endroit exact du curseur.
  - **Mode `🔍 Zoom piste` :** Agrandissement instantané autour de la piste sélectionnée (`±10 s`) pour un calage au pixel près.
- **Téléchargement & Maintenance autonome :** Télécharge automatiquement `yt-dlp` et `FFmpeg` au premier lancement sans configuration manuelle. En cas de blocage d'une plateforme, un bouton de réparation du moteur apparaît automatiquement.
- **Découpage intelligent :** Par chapitres intégrés ou par détection de silences (avec réglage du seuil et de la durée minimale des morceaux).
- **Édition & Calage chirurgical :**
  - **Édition directe des horaires (`Début` / `Fin`) :** Double-cliquez sur n'importe quel minutage dans le tableau pour le modifier au clavier (`MM:SS` ou `HH:MM:SS`), ou utilisez les boutons **`-1s` / `+1s`**.
  - **Outil Scinder (`✂️ Scinder`) :** Coupez facilement une piste en deux morceaux avec curseur visuel et pré-écoute **Avant / Après (5 s)**.
  - **Pré-écoute audio instantanée :** Écoutez le **début (8 s)** ou la **fin (5 s)** de chaque piste avant l'exportation.
  - Renommage par double-clic, importation d'une tracklist par copier-coller, fusion de segments consécutifs et suppression des pistes indésirables.
- **Pochette d'album (1:1) :** Récupération automatique de la vignette vidéo, recherche de pochettes officielles en ligne, collage direct depuis le presse-papiers ou sélection d'un fichier local (recadrage carré `800×800 px` intégré).
- **Traitement audio & Tags :** Fondu doux en début/fin de piste (`0,5 s`), normalisation du volume (EBU R128), export en MP3, FLAC, M4A ou Opus avec tags complets (Artiste, Album, Année, Piste).

## 🚀 Installation (Linux x86_64)

### Prérequis système (binaire précompilé)
* **Architecture :** PC 64 bits (`x86_64` / AMD64).
* **Distribution Linux compatible :** Toute distribution utilisant **`GLIBC 2.39` ou supérieur** et **GTK 3**, notamment :
  * **Ubuntu** 24.04 LTS ou plus récent
  * **Linux Mint** 22 ou plus récent
  * **Zorin OS** 18 ou plus récent
  * **Debian** 13 (Trixie) ou plus récent
  * **Fedora** 40 ou plus récent / **Arch Linux**

### Étapes d'installation
1. Téléchargez le fichier **`ConcertSplitter-2.0.0-x86_64.AppImage`** (~34 Mo) dans l'onglet **[Releases](../../releases)**.
2. Faites un clic droit sur le fichier > **Propriétés** > **Permissions** > cochez **Autoriser l'exécution du fichier comme un programme** (ou via le terminal : `chmod +x ConcertSplitter-2.0.0-x86_64.AppImage`).
3. Double-cliquez sur le fichier pour lancer l'application.

## 🛠️ Compiler soi-même l'AppImage

Le script `build_appimage.sh` fonctionne sur toutes les distributions Linux 64 bits (y compris les versions plus anciennes comme Ubuntu 22.04 ou Linux Mint 21) à condition d'installer au préalable les bibliothèques GTK 3 et Python :

* **Debian / Ubuntu / Linux Mint / Zorin OS :**
  ```bash
  sudo apt install python3-gi gir1.2-gtk-3.0 python3-venv binutils wget
  ```
* **Fedora :**
  ```bash
  sudo dnf install python3-gobject gtk3 binutils wget
  ```
* **Arch Linux / Manjaro :**
  ```bash
  sudo pacman -S python-gobject gtk3 binutils wget
  ```

Lancez ensuite la compilation :
```bash
chmod +x build_appimage.sh
./build_appimage.sh
```

