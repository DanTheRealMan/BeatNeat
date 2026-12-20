**Chemins et changements de nom.**

- En mode **Conserver le chemin et le nom du fichier (tags et illustrations uniquement)**,
  la commande Appliquer met à jour le fichier sur place. BeatNeat prépare le fichier à part,
  puis le met en place sans écraser un fichier présent à la destination. Avec un modèle de
  nommage, BeatNeat place les données préparées à la destination affichée.
- Dans la fenêtre de confirmation commune, un changement de nom dans le même dossier apparaît
  sur une ligne **File name (Nom du fichier)**. Un changement de dossier apparaît sur une
  ligne **Location (Emplacement)**. Il s’agit d’un déplacement, jamais présenté comme la
  suppression d’un morceau. Si vous annulez la confirmation, aucune modification n’est appliquée.
- Si la destination appartient déjà à un autre fichier, BeatNeat le laisse intact, applique les
  métadonnées et les illustrations approuvées au chemin actuel du fichier source et signale
  que le renommage a été ignoré.
- Si une illustration était sélectionnée lors de l’approbation de la proposition, le même
  aperçu indique le changement de pochette. La transaction vérifiée pour l’illustration suit
  automatiquement celle des métadonnées.

**Après l’application des modifications.** Vérification conserve la position de défilement et
sélectionne la prochaine ligne restante selon l’ordre qui précédait l’application. L’approbation,
l’actualisation des lignes triées et des détails puis le passage à la suite s’affichent en une
seule transition. La première ligne de la liste ne s’intercale jamais si elle est sans rapport
avec le morceau. La sélection ne suit pas un fichier renommé à sa nouvelle position dans le tri.
Si vous aviez sélectionné la dernière ligne, BeatNeat sélectionne la ligne précédente la plus proche.

**Confirmation et ordre des écritures.**

- Par défaut, le réglage **Paramètres > Sauvegarde et récupération > Writes (Écritures) > Apply confirmation (Confirmation avant application)**
  prévoit une demande de confirmation. Si vous activez **Apply approved changes immediately (no confirmation window) (Appliquer immédiatement les modifications approuvées sans fenêtre de confirmation)**,
  l’application de bureau peut effectuer les modifications courantes sans poser la question
  habituelle. BeatNeat vérifie toujours la source, la sauvegarde, refuse les conflits de
  destination et enregistre la modification dans Activité. La possibilité d’annuler une
  modification du fichier dépend de la sauvegarde. Les écritures par MCP, par l’API et en ligne
  de commande exigent toujours les identifiants exacts de confirmation. Un plan qui contient
  des valeurs pour l’œuvre et le mouvement affiche toujours sa confirmation. La commande
  Appliquer demande aussi toujours confirmation avant la suppression explicite d’un champ,
  même pour une ancienne approbation. La question nomme les champs et indique le nombre de
  fichiers pour lesquels une sauvegarde vérifiée sera conservée.
- Même avec l’option **Historique de la base uniquement (les modifications du fichier ne peuvent plus être annulées après validation)**, BeatNeat conserve l’original de chaque fichier
  pour lequel vous avez explicitement demandé la suppression d’un champ. Si la commande Appliquer
  intègre ensuite une pochette enregistrée, cette sauvegarde est aussi conservée. L’annulation
  restaure d’abord la pochette puis les tags. Les autres fichiers suivent votre réglage de
  sauvegarde, sauf si le lot nécessite toutes ses sauvegardes, par exemple pour une modification
  commune d’une liste de lecture.
