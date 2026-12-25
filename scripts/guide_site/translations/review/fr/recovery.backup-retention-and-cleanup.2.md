L’aperçu de **Effacer toutes les sauvegardes…** indique quelles sauvegardes de transactions
terminées peuvent être retirées sans risque et en précise le volume total.

- Sous Windows, l’option recommandée pour les dossiers locaux regroupe les sauvegardes avant de
  les déplacer en une fois vers la Corbeille. L’option
  **Supprimer définitivement (irrécupérable)**
  affiche un avertissement indiquant que toute récupération sera impossible. Choisissez-la
  uniquement si vous souhaitez effectuer cette opération irréversible.
- Quel que soit le mode choisi, les dossiers de sauvegarde actifs, à récupérer, accessibles
  indirectement ou inconnus restent protégés.
- BeatNeat conserve aussi les sauvegardes d’une modification interrompue et celles de chaque
  morceau de son lot. L’aperçu en indique le nombre. Si vous voulez les retirer, terminez d’abord
  la modification avec **Réessayer maintenant** sur la page **Accueil**.
- Les transactions terminées restent dans Activité. Après le nettoyage, il n’est plus possible
  de les annuler à partir de leurs sauvegardes.
- Dans Paramètres, la barre de progression se met à jour à chaque fichier traité. Activité
  consigne sous le même identifiant d’opération le démarrage (« Démarré »), puis le résultat
  (« Terminé », « Échec » ou « Bloqué »).
- L’aperçu compte chaque transaction une seule fois, même si le journal contient de nombreuses
  entrées pour chaque écriture terminée. Vous pouvez ainsi examiner de grands ensembles de
  sauvegardes.

**Mettre en pause, Reprendre et Annuler…** La commande Effacer toutes les sauvegardes…
lance une seule tâche de longue durée. L’aperçu vérifie les dossiers de sauvegarde,
puis le nettoyage les retire après votre confirmation. Sur une grande bibliothèque, l’aperçu
d’une page (jusqu’à 10 000 transactions) prend plus d’une minute et le nettoyage de 30 000
fichiers prend environ 15 s sur un disque local, davantage sur un partage réseau.

- **Mettre en pause** suspend l’aperçu avant le dossier de sauvegarde suivant ou le nettoyage
  entre les sauvegardes de deux transactions. La pause ne rétablit aucune sauvegarde
  déjà retirée. Les autres restent sur disque, même si vous fermez BeatNeat. La barre d’activité indique
  où la tâche a été mise en pause (par exemple « N sur M fichiers traités »).
- **Reprendre** vérifie de nouveau ce qui reste à traiter. Vous pouvez aussi choisir
  **Effacer toutes les sauvegardes…**, qui propose **Reprendre à N sur M**
  ou **Recommencer**. Si c’est le nettoyage qui était en pause, BeatNeat vous demande ensuite
  de confirmer à nouveau le retrait de ces seules sauvegardes. Une confirmation ne sert jamais
  deux fois. Si vous refusez, la tâche reste en pause.
- **Annuler…** vous demande d’abord confirmation puis abandonne le reste de la tâche. Les
  sauvegardes déjà retirées le restent, dans la Corbeille si elles y ont été envoyées. Les
  modifications correspondantes ne peuvent plus être annulées.

La commande **Effacer les copies de travail inachevées…**
se trouve à la ligne Copies inachevées. Elle retire les copies incomplètes
que la récupération a mises de côté au démarrage après l’interruption d’une application de
modifications, d’une écriture de pochette ou d’une annulation avant toute mise en place.
Ces copies se trouvent dans le sous-dossier `interrupted-stage` du dossier de sauvegarde.
Ni la commande Effacer toutes les sauvegardes… ni la règle de conservation
ne sélectionnent ce sous-dossier.

- **Aperçu** indique le nombre de dossiers, de fichiers et d’octets à retirer et à
  conserver. Une copie reste en place si son opération nécessite encore une récupération
  ou n’est pas terminée.
- Confirmez l’aperçu pour envoyer les dossiers concernés vers la Corbeille de Windows. La tâche
  affiche le pourcentage de dossiers retirés et estime le temps restant. Les commandes
  Mettre en pause et Annuler… prennent effet entre deux dossiers.
- Reprendre… présente un aperçu des dossiers qui restent à traiter pour cette tâche
  et demande une nouvelle confirmation.
- L’API, MCP et le terminal utilisent `maintenance.interrupted_stage.preview` et `.clear`.
  Au lancement de la tâche, fournissez les identifiants des opérations non protégées de l’aperçu.
  Pour reprendre, confirmez à nouveau les identifiants des opérations restantes.
- Si vos sauvegardes sont sur le réseau, ce nettoyage est indisponible car la Corbeille de
  Windows n’est pas accessible.
- BeatNeat reconnaît les dossiers d’opérations actuels dont le nom comporte 32 caractères et
  les anciens dossiers nommés d’après l’empreinte du manifeste sur 64 caractères. Il se fonde
  sur les justificatifs de transaction, qui sont enregistrés par ajout uniquement. Si plusieurs
  justificatifs de fin de transaction renvoient au même ancien dossier, celui-ci n’est compté et retiré qu’une fois.
  Les dossiers à récupérer, inconnus, liés ou modifiés restent protégés.
