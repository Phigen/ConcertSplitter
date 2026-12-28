<div align="center">
  <img src="concertsplitter.png" alt="Logo ConcertSplitter" width="96" height="96">
  <h1>🎵 ConcertSplitter</h1>
  <p>Application de bureau Linux (GTK 3) au design moderne avec onde sonore interactive et curseur de lecture animé pour télécharger des concerts en replay et les découper automatiquement ou manuellement en pistes audio avec pochette et métadonnées.</p>
</div>

<p align="center">
  <img src="screenshot.png" alt="Aperçu de ConcertSplitter v2.1.0" width="850">
</p>

## 💡 Pourquoi ConcertSplitter ?
Transformer un concert ou une émission musicale diffusée en replay (Arte Concert, France.tv, Taratata, YouTube...) en un véritable album audio nécessite habituellement de jongler entre **3 ou 4 outils différents** : un téléchargeur vidéo, un éditeur audio comme Audacity pour repérer les silences et découper les morceaux, puis un gestionnaire de tags comme Kid3 pour nommer les pistes et ajouter la pochette.

**ConcertSplitter réunit tout ce flux en une seule fenêtre native Linux :** vous collez le lien (ou ouvrez un fichier local), vous visualisez les silences et les discours sur l'onde sonore, vous écoutez et placez vos repères directement à la souris, vous appliquez une pochette carrée et vous obtenez un dossier prêt pour votre lecteur audio ou votre autoradio.

## ✨ Fonctionnalités
- **Interface moderne en vue scindée (Split-View) :** Panneau latéral dédié aux réglages (source, méthode de découpage, pochette, tags) et large espace de travail panoramique adaptatif (mode fenêtré et plein écran).
- **Onde sonore haute précision, Curseur animé & Édition à la souris :**
  - Visualisation détaillée de l'amplitude sonore de tout le concert (jusqu'à 12 000 points d'échantillonnage) avec repères verticaux de découpe pour repérer instantanément les silences, jingles et discours.
  - **Repère visuel & Curseur de lecture animé en temps réel :** Un simple clic pose un repère doré sur l'onde ; le bouton **`▶ Curseur (8s)`** (ou un clic molette) lance l'écoute depuis ce point avec un curseur vert émeraude qui défile au rythme de la musique.
  - **Glisser-déposer des bordures :** Déplacez manuellement les limites de début et de fin d'une piste directement sur l'onde sonore (avec butée anti-chevauchement et mise à jour en direct des horaires et tags).
  - **Double-clic gauche :** Scinde la piste en deux à l'endroit exact du curseur (numérotation automatique propre `Piste 01`, `Piste 02`...), ou recrée une piste dans une zone vide.
  - **Clic droit :** Supprime instantanément le segment sous le curseur (idéal pour retirer les interviews, discours ou applaudissements).
  - **Mode `🔍 Zoom piste` :** Agrandissement haute finesse autour de la piste sélectionnée (`±10 s`), verrouillé pendant vos clics de repérage et d'écoute pour un calage chirurgical.
- **Historique d'annulation (`↩ Annuler` / `Ctrl + Z`) :** Revenez en arrière à tout moment (jusqu'à 30 opérations) en cas de coupure, déplacement ou suppression involontaire.
- **Découpage automatique ou manuel :**
  - Par chapitres intégrés (bascule automatiquement en mode découpage manuel sur l'onde si la vidéo n'a pas de chapitres).
  - Par détection de silences (avec réglage du seuil en dB, de la durée de silence et de la durée minimale des morceaux).
- **Téléchargement, Maintenance & Contrôle :** Télécharge automatiquement `yt-dlp` et `FFmpeg` au premier lancement sans configuration manuelle. Bouton **« ⏹ Arrêter l'analyse »** pour interrompre immédiatement le traitement sur un très gros fichier, et bouton de réparation du moteur en cas de blocage d'une plateforme.
- **Édition fine & Pré-écoute audio :**
  - Modification directe des horaires (`Début` / `Fin`) par double-clic (`MM:SS` ou `HH:MM:SS`) ou via les boutons **`-1s` / `+1s`**.
  - Outil **`✂️ Scinder`** avec curseur visuel et pré-écoute **Avant / Après (5 s)**, plus pré-écoute du **début (8 s)** et de la **fin (5 s)** de chaque piste.
  - Renommage par double-clic, importation d'une tracklist par copier-coller et fusion de segments consécutifs.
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
1. Téléchargez le fichier **`ConcertSplitter-2.1.0-x86_64.AppImage`** (~34 Mo) dans l'onglet **[Releases](../../releases)**.
2. Faites un clic droit sur le fichier > **Propriétés** > **Permissions** > cochez **Autoriser l'exécution du fichier comme un programme** (ou via le terminal : `chmod +x ConcertSplitter-2.1.0-x86_64.AppImage`).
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
