### Utiliser le programme d’installation guidée

Le programme d’installation guidée vous pose quelques questions et présente un récapitulatif
avant d’effectuer des modifications. Si une étape échoue, il vérifie les fichiers de base de
données qu’il a créés, annule ses modifications et indique ce qu’il reste à faire. S’il doit
annuler une migration, il vérifie l’empreinte SHA-256 et le schéma de la sauvegarde avant de
mettre de côté la base de données actuelle et ses fichiers associés. Si un autre fichier prend
le nom de la base de données pendant la restauration, le programme d’installation conserve ce
fichier et vous indique où il a mis les originaux. Fermez toute autre instance de l’application
et vérifiez ces fichiers avant de réessayer.

Lors d’une installation ou d’une mise à jour, le programme d’installation prépare le code
intermédiaire Python de la nouvelle copie. Le raccourci du bureau ouvre cette copie une fois
qu’elle a été validée et activée.

```powershell
git clone https://github.com/DanTheRealMan/beatneat.git
cd beatneat
.\install.ps1
```

Vous pouvez aussi double-cliquer sur `install.cmd`. Sous Linux et macOS, exécutez `./install.sh`.

La fenêtre et le terminal interactif proposent les mêmes cinq étapes.

1. **Votre musique** permet de choisir les dossiers et l’emplacement de récupération.
2. **Programmes** permet de choisir les outils externes.
3. La rubrique **Options** regroupe les raccourcis, l’automatisation, les modules
   complémentaires et les services en ligne facultatifs.
