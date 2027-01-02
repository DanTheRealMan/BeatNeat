## Activité

Recherchez un morceau, un artiste ou un nom de fichier. Le morceau trouvé apparaît en premier, avec le nom du fichier et la taille du groupe. Si les mots correspondent à différents morceaux, ouvrez la ligne pour voir le groupe. **Tout annuler** concerne toute la ligne, même pendant une recherche. Vérifiez les fichiers dans l’aperçu avant de confirmer.

Après avoir restauré un doublon, vous pouvez rechercher l’un ou l’autre des deux noms enregistrés. Dépliez la ligne pour voir quelle copie a été retirée, laquelle a été conservée et quand le morceau a été restauré. Si seules certaines copies ont été restaurées, **Voir le retrait** et **Voir la restauration** permettent de passer d’une ligne à l’autre. Les liens apparaissent lorsque les enregistrements permettent d’identifier l’autre ligne. En suivant un lien, vous effacez la recherche si nécessaire. L’annulation concerne les copies qui manquent encore.

Dans **Activité** (`Ctrl+6`), chaque action occupe une ligne. Les plus récentes figurent en tête, sous **Aujourd’hui**, puis **Hier**, puis sous la date correspondante. Les heures sont toutes indiquées en heure locale. Une icône identifie chaque type d’action. Un crayon sur fond ambre signale une modification de fichiers, une coche une décision prise dans Vérification, une flèche circulaire une analyse et deux carrés superposés les doublons. Plex a son chevron, les outils une clé plate et les opérations interrompues qui demandent votre attention un triangle. À côté, une courte phrase indique l’action et le nombre d’éléments concernés (« 3 morceaux modifiés », « 3 propositions approuvées », « Analyse terminée », « Copper Rain · 2 copies retirées », « Noms d’artistes harmonisés : Neon Atlas », « Plex synchronisé »). Une ligne précise les éléments concernés et les vérifications effectuées (« Depuis Vérification · tags écrits dans 3 fichiers, 2 déplacés dans des dossiers d’album · fichiers vérifiés », « Décisions uniquement, aucune écriture »).

La mention **fichiers vérifiés** concerne l’écriture qui vient de se terminer. L’option **Sauvegarde complète du fichier · Recommandé**, sélectionnée par défaut, conserve la sauvegarde pour vous permettre d’annuler la modification. Avec **Historique de la base uniquement**, BeatNeat enregistre les anciens tags et pochettes avant de libérer la sauvegarde. Lors de l’annulation, il compare le fichier reconstitué à l’original.

Si une demande de Vérification adressée au serveur s’arrête avant le début de l’écriture,
Activité indique **n’a pas démarré** après le nom de l’opération. Si le serveur s’est arrêté
avant d’avoir pu indiquer le résultat et que l’écriture a pu commencer, Activité indique
**Interruption de** suivi du nom de l’opération. Vérifiez les décisions enregistrées, les
modifications des fichiers et l’état de la récupération avant de réessayer.

Les journaux décomposent chaque utilisation de la commande Appliquer en plusieurs étapes.
Pour chaque fichier, ils consignent l’intention d’écrire, la sauvegarde vérifiée, la préparation
d’une copie, sa mise en place et la validation finale, soit sept à neuf étapes par fichier.
Ils enregistrent aussi les événements propres au lot et les approbations. L’historique les
répartissait sur sept onglets. Activité les regroupe par action.

- Une transaction occupe une ligne. Ses événements correspondent aux étapes de son journal.
- Tous les fichiers d’un lot figurent sur la ligne du lot. Si l’historique relie les pochettes à cette application, vous pouvez les annuler ensemble. Ouvrez la ligne pour voir les étapes, y compris une annulation ultérieure. Un retrait peut aussi inclure la réponse à la demande d’actualisation de Plex.
- Les écritures effectuées fichier par fichier à moins de dix minutes d’intervalle sont regroupées
  sur une ligne si elles sont du même type et proviennent de la même source (Vérification, Mode
  automatique ou un outil). Une exécution du mode automatique et son résultat tiennent ainsi
  sur une ligne.
