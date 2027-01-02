Chaque ligne propose les actions qui lui correspondent.

| Action | Effet |
|---|---|
| **Annuler la modification…** (ambre) | Pour une écriture qu’il est encore possible d’annuler, qu’il s’agisse de la dernière application de modifications, du dernier lot, d’une intégration de pochette, d’un renommage, d’un retrait de doublons vers le dossier de récupération ou d’une écriture effectuée par un outil (noms d’artistes, crédits, identifiants de parution, trames de commentaire, conversion en FLAC, réparation de la dernière trame). BeatNeat demande une seule confirmation, la même que dans Vérification, puis rétablit à l’identique les fichiers et leurs chemins à partir des sauvegardes vérifiées. |
| **Retirer l’approbation** | Pour les approbations qui n’ont pas encore été appliquées. Les propositions attendent à nouveau votre décision. Aucun fichier ne change. |
| **Reprendre l’analyse** | Pour une analyse interrompue. Elle reprend à partir des dossiers enregistrés. |

Sur une ligne qui indique des fichiers, faites un clic droit (ou appuyez sur `Shift+F10` ou sur
la touche Menu) pour écouter, afficher ou copier les morceaux. Les commandes
**Annuler la modification…** ou **Retirer l’approbation** figurent dans la rubrique
« Annuler la modification » du menu (voir [Menus contextuels](the-desktop-app.md#right-click-menus)).

Cliquez sur une ligne ou sur sa flèche, ou appuyez sur `Space` quand la flèche est sélectionnée.
Pour chaque morceau, vous voyez son titre, ce que l’écriture a remplacé et le dossier dans lequel
il a été déplacé ou le nom qu’il a reçu. En dessous, **Étapes : N étapes vérifiées** énumère
les étapes de la modification et **Ouvrir tout le journal** donne accès au journal complet.

L’option **Toujours afficher chaque étape**, à côté de la ligne d’état sous la liste, affiche
les étapes de chaque ligne en même temps que celle-ci.

- Si l’option est activée, chaque ligne que vous ouvrez affiche immédiatement ses étapes
  vérifiées. Les lignes déjà ouvertes affichent aussi les leurs.
- Si elle est désactivée (par défaut), les étapes restent repliées.
  Celles que vous avez dépliées restent ouvertes.
- BeatNeat mémorise ce choix comme il mémorise la largeur des colonnes des tableaux.
  Ce choix relève de l’état de l’interface. Il ne fait pas partie des paramètres et les profils
  de paramètres ne le reprennent pas.

Ouvrez une opération de Normalisation du volume ou de Conversion de format pour voir ses fichiers.
Chaque fichier pour lequel l’outil peut encore annuler la modification dispose de son propre
bouton ambre **Annuler pour ce morceau…** (normalisation) ou **Annuler pour ce fichier…**
(conversion).

- Le bouton déclenche l’annulation proposée dans Outils pour ce seul fichier, après la même
  confirmation unique.
- Le fichier modifié est placé dans le dossier de récupération et l’original reprend sa place.
- Si le traitement d’un fichier a échoué ou si l’application s’est arrêtée en cours d’album,
  aucune annulation n’est proposée ici pour ce fichier ou cet album. BeatNeat régularise la
  situation de l’album au prochain démarrage. Si un fichier a changé depuis, BeatNeat refuse
  l’annulation et en donne la raison.
- Si le traitement d’un fichier s’est interrompu en cours de route (0.9.9), sa ligne indique où se
  trouve l’original, avec le chemin complet. L’annulation remet l’original en place.

**Le raccourcissement de plusieurs morceaux** ([Raccourcir le début et la fin des morceaux](tools.md#trim-song-starts-and-ends))
occupe une seule ligne, par exemple *250 morceaux raccourcis*.

- **Annuler les 250 modifications…** rétablit tous les originaux. Si un morceau a changé depuis,
  BeatNeat le laisse en l’état et indique son nom.
- Ouvrez la ligne pour voir les morceaux. Chacun dispose du bouton **Annuler pour ce morceau…**.
  Après avoir annulé le raccourcissement de trois morceaux, vous voyez dans la ligne
  *Morceaux raccourcis : 247 sur 250 · Annulations : 3*.
- Si le traitement d’un morceau est inachevé, son nom apparaît en premier, avec la raison et
  l’emplacement de l’original dans votre dossier de récupération.
- **Rechercher dans l’activité** retrouve la ligne à partir du nom ou du dossier de n’importe
  quel morceau de la liste.
- Si vous avez mis l’opération en pause puis l’avez reprise, chaque partie occupe une ligne.

**Le découpage d’un album** ([Découper des albums en morceaux](tools.md#split-albums-into-songs)) occupe une
seule ligne, par exemple *Album découpé en 12 morceaux*. L’annulation porte sur tout le découpage, jamais sur
un seul morceau. Elle remet d’abord le grand fichier et sa feuille CUE, si le découpage les a déplacés, puis
déplace les morceaux dans le dossier de récupération. Un morceau modifié depuis reste et son nom est indiqué.

Les valeurs remplacées s’affichent dans l’ordre ancienne valeur → nouvelle valeur, par exemple
*Titre : « afterglow » → « Afterglow » · Album : « Old Album » → « Copper Fields »*.
BeatNeat compare le titre, l’artiste, l’album, l’artiste de l’album, la date, le genre et le
compositeur qu’il a écrits avec les tags précédents du fichier. Le journal de l’écriture conserve
ces anciens tags grâce à l’option Historique des tags, activée par défaut.
La ligne d’un morceau indique trois modifications et le nombre des autres. Survolez-la pour
les voir toutes. Si l’écriture date d’avant l’enregistrement des anciens tags dans le journal
ou si l’option Historique des tags était désactivée, la ligne indique « tags écrits ».

Pour un retrait effectué depuis la Bibliothèque vers le dossier de récupération (ce qui inclut
tous les retraits de fichiers sur un partage réseau), Activité propose **Annuler la modification…**
jusqu’à la restauration du fichier, même pour un retrait effectué lors d’une session précédente.
L’annulation affiche d’abord un aperçu de la restauration et vérifie chaque copie de récupération
ainsi que le chemin d’origine.

La barre des filtres propose **Tout**, **Fichiers modifiés**, **Décisions**, **Doublons**,
**Plex**, **Outils** ou **Analyses**. **Rechercher dans l’activité** conserve les lignes dont
les titres, les artistes, les albums ou les dossiers contiennent tous les mots saisis.
Au départ, Activité affiche 250 lignes par page, les plus récentes en premier.
Chaque demande de page lit les lignes de cette page et le nombre de résultats dans l’activité
récente. Pour changer la taille des pages, utilisez **Lignes par page**. Si vous modifiez le
filtre ou la recherche, vous revenez à la première page.

Ouvrez une modification pour voir les noms des fichiers, les dossiers et les valeurs enregistrées. Avec **Annuler la modification**, la question présente les changements en sens inverse. Pour un ancien fichier sans valeurs enregistrées, elle indique quel fichier sera restauré. Vous pouvez renoncer avant toute modification.

La recherche couvre aussi les anciennes écritures, les retraits, les pochettes et les changements de nom. Essayez l’ancien ou le nouveau titre, un nom de fichier ou de liste. Les résultats hors de la liste récente sont en lecture seule. Les nouveaux retraits de doublons gardent les noms des morceaux, artistes et albums avec les chemins, même si les fichiers quittent la bibliothèque. Pour un ancien retrait, essayez le nom du fichier ou du dossier.

Si la copie conservée est aussi enregistrée, vous pouvez rechercher son chemin. **Dans la bibliothèque à présent** affiche le titre ou l’artiste actuellement associé à ce chemin. Ces données peuvent changer après un retrait. Seul le retrait enregistré identifie les fichiers concernés.

**Annulé plus tard** indique une modification qui a été annulée par la suite. Même si vous interrompez **Synchroniser avec Plex**, certaines modifications peuvent déjà avoir été envoyées. Vérifiez la dernière réponse avant tout nouvel envoi.

Sur les lignes **Synchroniser avec Plex**, **Annuler** rétablit les valeurs vérifiées et
retire uniquement les verrous ajoutés par BeatNeat. BeatNeat indique les champs qu’il
ne peut pas vérifier ou qui ont changé depuis. Sans informations sur les verrous, la
synchronisation reste en place. Les pochettes et les éléments fusionnés restent inchangés.

**Tout le journal** contient les entrées plus anciennes. Si vous ouvrez une ligne depuis Accueil
ou la barre d’activité, Activité affiche tout et ouvre la page de cette ligne si elle figure
dans l’activité récente.

**Les modifications interrompues sont prioritaires.** Si BeatNeat s’est arrêté en pleine
modification, un bandeau en haut de la page vous l’indique en clair (« 1 modification a été
interrompue. Vous devez décider de la suite. »). Il donne le nom du fichier ou, s’il y en a
plusieurs, jusqu’à trois noms, et propose les options de récupération suivantes.

- **Contrôler et régulariser** met l’inventaire à jour pour chaque élément dont BeatNeat peut
  établir l’état. BeatNeat vérifie chaque fichier et consigne que la modification est terminée
  ou que l’original n’a jamais été remplacé. Il n’écrit jamais dans un fichier multimédia.
- **Contrôler et résoudre** montre l’état actuel de chaque fichier concerné et vous permet de
  trancher les cas que BeatNeat ne peut pas établir avec certitude (voir [Contrôler et résoudre](#check-and-resolve)).
- **Ouvrir dans Vérification** ouvre les fichiers concernés dans Vérification pour que vous
  preniez une nouvelle décision.
- **Détails** ouvre la liste des éléments à récupérer (voir [Récupération](#recovery-attention)).

Les boutons **Activité** de la barre d’activité, **Voir** et **Toute l’activité** de la page
Accueil et **Voir** d’un message de fin d’opération ouvrent Activité à la ligne voulue.
Les clients d’automatisation lisent les mêmes lignes avec `history.activity` et les morceaux
et étapes d’une ligne avec `history.activity.detail` (voir [Activité pour les clients d’automatisation](automation-server.md#activity-for-automation-clients)).
