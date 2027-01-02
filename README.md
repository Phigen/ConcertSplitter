<div align="center">
  <img src="concertsplitter.png" alt="Logo ConcertSplitter" width="96" height="96">
  <h1>ðŸŽµ ConcertSplitter v3.4.0</h1>
  <p>Application de bureau Linux (GTK 3) et Windows (PySide6), au design moderne avec onde sonore interactive pour tÃ©lÃ©charger des concerts en replay et les dÃ©couper automatiquement ou manuellement en pistes audio avec pochette et mÃ©tadonnÃ©es.</p>
</div>

<p align="center">
<img width="1197" height="823" alt="screenshot" src="https://github.com/user-attachments/assets/b7095a41-2755-43ba-b14a-6bb4f94a0ac7" />
</p>

https://github.com/user-attachments/assets/b4f6eda7-e84f-425b-88fe-75abd2b66b31

## ðŸ’¡ Pourquoi ConcertSplitter ?
Transformer un concert ou une Ã©mission musicale diffusÃ©e en replay (Arte Concert, France.tv, Taratata, YouTube...) en un vÃ©ritable album audio nÃ©cessite habituellement de jongler entre **3 ou 4 outils diffÃ©rents** : un tÃ©lÃ©chargeur vidÃ©o, un Ã©diteur audio comme Audacity pour repÃ©rer les silences et dÃ©couper les morceaux, puis un gestionnaire de tags comme Kid3 pour nommer les pistes et ajouter la pochette.

**ConcertSplitter rÃ©unit tout ce flux dans une seule fenÃªtre native :** vous collez le lien (ou ouvrez un fichier local), vous visualisez les silences et les discours sur l'onde sonore, vous ajustez ou dÃ©coupez les pistes directement Ã  la souris, vous appliquez une pochette carrÃ©e et vous obtenez un dossier prÃªt pour votre lecteur audio ou votre autoradio.

## âœ¨ FonctionnalitÃ©s

- **Interface moderne en vue scindÃ©e (Split-View) :** Panneau latÃ©ral dÃ©diÃ© aux rÃ©glages (source URL ou fichier local, dossier de sortie, mÃ©thode de dÃ©coupage, pochette, tags) et large espace de travail panoramique adaptatif dans une fenÃªtre native.

- **Onde sonore haute prÃ©cision & Ã‰dition directe Ã  la souris :**

  - Visualisation dÃ©taillÃ©e de l'amplitude sonore de tout le concert (jusqu'Ã  12 000 points d'Ã©chantillonnage) avec repÃ¨res verticaux de dÃ©coupe pour repÃ©rer instantanÃ©ment les silences, jingles et discours.

  - **Simple clic gauche :** SÃ©lectionne la piste correspondante dans le tableau.

  - **Glisser-dÃ©poser des bordures :** Ajuste prÃ©cisÃ©ment le dÃ©but ou la fin d'une piste avec une butÃ©e anti-chevauchement.

  - **Double-clic gauche :** Scinde la piste en deux Ã  l'endroit exact du curseur, ou crÃ©e une piste dans une zone vide.

  - **Clic droit :** Supprime instantanÃ©ment le segment sous le curseur (idÃ©al pour retirer les interviews, discours ou applaudissements).

  - **Clic molette :** Lance une prÃ©-Ã©coute de 8 secondes Ã  l'emplacement du curseur.

  - **Zoom de l'onde sonore :** mode `ðŸ” Zoom piste` autour du segment sÃ©lectionnÃ© (`Â±10 s`), zoom fluide avec `Ctrl` + molette et dÃ©filement horizontal avec `Shift` + molette. En lecture continue, le curseur reste suivi dans la vue zoomÃ©e.

    - **MagnÃ©tisme sur les silences :** l'aimantation des bornes et des dÃ©coupes vers les creux proches peut Ãªtre dÃ©sactivÃ©e en maintenant `Alt`.

- **Historique d'annulation (`â†© Annuler` / `Ctrl + Z`) :** Revenez en arriÃ¨re Ã  tout moment (jusqu'Ã  30 opÃ©rations) en cas de coupure ou de suppression involontaire.

- **DÃ©coupage automatique ou manuel :**

  - Par chapitres intÃ©grÃ©s (si aucun chapitre n'est disponible, une piste globale est crÃ©Ã©e et reste entiÃ¨rement Ã©ditable sur l'onde).

  - Par dÃ©tection de silences (avec rÃ©glage du seuil en dB, de la durÃ©e de silence et de la durÃ©e minimale des morceaux).