- Les décisions consécutives du même type prises dans Vérification occupent une ligne. Si la
  commande Appliquer utilise les approbations dans les deux minutes qui suivent (« Approuver et
  appliquer maintenant… »), elles figurent sur la ligne de cette opération.
- Une analyse, une synchronisation Plex, une identification, un refus d’appliquer les modifications,
  une conversion en FLAC, une réparation de la dernière trame ou une réparation d’artiste ou
  d’album dans Plex occupent chacun une ligne.
- Le raccourcissement de plusieurs morceaux occupe une ligne.
- Une application d’Ambiance ou de BPM et tonalité occupe une ligne, tout comme une exécution de
  Normalisation du volume ou de Conversion de format.

**Modifications de grande ampleur.** Une ligne compte tous les fichiers de son exécution, même s’il y en
a 10 000. Une grande exécution ne masque jamais les précédentes.

- **Ambiance, BPM et tonalité.** L’unique bouton **Annuler la modification…** de la ligne annule tout ce qui est encore en place. Les détails présentent les morceaux par groupes de 50. Utilisez **Morceaux suivants** ou **Morceaux précédents** pour en voir davantage. La liste séparée des annulations individuelles couvre le groupe actuel de 1 000 fichiers au maximum.
- **Normalisation du volume et Conversion de format.** La ligne n’a pas de bouton
  **Annuler la modification…** pour toute l’exécution. Ses détails énumèrent tous les fichiers, chacun
  avec son propre bouton **Annuler pour…**. Les fichiers dont le traitement a commencé au même
  moment restent dans l’ordre où BeatNeat les a enregistrés, même en changeant de page. Pour
  annuler d’un coup toute une normalisation, utilisez **Annuler la modification…** sur la page de
  l’outil avant de fermer BeatNeat.

Certaines longues séries ne sont pas enregistrées comme une seule exécution. C’est le cas des morceaux
écrits un par un dans Vérification et des tags d’ambiance ou de BPM et de tonalité antérieurs à la
version 0.9.10. Activité lit 1 000 modifications de fichiers d’une telle série. La ligne porte alors
la mention « sans compter les plus anciens » et **Annuler la modification…** ne concerne que les morceaux
qu’elle énumère. Les plus anciens se trouvent dans **Tout le journal**. Si BeatNeat conserve encore le
plan d’une ancienne application d’Ambiance ou de BPM et tonalité (il garde les tâches terminées pendant
30 jours), la ligne la couvre en entier.

**Annuler un groupe d’écritures effectuées depuis Vérification.** Si vous avez écrit les morceaux
un par un et qu’ils figurent sur la même ligne dans Activité, choisissez **Annuler la modification…**
sur cette ligne. L’aperçu énumère les fichiers du plus récent au plus ancien et précise ceux
qui resteront en l’état. Confirmez pour restaurer chaque fichier qui peut l’être à partir de sa
sauvegarde vérifiée. Une seule annulation peut rétablir un morceau que vous avez écrit deux fois,
une pochette enregistrée et annuler les modifications d’une liste de lecture commune à ces morceaux.
Vous pouvez faire une pause entre deux fichiers et choisir **Reprendre**, ou annuler l’opération
pour laisser les autres fichiers en l’état. La ligne indique combien de morceaux sont déjà
restaurés. Si aucun des morceaux restants ne dispose d’une sauvegarde, la ligne indique pourquoi
l’annulation est indisponible. Si la ligne change, rouvrez Activité et vérifiez le nouvel aperçu.

**Annuler la modification d’un seul morceau du groupe.** Ouvrez les détails de la ligne et
choisissez **Annuler pour ce morceau…** à côté du morceau voulu. Les autres restent en l’état.
Si vous avez écrit deux fois le même morceau, la modification la plus récente est proposée en
premier. Un bouton distinct apparaît ensuite pour la modification précédente.