4. La rubrique **Applications d’IA** répertorie les applications d’IA de cet ordinateur,
   comme Claude Code ou Codex. Cochez celle à laquelle vous souhaitez poser des questions sur
   votre bibliothèque. Vous pouvez ignorer cette étape. Découvrez
   [ce qu’une application connectée est autorisée à faire](ai-and-cli-examples.md#what-a-connected-app-may-do).
5. **Vérifier et installer** vous indique les paramètres et les fichiers que le programme
   modifiera, puis vous demande de confirmer l’installation.

Utilisez `--text` pour ouvrir le terminal. Il s’ouvre également quand la fenêtre d’installation
n’est pas disponible. Utilisez les flèches pour passer d’un choix à l’autre, la barre d’espace
pour sélectionner des éléments et Échap pour revenir en arrière. Pour un affichage sans couleur,
utilisez `--no-color` ou `NO_COLOR`. Avec `--quiet` ou en cas de redirection de la sortie,
le texte s’affiche en lignes simples.

Pendant l’installation, la liste de contrôle indique l’étape en cours, le pourcentage effectué
et, dès que les mesures le permettent, le temps restant estimé. Le programme d’installation
indique le débit de ses téléchargements. **Mettre en pause** attend de pouvoir s’arrêter
sans risque, **Reprendre** poursuit l’installation et **Arrêter et annuler les modifications**
annule les modifications du programme d’installation. Dans le terminal, appuyez sur `p` pour
mettre en pause ou reprendre et sur `s` pour arrêter. Votre musique et le contenu du dossier
de récupération restent intacts.

Sous Linux, l’entrée de menu `.desktop` est créée dans votre dossier d’applications XDG.
Sous macOS, l’option de raccourci de menu crée `~/Applications/BeatNeat.command`. Si vous activez
le démarrage du serveur à l’ouverture de session, le programme d’installation crée une entrée
de démarrage automatique sous Linux ou un LaunchAgent sous macOS pour votre compte.
Le raccourci `.command` de macOS et les lanceurs de l’installation sous Linux et macOS acceptent
les chemins contenant des espaces et des apostrophes.

Les invites en texte simple proposent les mêmes choix.

1. **uv et Python.** Le script recherche `uv`. S’il ne le trouve pas, il explique à quoi sert
   cet outil et d’où il provient (programme d’installation officiel d’Astral), puis vous demande
   votre accord avant de l’installer. Il recherche ensuite Python 3.12 ou demande votre accord
   avant que `uv` le télécharge dans son propre dossier. Rien d’autre ne change sur l’ordinateur.
2. **Bienvenue.** L’installation occupe environ 900 Mo, principalement pour les
   bibliothèques Qt. Pour une nouvelle installation, le programme d’installation guidée utilise
   `%LOCALAPPDATA%\Programs\beatneat-app` sous Windows, `~/.local/share/beatneat-app` sous
   Linux ou `~/Library/Application Support/beatneat-app` sous macOS. Une mise à jour conserve
   le dossier d’installation existant. Votre bibliothèque et vos paramètres sont stockés
   séparément. Utilisez le programme de désinstallation pour retirer l’application en conservant
   votre bibliothèque.
3. **Vérification de cet ordinateur.** Le programme vérifie le système
   d’exploitation, Python, `uv`, l’espace disque disponible et l’accès en écriture. Il recherche
   une installation existante, une instance de BeatNeat en cours, les données actuelles de votre
   bibliothèque, ainsi que `fpcalc` et ffmpeg et leurs versions.
4. **Choisissez les éléments à installer.** Chaque option est expliquée en
   une ligne. Les options recommandées sont déjà cochées. Tapez un numéro pour activer ou
   désactiver une option.

   | Choix | Éléments installés | Recommandé |
   |---|---|---|
   | Application de bureau | La fenêtre de BeatNeat (Qt) | Oui |
   | Ligne de commande et, séparément, Utiliser BeatNeat avec des applications d’IA, des scripts ou « Vérification » dans le navigateur. | La première option donne accès aux commandes `beatneat`. La seconde active le serveur d’automatisation en arrière-plan. | Oui pour la ligne de commande, non pour le serveur |
   | Ajouter `beatneat` au PATH | Une entrée dans la variable PATH de votre compte sous Windows ou un petit lanceur dans `~/.local/bin` | Oui |
   | Raccourcis du menu Démarrer | **BeatNeat** et **BeatNeat setup (Installation de BeatNeat)** dans un dossier du menu Démarrer (une entrée dans le menu des applications sous Linux) | Oui |
   | Raccourci sur le bureau | Une icône BeatNeat | Oui |
   | Démarrer le serveur à l’ouverture de ma session, si vous avez choisi le serveur | Une entrée de démarrage propre à votre compte (dossier Démarrage, `~/.config/autostart` ou agent de lancement sous macOS). Jamais un service système | Non |

5. **Modules facultatifs.** Choisissez Analyse du tempo et de la tonalité (`audio-analysis`),
   Reconnaissance vocale (`speech`) ou Analyse de l’ambiance (`mood`). Pour chaque module, le programme
   indique le volume à télécharger, l’espace disque requis, les licences et les exigences
   en matière de processeur ou de processeur graphique. Lors d’une nouvelle installation, tous
   les modules sont désactivés au départ. La reconnaissance vocale propose de mettre le modèle
   Whisper choisi en cache pendant l’installation. La fenêtre et le terminal indiquent le nombre
   d’octets du modèle déjà téléchargés et le temps restant estimé. Un arrêt abandonne le
   téléchargement inachevé de Whisper et conserve les modèles existants. L’installation du module
   d’analyse de l’ambiance télécharge et vérifie les [versions précises des modèles](user-guide/tools.md#set-up-local-mood-analysis).
   Pendant le téléchargement d’un modèle d’ambiance, **Suspendre le téléchargement**
   enregistre les octets que le programme peut vérifier. **Reprendre le téléchargement**
   affiche le nombre d’octets et le pourcentage, puis une estimation du temps restant dès que
   de nouveaux octets arrivent. **Arrêter et annuler les modifications**
   annule l’installation et conserve la partie initiale vérifiée du téléchargement si la source
   permet la reprise. Rouvrez le programme d’installation en sélectionnant l’analyse de l’ambiance
   pour reprendre le téléchargement enregistré ou l’abandonner. Le programme vérifie la taille
   totale et l’empreinte SHA-256 de chaque modèle avant de l’installer. Les paramètres
   **Vérification de l’ambiance** et **Autre dossier pour le modèle CLAP**
   restent propres à cet ordinateur.
6. **Applications d’IA.** Cochez les applications à connecter, puis précisez si elles
   peuvent appliquer des modifications ou seulement consulter les données et préparer les
   modifications. Seules les applications déjà connectées sont cochées au départ.
7. **Programmes externes.** Pour Chromaprint `fpcalc` version 1.6.2 ou
   ultérieure (empreintes et identification) et pour ffmpeg avec ffprobe (analyse de la qualité
   audio, réparations et conversions sans perte, lecture des fichiers APE et décodage tolérant
   les erreurs), vous pouvez utiliser la copie détectée, demander l’installation (winget sous
   Windows, apt, dnf ou pacman sous Linux, Homebrew sous macOS), indiquer une copie dont vous
   disposez ou passer cette étape. Le programme d’installation enregistre le chemin réel de
   l’outil dans les paramètres de BeatNeat. Il n’utilise jamais un raccourci winget du dossier
   `Links`, car lancer des programmes par ces raccourcis provoque une fuite progressive de
   mémoire du noyau Windows. Il mémorise les programmes qu’il a installés lui-même.