- **TÃ©lÃ©chargement, Maintenance & ContrÃ´le :** TÃ©lÃ©charge automatiquement `yt-dlp` et `FFmpeg` au premier lancement sans configuration manuelle. Le bouton **Â« â¹ ArrÃªter l'analyse Â»** interrompt le groupe de processus complet, y compris les sous-processus, sur les trÃ¨s gros fichiers. Le bouton de rÃ©paration permet de remettre Ã  jour le moteur en cas de blocage d'une plateforme.

- **Ã‰dition fine & PrÃ©-Ã©coute audio :**

  - Modification directe des horaires (`DÃ©but` / `Fin`) par double-clic (`MM:SS` ou `HH:MM:SS`) ou via les boutons **`-1s` / `+1s`**.

  - Raccourcis de calage rapide **`I` / `O`** (*In* / *Out*) pour ajuster instantanÃ©ment le dÃ©but ou la fin de la piste sÃ©lectionnÃ©e Ã  la position du curseur, avec butÃ©e anti-chevauchement.

  - Outil **`âœ‚ï¸ Scinder`** avec curseur visuel, rÃ©glage par glissiÃ¨re et prÃ©-Ã©coute **Avant / AprÃ¨s (5 s)**.

  - PrÃ©-Ã©coute du **dÃ©but (8 s)**, de la **fin (5 s)** ou lecture continue depuis le dernier emplacement cliquÃ©, avec curseur de lecture animÃ©. La touche `T` joue les derniÃ¨res secondes d'une piste puis le dÃ©but de la suivante.

  - Renommage par double-clic ou avec `F2`, Ã©dition en cascade avec `Tab` / `Shift+Tab`, import intelligent de tracklists/setlists par copier-coller, fusion de segments consÃ©cutifs et suppression via le bouton ou la touche `Suppr`.

  - Recherche de setlists Setlist.fm intÃ©grÃ©e Ã  la fenÃªtre de collage ; les titres numÃ©rotÃ©s et leurs sous-lignes sont regroupÃ©s et les Ã©lÃ©ments d'interface parasites nettoyÃ©s automatiquement.

  - PrÃ©-Ã©coutes protÃ©gÃ©es contre les chevauchements ; la lecture continue utilise le streaming audio sans crÃ©er de gros fichier temporaire.

  - Les champs Artiste, Album et AnnÃ©e sont prÃ©-remplis Ã  partir du nom du fichier, du titre vidÃ©o ou des mÃ©tadonnÃ©es yt-dlp lorsqu'elles sont disponibles.

- **Rognage automatique des intros et applaudissements :** Depuis le menu contextuel (clic droit sur le tableau des pistes), rognez les pistes sÃ©lectionnÃ©es, y compris en sÃ©lection multiple. Les transitions sonores sont dÃ©tectÃ©es avec une marge de respiration de `0,3 s`.

- **Menu principal (`â‹®`) dans la barre de titre :** AccÃ¨s Ã  la fenÃªtre complÃ¨te des **Raccourcis clavier (`Ctrl + ?`)**, au dÃ©pÃ´t GitHub et Ã  la fenÃªtre *Ã€ propos*.

- **Pochette d'album (1:1) :** RÃ©cupÃ©ration automatique de la vignette vidÃ©o, recherche iTunes, accÃ¨s Ã  Google Images, collage multiple depuis le presse-papiers ou sÃ©lection d'un fichier local. Les miniatures restent dans la galerie de recherche et l'aperÃ§u se recadre par glisser-dÃ©poser et Ã  la molette avant l'application.

- **Traitement audio & Tags :** Fondu doux en dÃ©but/fin de piste (`0,5 s`), normalisation du volume (EBU R128) et prÃ©rÃ©glages de mastering **Original**, **ClartÃ© Live** et **Dynamique Radio**, appliquÃ©s Ã  l'export comme en prÃ©-Ã©coute. Export en MP3, FLAC, M4A ou Opus avec tags complets (Artiste, Album, AnnÃ©e, Piste), ou copie directe sans rÃ©-encodage.

  - Les pochettes sont intÃ©grÃ©es aux fichiers MP3, M4A et FLAC.

  - Les fichiers sont d'abord Ã©crits dans un emplacement temporaire, puis publiÃ©s de maniÃ¨re atomique pour Ã©viter les sorties incomplÃ¨tes en cas d'erreur.

  - Un bouton **Â« Ouvrir le dossier Â»** permet d'accÃ©der directement au rÃ©sultat.