- Pendant l’écriture d’un fichier, vous pouvez mettre en attente l’application de modifications
  approuvées à un autre fichier individuel. BeatNeat écrit les fichiers l’un après l’autre.
  Pour une bibliothèque sur un partage SMB, des mises en place simultanées multiplieraient les
  conflits d’accès et compliqueraient l’ordre des restaurations en cas d’échec. Les contrôles
  préalables et les demandes aux fournisseurs se poursuivent en parallèle. Vérification reste
  disponible. La file d’attente conserve le chemin exact et l’autorisation associée au candidat
  choisi. Son exécution ne déplace pas votre sélection dans Vérification. La mise en attente
  de la commande Approuver et appliquer laisse se poursuivre la recherche de pochette d’un
  autre morceau.
- **Approuver et appliquer** peut continuer pendant les mises à jour automatiques de Plex,
  les recherches sur d’autres morceaux et le traitement d’autres morceaux dans la bibliothèque.
  Si une autre tâche empêche l’application des modifications aux morceaux sélectionnés, la
  commande est mise en attente. L’approbation et toute confirmation d’écriture nécessaire
  précèdent cette attente. Vérification et Activité indiquent la tâche bloquante et le nombre
  d’applications en attente. Les commandes confirmées s’exécutent dans l’ordre de vos clics
  et conservent votre sélection. Si le plan change ou si vous annulez, l’approbation reste
  dans Approuvées et le fichier reste intact. À la fermeture de la fenêtre, un message indique
  combien de commandes resteront en attente dans Approuvées. Si le serveur d’automatisation
  ne peut plus fournir l’aperçu d’une commande en attente, Vérification vous invite à vérifier
  de nouveau la proposition actuelle. **Appliquer**, **Application par lot** et **Tout approuver**
  restent disponibles pendant les mises à jour automatiques de Plex.
- Si une autre tâche bloque une pochette confirmée après l’écriture des tags du morceau,
  la ligne affiche **Appliqué · Pochette en attente**. À la fermeture, le message indique
  le nombre de pochettes en attente en plus des commandes en file d’attente. Au démarrage,
  l’application de bureau ou le serveur d’automatisation qui détient l’accès en écriture
  réessaie d’écrire l’image enregistrée. Si le morceau a changé entre-temps, Vérification
  vous invite à le vérifier de nouveau.

Le réglage **Stratégie de sauvegarde** sous **Paramètres > Sauvegarde et récupération > Sauvegardes et annulation**
est défini par défaut sur **Sauvegarde complète du fichier · Recommandé**. Avec **Historique de la base uniquement (les modifications du fichier ne peuvent plus être annulées après validation)**,
BeatNeat crée et vérifie toujours une copie de récupération. En général, il libère cette copie
une fois que l’écriture et la mise à jour de la bibliothèque ont toutes deux réussi. Activité
conserve la trace de l’opération mais ne permet plus d’annuler cette modification du fichier.
Lorsqu’une sauvegarde est nécessaire, par exemple pour annuler la suppression explicite d’un
champ, BeatNeat la conserve. Ces règles valent aussi pour la ligne de commande, l’API et MCP.

**Reprendre une application de modifications antérieure.**

- Si une ancienne ligne approuvée correspond à une écriture déjà effectuée sur le disque mais
  que l’actualisation de la bibliothèque est restée inachevée, **Appliquer** reprend cette
  actualisation sans écrire le fichier une deuxième fois. Répéter à l’identique une opération
  déjà terminée est également sans danger. Si la destination ou la sauvegarde a changé depuis,
  l’application demande une proposition actualisée et une nouvelle approbation au lieu de
  signaler une erreur de transaction générique.
- Dans les anciennes approbations, un champ Album, Date ou Genre vide pouvait signifier
  « conserver la valeur actuelle ». Avant l’aperçu, BeatNeat renouvelle ces approbations en
  indiquant explicitement les valeurs à utiliser. Le contrôle ne signale ainsi aucune fausse
  divergence avec l’instantané immuable. La vérification de la correspondance exacte entre
  la décision et le manifeste reste tout aussi stricte.
- Pour les lignes qui indiquent encore **Récupération requise**, consultez
  [Activité, annulation et récupération](activity-undo-and-recovery.md).
