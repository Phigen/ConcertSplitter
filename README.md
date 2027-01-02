<div align="center">
  <img src="concertsplitter.png" alt="Logo ConcertSplitter" width="96" height="96">
  <h1>🎵 ConcertSplitter v3.4.0</h1>
  <p>Application de bureau Linux (GTK 3), Windows et macOS (PySide6), au design moderne avec onde sonore interactive pour télécharger des concerts en replay et les découper automatiquement ou manuellement en pistes audio avec pochette et métadonnées.</p>
</div>

<p align="center">
<img width="1197" height="823" alt="screenshot" src="https://github.com/user-attachments/assets/b7095a41-2755-43ba-b14a-6bb4f94a0ac7" />
</p>

https://github.com/user-attachments/assets/b4f6eda7-e84f-425b-88fe-75abd2b66b31

## 💡 Pourquoi ConcertSplitter ?
Transformer un concert ou une émission musicale diffusée en replay (Arte Concert, France.tv, Taratata, YouTube...) en un véritable album audio nécessite habituellement de jongler entre **3 ou 4 outils différents** : un téléchargeur vidéo, un éditeur audio comme Audacity pour repérer les silences et découper les morceaux, puis un gestionnaire de tags comme Kid3 pour nommer les pistes et ajouter la pochette.

**ConcertSplitter réunit tout ce flux dans une seule fenêtre native :** vous collez le lien (ou ouvrez un fichier local), vous visualisez les silences et les discours sur l'onde sonore, vous ajustez ou découpez les pistes directement à la souris, vous appliquez une pochette carrée et vous obtenez un dossier prêt pour votre lecteur audio ou votre autoradio.

## ✨ Fonctionnalités

- **Interface moderne en vue scindée (Split-View) :** Panneau latéral dédié aux réglages (source URL ou fichier local, dossier de sortie, méthode de découpage, pochette, tags) et large espace de travail panoramique adaptatif dans une fenêtre native.

- **Onde sonore haute précision & Édition directe à la souris :**

  - Visualisation détaillée de l'amplitude sonore de tout le concert (jusqu'à 12 000 points d'échantillonnage) avec repères verticaux de découpe pour repérer instantanément les silences, jingles et discours.

  - **Simple clic gauche :** Sélectionne la piste correspondante dans le tableau.

  - **Glisser-déposer des bordures :** Ajuste précisément le début ou la fin d'une piste avec une butée anti-chevauchement.

  - **Double-clic gauche :** Scinde la piste en deux à l'endroit exact du curseur, ou crée une piste dans une zone vide.

  - **Clic droit :** Supprime instantanément le segment sous le curseur (idéal pour retirer les interviews, discours ou applaudissements).

  - **Clic molette :** Lance une pré-écoute de 8 secondes à l'emplacement du curseur.

  - **Zoom de l'onde sonore :** mode `🔍 Zoom piste` autour du segment sélectionné (`±10 s`), zoom fluide avec `Ctrl` + molette et défilement horizontal avec `Shift` + molette. En lecture continue, le curseur reste suivi dans la vue zoomée.

    - **Magnétisme sur les silences :** l'aimantation des bornes et des découpes vers les creux proches peut être désactivée en maintenant `Alt`.

- **Historique d'annulation (`↩ Annuler` / `Ctrl + Z`) :** Revenez en arrière à tout moment (jusqu'à 30 opérations) en cas de coupure ou de suppression involontaire.

- **Découpage automatique ou manuel :**

  - Par chapitres intégrés (si aucun chapitre n'est disponible, une piste globale est créée et reste entièrement éditable sur l'onde).

  - Par détection de silences (avec réglage du seuil en dB, de la durée de silence et de la durée minimale des morceaux).

- **Téléchargement, Maintenance & Contrôle :** Télécharge automatiquement `yt-dlp` et `FFmpeg` au premier lancement sans configuration manuelle. Le bouton **« ⏹ Arrêter l'analyse »** interrompt le groupe de processus complet, y compris les sous-processus, sur les très gros fichiers. Le bouton de réparation permet de remettre à jour le moteur en cas de blocage d'une plateforme.

- **Édition fine & Pré-écoute audio :**

  - Modification directe des horaires (`Début` / `Fin`) par double-clic (`MM:SS` ou `HH:MM:SS`) ou via les boutons **`-1s` / `+1s`**.

  - Raccourcis de calage rapide **`I` / `O`** (*In* / *Out*) pour ajuster instantanément le début ou la fin de la piste sélectionnée à la position du curseur, avec butée anti-chevauchement.

  - Outil **`✂️ Scinder`** avec curseur visuel, réglage par glissière et pré-écoute **Avant / Après (5 s)**.

  - Pré-écoute du **début (8 s)**, de la **fin (5 s)** ou lecture continue depuis le dernier emplacement cliqué, avec curseur de lecture animé. La touche `T` joue les dernières secondes d'une piste puis le début de la suivante.

  - Renommage par double-clic ou avec `F2`, édition en cascade avec `Tab` / `Shift+Tab`, import intelligent de tracklists/setlists par copier-coller, fusion de segments consécutifs et suppression via le bouton ou la touche `Suppr`.

  - Recherche de setlists Setlist.fm intégrée à la fenêtre de collage ; les titres numérotés et leurs sous-lignes sont regroupés et les éléments d'interface parasites nettoyés automatiquement.

  - Pré-écoutes protégées contre les chevauchements ; la lecture continue utilise le streaming audio sans créer de gros fichier temporaire.

  - Les champs Artiste, Album et Année sont pré-remplis à partir du nom du fichier, du titre vidéo ou des métadonnées yt-dlp lorsqu'elles sont disponibles.

