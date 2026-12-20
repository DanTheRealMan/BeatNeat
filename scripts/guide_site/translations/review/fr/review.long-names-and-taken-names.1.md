### Noms trop longs et noms déjà pris

**Valeurs longues.** Une valeur trop longue pour un chemin Windows, comme un titre d’album de
90 mots, ne bloque jamais une écriture. BeatNeat ignore les champs absents du modèle et raccourcit
ceux qu’il utilise, si possible entre deux mots, uniquement dans le nom du dossier ou du fichier.
Le tag conserve le texte intégral. Les éléments `{year}`, `{genre}` et `{first_letter}` ne font jamais
perdre une partie du titre de l’album. S’il n’y a pas de place à côté du titre, ils sont omis du
nom du dossier. Les chemins ne dépassent pas 240 caractères sous la racine de la bibliothèque.
Les noms de fichiers respectent les limites **Longest file name (Longueur maximale du nom de fichier)**
(`filename_max_characters`, 180 caractères) et **Longest file name (bytes) (Longueur maximale du nom de fichier en octets)**
(`filename_max_utf8_bytes`, 255 octets). Un nom de fichier verrouillé ou conservé avec l’option
**Conserver le chemin et le nom du fichier (tags et illustrations uniquement)** n’est jamais
raccourci, sauf si son chemin est trop long pour être conservé (voir ci-dessous).

**Chemins trop longs pour l’écriture.** Une écriture ne peut pas laisser le fichier à son
emplacement si le chemin sous la racine de la bibliothèque dépasse 240 caractères (selon le
décompte de Windows, où un emoji compte pour deux) ou l’espace disponible dans la limite
**Full path limit (Longueur maximale du chemin complet)**. Le réglage **Paramètres > Tags et noms > File and folder names (Noms de fichiers et de dossiers) > Paths too long to write (Chemins trop longs pour l’écriture)**
(`over_long_paths`) détermine ce qui se passe pour toute écriture qui conserverait ce chemin.
Sont concernés la réparation des genres, Vérification et le Mode automatique avec **Conserver le chemin et le nom du fichier (tags et illustrations uniquement)**
ou un nom de fichier verrouillé, ainsi que les outils Crédits, Identifiants de parution, Trames
de commentaire, réécriture de l’identifiant d’artiste Plex et Noms des artistes.

- **Shorten the name to fit · Recommended (Raccourcir le nom pour respecter la limite · Recommandé)**
  (par défaut). Au cours de la même écriture, BeatNeat renomme le fichier selon votre modèle,
  dans son dossier actuel si le modèle ne porte que sur le nom du fichier. Il raccourcit le nom
  entre deux mots jusqu’à ce que le chemin respecte la limite. Les dossiers ne changent que si
  raccourcir le nom ne suffit pas. Si le nom est déjà pris, BeatNeat ajoute « (2) ». L’aperçu indique
  **Renamed to fit: old name → new name (Renommé pour raccourcir le chemin, ancien nom → nouveau nom)**
  et le nombre de fichiers concernés. La sauvegarde de l’écriture couvre aussi le renommage.
  Vous pouvez annuler la modification si vous conservez la sauvegarde. Si la synchronisation
  automatique est activée, Plex indexe le nouveau chemin. Si vous activez les options de transfert
  correspondantes, les entrées des listes de lecture, les notes, les nombres de lectures, les
  collections et les étiquettes peuvent suivre le morceau. Voir
  [Notes et lectures lors du déplacement de fichiers](plex.md#ratings-and-plays-when-files-move).
  Le tag de notation du fichier reste inchangé.
  Par exemple, `05 Lonnie Donegan & His Skiffle Group & Lonnie Donegan - Does Your Chewing Gum Lose Its
  Flavour (on the Bedpost Overnight).mp3` (242 caractères avec les dossiers) devient `Lonnie Donegan
  & His Skiffle Group - Does Your Chewing Gum Lose Its Flavour (On The Bedpost Overnight).mp3`.
- **Leave it and skip the file (Laisser le fichier tel quel et l’ignorer)**. BeatNeat n’écrit
  rien dans le fichier. L’aperçu indique **Skipped: the path is too long (setting) (Fichier ignoré, chemin trop long selon le réglage)**
  et le traitement se poursuit avec les autres fichiers.
- Le retrait des doublons ne renomme jamais la copie conservée, car les entrées de listes
  de lecture et les données utilisateur Plex des copies retirées sont liées à cette copie.
  BeatNeat écarte le groupe et vous conseille de raccourcir d’abord le nom.
- Dans **Accueil > Qualité de la bibliothèque**, la rubrique À traiter indique **Chemins trop longs pour l’écriture**
  et le nombre de fichiers concernés, s’il y en a. **Raccourcir les noms** traite jusqu’à 256 de ces fichiers
  à la fois, même avec **Conserver le chemin et le nom du fichier (tags et illustrations uniquement)**.
  La commande `beatneat automation call library.paths.check` répertorie ces fichiers. La commande
  `library.rename.preview` avec `over_long_only` donne un aperçu du même renommage.
- Un nom conservé et valide n’est jamais refusé au seul motif que le modèle l’écrirait
  autrement. Ainsi, `09 F__k That.mp3` garde ses deux traits de soulignement. Si Windows ne peut
  pas accepter un nom (caractère interdit, nom réservé comme `CON`, point ou espace final),
  BeatNeat écarte le fichier et en indique la raison.

**Renommer sans modifier les tags.** Enregistrez un modèle de nommage autre que
**Conserver le chemin et le nom du fichier (tags et illustrations uniquement)** et choisissez un
dossier de sauvegarde. Renommer ne nécessite aucune approbation et ne modifie ni les tags ni l’audio.

1. Dans Vérification, sélectionnez jusqu’à 256 lignes et choisissez **Plus > Rename only… (Renommer uniquement…)**.
   Vous pouvez aussi sélectionner les fichiers dans Bibliothèque, faire un clic droit et choisir
   **Renommer le fichier…** ou **Renommer N fichiers…**. La commande de la Bibliothèque fonctionne
   même pour les fichiers sans proposition.
2. Par défaut, vérifiez les anciens et les nouveaux chemins et confirmez. La fenêtre affiche
   jusqu’à 24 modifications et indique le nombre des autres. Si l’application immédiate est activée,
   l’application de bureau peut effectuer un renommage courant sans vous interroger. Le serveur,
   des fichiers associés, des modifications de listes de lecture ou des choix concernant des
   modifications antérieures peuvent toujours nécessiter une confirmation.

- BeatNeat ignore une destination déjà prise ou demandée deux fois. Les fichiers déjà conformes
  au format ne nécessitent aucune modification. Si aucun déplacement n’est possible,
  **Filename unchanged (Nom de fichier inchangé)** en explique la raison.
- Le renommage est consigné dans **Activité > Tout le journal > Noms de fichiers**.
  Vous y trouverez **Annuler le dernier renommage…**, qui rétablit tous les chemins d’origine
  après une nouvelle vérification des fichiers et des sauvegardes.
