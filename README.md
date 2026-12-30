<div align="center">
  <img src="concertsplitter.png" alt="Logo ConcertSplitter" width="96" height="96">
  <h1>🎵 ConcertSplitter v2.8.0</h1>
  <p>Application de bureau Linux (GTK 3) au design moderne avec onde sonore interactive pour télécharger des concerts en replay et les découper automatiquement ou manuellement en pistes audio avec pochette et métadonnées.</p>
</div>

<p align="center">
  <img src="screenshot.png" alt="Aperçu de ConcertSplitter v2.8.0" width="850">
</p>

## 💡 Pourquoi ConcertSplitter ?
Transformer un concert ou une émission musicale diffusée en replay (Arte Concert, France.tv, Taratata, YouTube...) en un véritable album audio nécessite habituellement de jongler entre **3 ou 4 outils différents** : un téléchargeur vidéo, un éditeur audio comme Audacity pour repérer les silences et découper les morceaux, puis un gestionnaire de tags comme Kid3 pour nommer les pistes et ajouter la pochette.

**ConcertSplitter réunit tout ce flux en une seule fenêtre native Linux :** vous collez le lien (ou ouvrez un fichier local), vous visualisez les silences et les discours sur l'onde sonore, vous ajustez ou découpez les pistes directement à la souris, vous appliquez une pochette carrée et vous obtenez un dossier prêt pour votre lecteur audio ou votre autoradio.

## Nouveautés de la v2.8.0
- **Magnétisme intelligent sur les silences :** au survol, au déplacement des bornes ou au double-clic, l'onde propose les creux de silence proches comme points d'alignement. Maintenez `Alt` pour désactiver l'aimantation.
- **Recherche et nettoyage des tracklists :** recherchez des setlists sur Setlist.fm depuis la fenêtre de collage. Les pistes numérotées et leurs sous-lignes sont regroupées automatiquement, les commandes parasites supprimées et la liste revient en haut après collage.
- **Galerie de pochettes unifiée :** les images collées avec `Ctrl+V` ou le bouton dédié et les résultats iTunes restent mémorisés dans la fenêtre de recherche. Comparez les miniatures et recadrez l'image carrée par glisser-déposer et à la molette avant application.
- **Édition clavier et projets :** `F2` renomme la piste sélectionnée, `Tab` / `Shift+Tab` enchaîne les pistes ; un fichier `.csplit.json` choisi dans **Fichier local** ouvre directement le projet.

## Nouveautés de la v2.7.0
- **Onde sonore haute précision :** zoom fluide à la molette avec `Ctrl`, défilement horizontal avec `Shift` et suivi automatique du curseur pendant la lecture continue.
- **Mastering audio en direct :** préréglages **Original**, **Clarté Live** et **Dynamique Radio** disponibles à l'export et en pré-écoute. Une bulle d'aide intégrée explique leur effet ; la pré-écoute applique aussi la normalisation EBU R128 lorsqu'elle est activée.
- **Ergonomie adaptative :** hauteur minimale sécurisée à 690 px, bouton d'analyse ancré en bas du panneau latéral et espacement optimisé des options d'export pour les écrans d'ordinateurs portables.

## Nouveautés de la v2.6.0
- **Marqueurs à la volée :** pendant la lecture continue, **M** pose un repère sans interrompre la musique ; **Shift+M** le supprime et **Ctrl+M** transforme les repères en pistes ou découpe les pistes existantes. Les marqueurs sont conservés dans les projets `.csplit.json`.
- **Intégration au menu Linux :** le bouton **📌 Menu** dans la barre de titre crée ou met à jour en un clic le raccourci ConcertSplitter du menu **Son et vidéo**, avec son icône officielle. Il se place automatiquement à l'opposé des boutons de fenêtre.
- **Téléchargements vidéo plus robustes :** recherche de secours des flux intégrés `.m3u8` / `.mpd` dans les pages Web, prise en charge des liens de manifeste collés directement depuis le navigateur et affichage détaillé de l'avancement du téléchargement.

