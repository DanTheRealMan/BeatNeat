## Écritures interrompues

Une écriture peut être interrompue. Par exemple, un programme comme Plex peut ouvrir le nouveau
fichier immédiatement, ou BeatNeat ou son serveur d’automatisation peuvent être fermés en plein
traitement automatique. Si les octets permettent d’établir ce qui s’est passé, BeatNeat termine
ou clôt l’écriture. Dans le cas contraire, elle reste à l’état **Récupération requise**.

- **Écriture de tags interrompue par un programme.** Si le fichier contient déjà exactement
  les octets approuvés et que la sauvegarde correspond à l’original à l’octet près, BeatNeat
  enregistre l’écriture comme terminée. Il le fait immédiatement lors de l’utilisation de la
  commande Appliquer ou du mode automatique, ou au prochain démarrage. Pour une ligne indiquant
  **Écriture effectuée non consignée**, la commande **Rapprocher l’inventaire** enregistre
  l’écriture et met à jour Bibliothèque et Vérification sans écrire dans le fichier.
- **Écriture de pochettes.** Le même principe s’applique si le fichier contient exactement la
  nouvelle pochette et si la sauvegarde contient l’original. Sur un partage réseau, le fichier
  remplacé peut recevoir un nouvel identifiant et un nouvel horodatage. L’écriture est consignée
  comme terminée au prochain démarrage ou à l’aide de **Rapprocher l’inventaire**. Si le retour
  à l’état précédent était en cours ou si le fichier ou la sauvegarde a changé, l’écriture de
  pochette reste à l’état **Récupération requise**.
- **Renommage dont l’ancien nom reste visible** (0.8.65). Sur un partage réseau, l’ancien nom peut
  rester affiché un moment après la suppression de l’original si un autre programme garde le
  fichier ouvert. Les commandes Appliquer et Renommer revérifient la présence du fichier pendant
  environ cinq secondes. Si le nom figure encore dans la liste mais que le fichier ne peut plus
  être ouvert, la suppression est en cours. BeatNeat enregistre l’écriture comme terminée et
  ajoute une note. Seul un fichier encore présent qu’il est possible d’ouvrir est considéré
  comme non supprimé.
- **Lots interrompus** (0.8.65). Un lot ne reste en attente que tant qu’au moins un de ses fichiers
  nécessite une récupération. Dès que le cas de chaque fichier est réglé, le prochain démarrage
  ou la commande **Rapprocher l’inventaire** clôt le lot. Sélectionnez le lot avec ses fichiers
  pour tout clore en une fois. Une fois le lot clos, vous voyez le nombre de fichiers écrits,
  de fichiers restaurés et de fichiers dont le traitement n’a pas commencé.
- **Annuler toutes les écritures de ce lot** (0.8.65). Si une application par lot s’est arrêtée
  en conservant les fichiers écrits, sa ligne propose **Annuler toutes les écritures de ce lot…**.
  La ligne d’état indique le nombre de fichiers à mesure que BeatNeat les vérifie. Si certains
  ont été réparés avant l’écriture de leurs tags, vous choisissez d’annuler aussi les réparations
  ou de les conserver. Comme pour toute annulation, les réparations sont conservées sauf demande
  contraire de votre part. La confirmation précise ce qui sera conservé, puis énumère tous les
  fichiers du plus récent au plus ancien. Chaque fichier est restauré à son emplacement d’origine
  depuis sa sauvegarde vérifiée au moyen de sa propre annulation. La tâche propose les commandes
  **Mettre en pause**, **Reprendre** et **Annuler…** dans la barre d’activité et sur la page Accueil.
  - Si un fichier a changé depuis son écriture par le lot ou n’a pas de sauvegarde à restaurer,
    BeatNeat le laisse en l’état et en indique la raison. Il restaure tout de même les autres.
    Si le dossier de sauvegarde d’un fichier ne répond pas, par exemple si un partage est
    indisponible, BeatNeat laisse aussi ce fichier en l’état. Il le propose à nouveau dès que
    le dossier répond.
  - Si le serveur d’automatisation détient l’accès en écriture, l’annulation s’exécute sur ce
    serveur, comme les autres annulations lancées depuis Activité. Si un autre programme détient
    cet accès, le bouton reste cliquable et son infobulle indique pourquoi. Un clic indique qui
    écrit et, si possible, demande s’il faut passer cette fenêtre en écriture.
  - Seuls les fichiers indiqués dans la confirmation sont restaurés. Un fichier prêt plus tard
    attend la prochaine confirmation.
  - La ligne de l’application par lot indique ensuite ce qui a été restauré et donne la raison
    pour chaque fichier laissé en l’état.
  - Si vous relancez l’opération, seuls les fichiers restants sont restaurés. Pendant l’opération,
    le lot est signalé comme étant en cours d’annulation et BeatNeat refuse un deuxième lancement.
    Si l’opération s’est arrêtée à la fermeture de BeatNeat, le prochain démarrage ou la commande
    **Rapprocher l’inventaire** la clôt.
  - Cette option n’est pas proposée si le lot a été entièrement écrit (utilisez son propre bouton
    **Annuler la modification…**), s’il a été entièrement restauré, si aucun fichier n’a été écrit
    ou si aucun de ses fichiers n’a de sauvegarde à restaurer. La ligne du lot indique pourquoi.
