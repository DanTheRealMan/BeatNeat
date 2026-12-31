8. **« Votre bibliothèque musicale » et « Services et comptes en ligne ».**
   Indiquez vos dossiers de musique et le dossier de récupération. BeatNeat y conserve
   les morceaux retirés et, avec l’option par défaut **Sauvegarde complète du fichier · Recommandé**,
   les originaux des fichiers modifiés. Vous pouvez ainsi annuler les deux opérations.
   Placez ce dossier sur le même lecteur que votre musique pour que les déplacements
   soient instantanés et ne nécessitent pas d’espace supplémentaire.
   Précisez si vous autorisez les recherches en ligne. Vous pouvez indiquer
   l’adresse d’un miroir MusicBrainz (option avancée, voir [Fournisseurs](providers.md)),
   un serveur Plex et des clés facultatives. Quand vous choisissez
   **Rechercher sur ce réseau**, le programme envoie une seule requête
   de découverte sur le réseau local. Saisissez vos clés personnelles dans les Paramètres de
   l’application. Si vous saisissez un identifiant dans les invites en texte simple, la saisie
   est masquée et l’identifiant est conservé dans le gestionnaire d’identifiants du système.
9. **Récapitulatif**, puis installation avec une barre de progression, puis liste
   des vérifications.

   La barre indique la progression de l’ensemble de l’installation et le temps restant.
   Chaque étape fait avancer la barre à proportion de sa part du travail. La barre ne recule
   donc jamais au début d’une étape.

   - **Le téléchargement des modèles d’ambiance** (environ 640 Mo) a sa propre ligne qui indique
     en temps réel le nombre d’octets reçus, le pourcentage et le temps restant, par exemple
     « Mood models: 307.3 MiB of 614.6 MiB (50 %), about 2 min left » (Modèles d’ambiance,
     307,3 Mio sur 614,6 Mio, soit 50 %, environ 2 min restantes). Les fichiers prévus et leurs
     contrôles restent les mêmes. Le programme n’utilise rien tant que la taille exacte et
     l’empreinte SHA-256 de chaque fichier n’ont pas été vérifiées.
   - **Mettre le téléchargement en pause** et
     **Arrêter et annuler les modifications** attendent le prochain point
     de contrôle du téléchargement. Ctrl+C met immédiatement fin au téléchargement. Un arrêt
     annule l’installation et retire la copie temporaire d’installation. Les données de
     téléchargement enregistrées sont conservées séparément.
   - Relancez le programme d’installation en sélectionnant l’analyse de l’ambiance pour reprendre
     ou abandonner un téléchargement enregistré. Si la source ne peut pas confirmer la partie
     enregistrée, le programme reprend le téléchargement à zéro. Si une version précédente
     dispose d’une copie vérifiée, le programme la réutilise.

   | Vérification | Ce qu’elle confirme |
   |---|---|
   | Version | La version installée répond. |
   | Lanceurs | `current.txt` indique la version installée et le lanceur la démarre. |
   | Diagnostic (doctor) | La base de données est en bon état. |
   | Base de données | La base s’ouvre ou est créée avec la version la plus récente du schéma. |
   | Paramètres | Les chemins des outils et le dossier de récupération sont enregistrés. |
   | Bureau (module de plateforme Qt) | La fenêtre peut s’ouvrir. |
   | Chromaprint fpcalc, ffmpeg (avec ffprobe) | Chaque outil démarre à partir du chemin réel enregistré. |
   | Module de reconnaissance vocale | Le module se charge et son modèle est en cache si vous l’avez téléchargé. |
   | Serveur en arrière-plan | Un serveur démarre sur un port libre, répond à `/health` et s’arrête. |
   | Raccourcis et démarrage à l’ouverture de session | Le lanceur existe et les raccourcis et le démarrage automatique l’exécutent. |
   | Ligne de commande dans le PATH | Le dossier `bin` figure dans votre PATH. |

   Le premier démarrage d’une nouvelle version peut prendre quelques minutes si l’ordinateur est
   très sollicité ou si l’antivirus lit les nouveaux fichiers. Un message vous en informe.
   Chacune des vérifications concernées (version, Qt, module de reconnaissance vocale) peut
   attendre jusqu’à 10 minutes.

   Si une vérification échoue, le programme annule l’installation et vous indique ce qu’il faut
   corriger. Si toutes réussissent, il propose de lancer l’application de bureau ou le serveur
   en arrière-plan.