**Annuler les modifications d’un album.** Ouvrez la ligne et choisissez **Annuler pour cet album…**
à côté de l’album. Pour les modifications individuelles effectuées depuis Vérification, les morceaux
doivent avoir le même identifiant de parution enregistré. Deux éditions du même nom restent
distinctes. Si vous avez renommé une sélection avec des sauvegardes, vous pouvez choisir chaque
album dont le renommage est terminé. Seules les modifications de cette entrée sont prises en compte.
Avant de confirmer, vérifiez le nombre de fichiers et le nom de ceux qui resteront inchangés.
Si aucun fichier ne peut être restauré, il n’y a rien à confirmer.

Chaque outil propose les choix que permet son historique. Les modifications enregistrées en
une seule opération restent groupées. Si une ligne regroupe plusieurs opérations, vous pouvez
parfois annuler une partie ou la totalité du lot. Une modification ultérieure ou une sauvegarde
manquante peut empêcher l’annulation.

**Annuler le retrait de plusieurs morceaux.** Chaque morceau dont la copie de récupération est présente
revient.

- BeatNeat nomme chaque morceau qui ne peut pas revenir et en donne la raison. Choisissez à nouveau
  **Annuler la modification…** quand sa copie est de retour dans le dossier de récupération.
- Si la liste a changé en dehors de BeatNeat depuis le passage à la copie conservée, l’annulation laisse toute la liste intacte. Le morceau est restauré, mais ces entrées donnent toujours accès à la copie conservée. Ouvrez la liste indiquée dans votre éditeur de listes de lecture pour les modifier.
- Avant de mettre à jour une liste modifiée, BeatNeat en conserve une copie que vous pouvez restaurer depuis Activité. Si l’annulation réinsère un morceau retiré à côté d’un de ses anciens voisins, vérifiez sa position.

Le bouton **Annuler la modification…** du message de fin d’un renommage ouvre la
confirmation pour ce renommage précis, même si un autre s’est terminé depuis. Dans Activité,
**Annuler le dernier renommage…** sélectionne toujours le renommage le plus récent qu’il est
encore possible d’annuler.

**Pochettes en attente d’écriture.** Si la commande Appliquer n’a pas pu écrire une pochette
approuvée, un bandeau au-dessus des lignes indique les morceaux concernés (« 2 pochettes
confirmées attendent d’être écrites »). Cela peut arriver si l’intégration des pochettes
était désactivée, si BeatNeat s’est fermé ou si une écriture a échoué. La commande
**Écrire maintenant…** répertorie les fichiers dans une seule demande de confirmation et
vérifie l’écriture de chaque pochette. Vous pouvez annuler la modification si la sauvegarde
est conservée. Si un fichier a changé ou a disparu depuis l’application des modifications,
BeatNeat n’y touche pas et garde la pochette enregistrée. Le serveur d’automatisation écrit
les pochettes en attente à son démarrage. Après **Écrire maintenant…** ou **Annuler la
modification…**, la ligne sous la liste indique le résultat. Si une pochette reste en attente,
consultez cette ligne pour en connaître la raison.

Vous pouvez annuler la réparation d’une dernière trame tronquée quelle que soit la stratégie
de sauvegarde. BeatNeat conserve les quelques octets retirés lors de la réparation.
Si la ligne indique **nettoyage en attente**, BeatNeat n’a pas pu lire le fichier réparé ou le
fichier a changé après la réparation. BeatNeat conserve les deux copies et réessaie à chaque
démarrage. Dans **À traiter**, l’avis propose **Réessayer maintenant**. Pour mettre fin aux
tentatives, choisissez **Conserver les deux copies**. Aucun fichier n’est supprimé. Si la dernière
vérification du fichier a échoué, le prochain contrôle d’intégrité le vérifiera de nouveau. Tant qu’un autre
programme garde le fichier ouvert, l’option de conservation vous le signale et ne change rien.
Réessayez une fois le programme fermé.
