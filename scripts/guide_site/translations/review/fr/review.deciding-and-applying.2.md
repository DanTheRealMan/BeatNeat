Tout approuver affiche un aperçu des seules propositions que le serveur disposant de l’accès
en écriture peut approuver. Si certaines changent avant l’approbation, le résultat indique le
nombre de propositions approuvées et précise lesquelles nécessitent encore une vérification.
Le serveur enregistre jusqu’à 500 approbations à la fois. Si vous arrêtez l’opération, le groupe
en cours se termine et la fenêtre indique le nombre d’approbations enregistrées. Rouvrez
**Tout approuver** pour les autres. Un aperçu reste valable dix minutes sur le serveur actuel.
Après un redémarrage ou à l’expiration de l’aperçu, ouvrez-en un nouveau. Si la connexion se
coupe, la fenêtre vérifie l’identifiant de la demande initiale.

Vous pouvez fermer l’application de bureau pendant qu’elle attend du serveur un aperçu de
suppression, de nom de fichier, du Mode automatique ou de Vérification. L’aperçu resté sans
réponse se ferme avec sa fenêtre. Rouvrez l’outil pour obtenir un aperçu à jour et le confirmer.

**Une confirmation.** Par défaut, **Appliquer**, **Approuver et appliquer maintenant…** et
**Rename only… (Renommer uniquement…)** ouvrent la fenêtre **Appliquer les modifications**.
Si vous activez **Apply approved changes immediately (no confirmation window) (Appliquer immédiatement
les modifications approuvées sans fenêtre de confirmation)**, l’application de bureau peut effectuer
une écriture courante sans vous redemander votre accord, même avec `Ctrl+Enter`. BeatNeat vous demande
toujours de confirmer la suppression d’un champ ou de faire un choix, par exemple si l’espace manque
pour les sauvegardes. L’[intégration des pochettes](#embedding-artwork) a sa propre option.
Le retrait de fichiers et l’annulation d’une modification demandent toujours confirmation.
Quand la fenêtre s’ouvre, elle présente d’abord un récapitulatif.

1. Le titre indique l’action et le nombre d’éléments concernés (« Appliquer 48 modifications »).
   La même ligne porte une pastille ambrée **Modifie les fichiers**. À droite, **Writing should
   take (Durée estimée de l’écriture)** indique le temps que devrait prendre l’écriture. Cette
   estimation apparaît après cinq écritures sans incident dans cette bibliothèque.
2. **Les problèmes apparaissent en premier.** Si le fichier d’un morceau a changé sur le disque
   ou si son approbation n’est plus à jour, le morceau est écarté et reste dans Vérification.
   Si la destination existe déjà, le fichier conserve son nom. Le manque d’espace pour les
   sauvegardes est également signalé ici.
3. Le bandeau d’écriture indique le nombre de fichiers et de modifications et précise ce qui
   sera écrit. BeatNeat sauvegarde et vérifie d’abord chaque fichier. Sans sauvegardes conservées,
   Activité garde une trace de l’opération mais ne permet pas d’annuler les modifications des fichiers.
   La fenêtre compte les pochettes enregistrées que BeatNeat peut intégrer. Pour chacune, elle indique
   le morceau, la source, les dimensions et la taille en kB.
4. À partir de deux fichiers, vous voyez **Changes by kind (Modifications par type)** (les
   fichiers concernés par de nouveaux tags, noms de fichiers, dossiers, pochettes, genres ou
   retraits) et **Fields changed most (Champs les plus modifiés)** (le nombre de modifications
   par champ), puis **Most changes (Le plus de modifications)** (les albums les plus touchés,
   identifiés par le titre et l’artiste de l’album, ou les artistes si vous cliquez sur
   **Artists (Artistes)**) et **Needs care (Points à surveiller)** (les listes de lecture qui
   suivent un déplacement, chacune avec son chemin, les pochettes remplacées, les fichiers envoyés
   à la Corbeille et la mise à jour ultérieure de Plex si la synchronisation automatique avec
   Plex est activée dans Paramètres).
5. **Afficher toutes les modifications** ouvre une liste unique des modifications de tags et de
   chemins. Chaque ligne indique le morceau, le champ, la valeur actuelle barrée et la nouvelle
   valeur. Un changement de nom occupe une ligne **File name (Nom du fichier)** et un déplacement
   une ligne **Location (Emplacement)**. La liste affiche 50 modifications par page, nombre que
   vous pouvez régler avec **Lignes par page**. Elle recherche un morceau, un champ, une valeur
   ou un chemin de fichier au fil de la saisie, filtre par type (chaque filtre affiche son
   compteur) et trie toutes les modifications selon la colonne sur laquelle vous cliquez. Si
   deux copies d’un morceau portent le même nom, le fichier apparaît sous le nom de chacune.
   Pour un très grand lot, les deux graphiques se replient tant que la liste reste ouverte.
   Pour un seul fichier, les modifications s’affichent immédiatement.
6. **Déroulement** déplie les étapes de la transaction. À côté du titre, **Annulation possible**
   signale que toute la modification peut être annulée (dans Outils).
7. L’unique bouton reprend le texte du titre. `Ctrl+Enter` l’active, `Enter` ne l’active jamais
   et `Esc` annule l’opération. Pendant le comptage des modifications d’un grand lot, le bouton
   et `Ctrl+Enter` restent inactifs et le pied de fenêtre indique « Comptage des modifications… ».
   Rien n’est écrit avant que vous puissiez examiner les modifications prévues. Si le comptage
   échoue, toutes les modifications s’affichent page par page et le bouton devient alors actif.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../images/apply-changes-midnight.png">
  <img src="../images/apply-changes-daylight.png" alt="La fenêtre Appliquer les modifications présente un fichier écarté, 36 fichiers avec 101 modifications, deux graphiques, les albums les plus touchés et le bouton de confirmation." width="900">
</picture>

Si l’application des modifications renomme ou déplace le fichier, aucune deuxième confirmation
n’est demandée après l’aperçu. Le changement de nom ou le déplacement figure sur une ligne du
tableau unique.