**Source des programmes.** « Automatique » privilégie une
version prise en charge par le gestionnaire de paquets. Si celui-ci ne propose qu’une version
plus ancienne, l’installation interactive recommande une archive vérifiée lorsqu’il en existe
une. Examinez le choix de l’archive avant de confirmer l’installation.
« Gestionnaire de paquets uniquement » utilise le gestionnaire ou une copie
déjà présente sur l’ordinateur. « Lien uniquement » permet d’utiliser une copie existante
ou d’ouvrir la page officielle de téléchargement et laisse les mises à jour des outils désactivées.
« Gérer BeatNeat » et « À propos de BeatNeat » indiquent la source
enregistrée. Ollama, Plex, Claude Code et le miroir MusicBrainz disposent chacun de leur propre
lien d’installation.

Le programme d’installation laisse en place toute copie existante inutilisable. Si un paquet
facultatif ne peut pas être installé et que le programme annule les modifications correspondantes,
l’installation de l’application se poursuit et indique où obtenir une copie utilisable.

Vous devez choisir explicitement d’utiliser une archive. Avant le téléchargement, le programme
d’installation affiche le distributeur, la version, la licence et la taille de l’archive.
Il écarte l’archive si sa taille ou son empreinte SHA-256 diffère de la valeur attendue.
AcoustID fournit les archives de Chromaprint. Gyan.dev (Windows x64) et FFmpeg-Builds (Linux x64
et ARM64) fournissent des versions tierces sous licence GPL que vous trouverez sur la
[page de téléchargement de FFmpeg](https://ffmpeg.org/download.html). Sous macOS, utilisez
Homebrew pour FFmpeg, indiquez une copie existante ou ouvrez la page de téléchargement.

Chaque opération crée un journal dans le sous-dossier `logs` du dossier d’installation.
La désinstallation place le sien dans votre dossier temporaire. Ces journaux ne contiennent
aucune clé ni aucun jeton. Pour une installation par script, utilisez `--yes` (choix recommandés)
et `--answers FILE` (fichier JSON contenant vos choix, par exemple `{"addons": ["audio-analysis", "speech"],
"tools": {"ffmpeg":
"skip"}, "library_folders": ["D:\\Music"]}`). Pour indiquer une clé au script, donnez le nom de
la variable d’environnement qui la contient (`"credentials_from_env": {"acoustid": "MY_KEY"}`).
N’écrivez jamais la clé dans le fichier.

Utilisez `install --program-route auto`, `package-manager-only` ou `link-only` pour définir cette
préférence. L’option d’installation `--archive-program ffmpeg` ou `--archive-program fpcalc`
sélectionne l’archive prédéfinie. Dans le fichier de réponses, les options équivalentes sont
`program_route` et `"tools": {"ffmpeg": "archive"}`. Vérifiez le distributeur et la taille dans
« Programmes » avant de sélectionner une archive dans un script.

**Passer de la version Windows prête à installer à l’installation guidée.** Dans
**Paramètres > Mises à jour et diagnostic > Diagnostic et maintenance**,
choisissez **Ajouter ou retirer des modules…** pour ouvrir ce guide.
Fermez cette copie de BeatNeat et arrêtez son serveur en arrière-plan. Lancez ensuite le
programme d’installation guidée présenté plus haut avec le même compte Windows. Il utilise les
paramètres de ce compte, les dossiers de la bibliothèque et la base de données existants.
Il sauvegarde la base avant de l’ouvrir avec la nouvelle version et installe l’application
dans son propre dossier. Acceptez **Conserver le réglage actuel**
pour conserver les programmes externes configurés. Lancez la copie issue de l’installation
guidée après validation.