- **Rognage automatique des intros et applaudissements :** Depuis le menu contextuel (clic droit sur le tableau des pistes), rognez les pistes sélectionnées, y compris en sélection multiple. Les transitions sonores sont détectées avec une marge de respiration de `0,3 s`.

- **Menu principal (`⋮`) dans la barre de titre :** Accès à la fenêtre complète des **Raccourcis clavier (`Ctrl + ?`)**, au dépôt GitHub et à la fenêtre *À propos*.

- **Pochette d'album (1:1) :** Récupération automatique de la vignette vidéo, recherche iTunes, accès à Google Images, collage multiple depuis le presse-papiers ou sélection d'un fichier local. Les miniatures restent dans la galerie de recherche et l'aperçu se recadre par glisser-déposer et à la molette avant l'application.

- **Traitement audio & Tags :** Fondu doux en début/fin de piste (`0,5 s`), normalisation du volume (EBU R128) et préréglages de mastering **Original**, **Clarté Live** et **Dynamique Radio**, appliqués à l'export comme en pré-écoute. Export en MP3, FLAC, M4A ou Opus avec tags complets (Artiste, Album, Année, Piste), ou copie directe sans ré-encodage.

  - Les pochettes sont intégrées aux fichiers MP3, M4A et FLAC.

  - Les fichiers sont d'abord écrits dans un emplacement temporaire, puis publiés de manière atomique pour éviter les sorties incomplètes en cas d'erreur.

  - Un bouton **« Ouvrir le dossier »** permet d'accéder directement au résultat.

## 🪟 Windows (PySide6)

### Installation et lancement depuis les sources

Avec Python installé, créez un environnement virtuel, installez les dépendances et lancez l'application :

```powershell
python -m venv .venv-win
.\.venv-win\Scripts\Activate.ps1
pip install -r requirements.txt
python main.py
```

### Exécutable autonome

L'exécutable Windows autonome `ConcertSplitter.exe` est construit avec PyInstaller et peut être distribué sans installation séparée de Python. Au premier lancement, ConcertSplitter télécharge automatiquement `yt-dlp`, `FFmpeg` et `Deno` lorsque nécessaire.

La version Linux GTK 3 reste disponible dans `concert_splitter.py`; les méthodes d'installation Linux sont décrites ci-dessous.

## 🍎 macOS (PySide6)

### Image disque autonome (recommandé)
1. Téléchargez **`ConcertSplitter-3.4.0-macOS.dmg`** depuis la page [Releases](https://github.com).
2. Ouvrez le `.dmg`, glissez **ConcertSplitter.app** dans votre dossier *Applications* et lancez-le *(clic droit > Ouvrir au premier lancement si Gatekeeper le demande)*.

### Depuis les sources Python
```bash
python3 -m venv .venv-mac
source .venv-mac/bin/activate
pip install -r requirements.txt
python main.py
```

## 🚀 Installation (Linux x86_64)

### Prérequis système (binaire précompilé)
* **Architecture :** PC 64 bits (`x86_64` / AMD64).
* **Distribution Linux compatible :** Toute distribution utilisant **`GLIBC 2.39` ou supérieur** et **GTK 3**, notamment :
  * **Ubuntu** 24.04 LTS ou plus récent
  * **Linux Mint** 22 ou plus récent
  * **Zorin OS** 18 ou plus récent
  * **Debian** 13 (Trixie) ou plus récent
  * **Fedora** 40 ou plus récent / **Arch Linux**

## Installation

Trois méthodes sont disponibles selon votre distribution Linux :

### 1. Paquet Debian / Ubuntu / Linux Mint / Zorin OS (`.deb` — recommandé)
1. Téléchargez **`concertsplitter_3.4.0_all.deb`** depuis la page [Releases](https://github.com/Phigen/ConcertSplitter/releases).
2. Double-cliquez sur le fichier téléchargé pour l'ouvrir avec votre logithèque, ou installez-le en ligne de commande (les dépendances système sont installées automatiquement) :
   ```bash
   sudo apt install ./concertsplitter_3.4.0_all.deb
   ```
3. Lancez ConcertSplitter depuis le menu Son et vidéo (ou via la commande concertsplitter).

### 2. Exécutable portable universel (AppImage — sans installation)

1. Téléchargez ConcertSplitter-3.4.0-x86_64.AppImage depuis la page Releases.
2. Rendez le fichier exécutable et lancez-le :
   ```bash
    chmod +x ConcertSplitter-3.4.0-x86_64.AppImage
    ./ConcertSplitter-3.4.0-x86_64.AppImage
    ```
3. Cliquez sur le bouton 📌 Menu en haut de la fenêtre pour intégrer automatiquement l'application et son icône dans le menu de votre bureau.

### 3. Depuis les sources (Python 3)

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

## Crédits & Développement

Créé par **Phigen**, avec l'assistance de Google Gemini et de GitHub Copilot.