## ðŸªŸ Windows (PySide6)

### TÃ©lÃ©chargement direct

TÃ©lÃ©chargez l'exÃ©cutable autonome **`ConcertSplitter.exe`** depuis la page [Releases GitHub](https://github.com/Phigen/ConcertSplitter/releases). Cette version PyInstaller se lance sans installation sÃ©parÃ©e de Python.

### Installation et lancement depuis les sources

Avec Python installÃ©, crÃ©ez un environnement virtuel, installez les dÃ©pendances et lancez l'application :

```powershell
python -m venv .venv-win
.\.venv-win\Scripts\Activate.ps1
pip install -r requirements.txt
python main.py
```

### Compiler l'exÃ©cutable autonome

Installez PyInstaller, puis lancez cette commande depuis la racine du dÃ©pÃ´t :

```powershell
pip install pyinstaller
pyinstaller --noconfirm --clean --onefile --windowed --name="ConcertSplitter" --icon="concertsplitter.png" --add-data="concertsplitter.png;." main.py
```

Au premier lancement, ConcertSplitter tÃ©lÃ©charge automatiquement les binaires nÃ©cessaires : `yt-dlp.exe`, `FFmpeg` (`ffmpeg.exe`, `ffprobe.exe`, `ffplay.exe`) et `Deno`.

La version Linux GTK 3 reste disponible dans `concert_splitter.py`; les mÃ©thodes d'installation Linux sont dÃ©crites ci-dessous.

## ðŸš€ Installation (Linux x86_64)

### PrÃ©requis systÃ¨me (binaire prÃ©compilÃ©)
* **Architecture :** PC 64 bits (`x86_64` / AMD64).
* **Distribution Linux compatible :** Toute distribution utilisant **`GLIBC 2.39` ou supÃ©rieur** et **GTK 3**, notamment :
  * **Ubuntu** 24.04 LTS ou plus rÃ©cent
  * **Linux Mint** 22 ou plus rÃ©cent
  * **Zorin OS** 18 ou plus rÃ©cent
  * **Debian** 13 (Trixie) ou plus rÃ©cent
  * **Fedora** 40 ou plus rÃ©cent / **Arch Linux**

## Installation

Trois mÃ©thodes sont disponibles selon votre distribution Linux :

### 1. Paquet Debian / Ubuntu / Linux Mint / Zorin OS (`.deb` â€” recommandÃ©)
1. TÃ©lÃ©chargez **`concertsplitter_3.4.0_all.deb`** depuis la page [Releases](https://github.com/Phigen/ConcertSplitter/releases).
2. Double-cliquez sur le fichier tÃ©lÃ©chargÃ© pour l'ouvrir avec votre logithÃ¨que, ou installez-le en ligne de commande (les dÃ©pendances systÃ¨me sont installÃ©es automatiquement) :
   ```bash
   sudo apt install ./concertsplitter_3.4.0_all.deb
   ```
3. Lancez ConcertSplitter depuis le menu Son et vidÃ©o (ou via la commande concertsplitter).

### 2. ExÃ©cutable portable universel (AppImage â€” sans installation)

1. TÃ©lÃ©chargez ConcertSplitter-3.4.0-x86_64.AppImage depuis la page Releases.
2. Rendez le fichier exÃ©cutable et lancez-le :
   ```bash
    chmod +x ConcertSplitter-3.4.0-x86_64.AppImage
    ./ConcertSplitter-3.4.0-x86_64.AppImage
    ```
3. Cliquez sur le bouton ðŸ“Œ Menu en haut de la fenÃªtre pour intÃ©grer automatiquement l'application et son icÃ´ne dans le menu de votre bureau.

### 3. Depuis les sources (Python 3)

Le script `build_appimage.sh` fonctionne sur toutes les distributions Linux 64 bits (y compris les versions plus anciennes comme Ubuntu 22.04 ou Linux Mint 21) Ã  condition d'installer au prÃ©alable les bibliothÃ¨ques GTK 3 et Python :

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

## CrÃ©dits & DÃ©veloppement

CrÃ©Ã© par **Phigen**, avec l'assistance de Google Gemini et de GitHub Copilot.