## Nouveautés de la v2.5.0
- **Lecture et transition :** la lecture continue en streaming démarre au curseur et le suit en temps réel ; utilisez **Espace** ou le bouton **Lecture** pour démarrer/arrêter. La touche **T** écoute la transition entre deux pistes.
- **Interface plus fluide :** les contrôles temporels sont sous l'onde sonore, les commandes d'édition de liste sous le tableau, et la fenêtre se redimensionne plus librement.
- **Métadonnées pré-remplies intelligemment :** Artiste, Album et Année sont proposés depuis le titre de la vidéo ou le nom du fichier, complétés par les champs yt-dlp (`artist`, `creator`, `series`, `alt_title`, `album`, année) utilisés notamment par Arte Concert, France TV et YouTube. Les saisies manuelles sont préservées.
- **Sauvegarde de secours :** l'état du projet est sauvegardé discrètement en arrière-plan ; au prochain démarrage, ConcertSplitter propose de restaurer une session interrompue.
- **Fonctions de la v2.4.0 conservées :** export sélectif avec numérotation continue, nettoyage des pistes de moins de 30 secondes, import intelligent de tracklists/setlists et projets `.csplit.json` autonomes.

## ✨ Fonctionnalités
- **Interface moderne en vue scindée (Split-View) :** Panneau latéral dédié aux réglages (source URL ou fichier local, dossier de sortie, méthode de découpage, pochette, tags) et large espace de travail panoramique adaptatif dans une fenêtre native Linux.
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
  - Outil **`✂️ Scinder`** avec curseur visuel, réglage par glissière et pré-écoute **Avant / Après (5 s)**.
  - Pré-écoute du **début (8 s)**, de la **fin (5 s)** ou lecture continue depuis le dernier emplacement cliqué, avec curseur de lecture animé. La touche `T` joue les dernières secondes d'une piste puis le début de la suivante.
  - Renommage par double-clic ou avec `F2`, édition en cascade avec `Tab` / `Shift+Tab`, import intelligent de tracklists/setlists par copier-coller, fusion de segments consécutifs et suppression via le bouton ou la touche `Suppr`.
  - Recherche de setlists Setlist.fm intégrée à la fenêtre de collage ; les titres numérotés et leurs sous-lignes sont regroupés et les éléments d'interface parasites nettoyés automatiquement.
  - Pré-écoutes protégées contre les chevauchements ; la lecture continue utilise le streaming audio sans créer de gros fichier temporaire.
  - Les champs Artiste, Album et Année sont pré-remplis à partir du nom du fichier, du titre vidéo ou des métadonnées yt-dlp lorsqu'elles sont disponibles.
- **Pochette d'album (1:1) :** Récupération automatique de la vignette vidéo, recherche iTunes, accès à Google Images, collage multiple depuis le presse-papiers ou sélection d'un fichier local. Les miniatures restent dans la galerie de recherche et l'aperçu se recadre par glisser-déposer et à la molette avant l'application.
- **Traitement audio & Tags :** Fondu doux en début/fin de piste (`0,5 s`), normalisation du volume (EBU R128) et préréglages de mastering **Original**, **Clarté Live** et **Dynamique Radio**, appliqués à l'export comme en pré-écoute. Export en MP3, FLAC, M4A ou Opus avec tags complets (Artiste, Album, Année, Piste), ou copie directe sans ré-encodage.
  - Les pochettes sont intégrées aux fichiers MP3, M4A et FLAC.
  - Les fichiers sont d'abord écrits dans un emplacement temporaire, puis publiés de manière atomique pour éviter les sorties incomplètes en cas d'erreur.
  - Un bouton **« Ouvrir le dossier »** permet d'accéder directement au résultat.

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
1. Téléchargez le fichier **`ConcertSplitter-2.8.0-x86_64.AppImage`** (~34 Mo) dans l'onglet **[Releases](../../releases)**.
2. Faites un clic droit sur le fichier > **Propriétés** > **Permissions** > cochez **Autoriser l'exécution du fichier comme un programme** (ou via le terminal : `chmod +x ConcertSplitter-2.8.0-x86_64.AppImage`).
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

## Crédits & Développement

La conception, le code et la documentation de ConcertSplitter ont été réalisés avec l'assistance de Google Gemini et de GitHub Copilot.

