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

**Titres des disques.** Le disque 2 d’un coffret peut s’appeler *Night takes*. Pour enregistrer
ce nom, ouvrez **Paramètres > Albums and releases (Albums et éditions) > Editions and dates
(Éditions et dates) > Advanced (Avancé) > Titres des disques**. Activez **Compléter les titres
de disque manquants**. Cette option est désactivée par défaut.

La commande Appliquer complète un titre de disque vide uniquement pour une édition comportant
plusieurs disques. L’album, l’enregistrement, le disque et la piste doivent correspondre à
la liste complète des pistes MusicBrainz enregistrée pour l’édition approuvée. Si vous
renommez l’album pour créer votre propre compilation, le titre du disque reste vide. Le nouveau titre
s’affiche avant l’écriture. Si vous appliquez les modifications immédiatement, un titre de
disque ignoré ne déclenche aucune question supplémentaire. Activité montre le titre ajouté
si les valeurs d’origine des balises ont été enregistrées.

Si la liste est incomplète, le champ reste vide. Relancez la recherche sur le morceau. Si la
page enregistrée pour le premier choix date d’avant la prise en charge des titres de disque,
BeatNeat peut redemander cette seule page quand vous lancez la recherche sur un ou plusieurs
morceaux. Si la réponse ne contient plus cette édition, BeatNeat conserve la liste des
pistes enregistrée. La recherche automatique et Full Auto ignorent cette étape.
Appliquer utilise les données enregistrées.
Full Auto peut ajouter ce titre lors de l’écriture d’autres balises. Si seul le titre de
disque manque, Full Auto n’écrit rien et ne déplace pas le fichier.

Avec cette option, changer d’album ou de disque peut effacer le titre du disque précédent,
même si vous l’avez saisi. La vérification affiche le nouveau titre ou **Supprimé** si aucun
titre n’est confirmé. Conservez l’album et le disque pour garder le titre. Il est aussi
conservé si seule l’orthographe change ou pour le même disque de la même édition. Les titres
contradictoires et les anciennes balises, dont les balises APEv2 des MP3, restent intacts.

Cette option fonctionne avec MP3 et MP2 (ID3v2.3 ou
ID3v2.4), FLAC, Ogg Vorbis, Opus, Monkey's Audio, M4A et MP4. Si le MP3 n’a pas de balise
ID3v2, Appliquer peut en créer une comme d’habitude. L’aperçu indique si votre réglage de
sauvegarde permet d’annuler les changements.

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

**Compléter les noms de tri manquants.** Un lecteur peut classer The Alders à la lettre A
tout en affichant The Alders. Activez **Paramètres > Tags et noms > Noms des artistes >
Avancé > Compléter les noms de tri manquants** pour l’application des changements, même
par lots, et pour le traitement automatique complet. Cette option est désactivée au départ.
La vérification distingue le **Nom de tri de l’artiste** du **Nom de tri de l’artiste de
l’album**. Chacun peut par exemple devenir « Alders, The ».
Le motif de chaque omission apparaît aussi en mode album.

Avec cette option, un changement d’artiste peut effacer son ancien nom de tri, même si
vous l’avez saisi. La vérification affiche le nouveau nom ou **Supprimé** sans remplacement
confirmé. Conservez l’artiste pour garder ce nom de tri. Il est aussi conservé si seule
l’orthographe change, si l’identifiant reste le même ou si le nom de tri contient déjà
les mots du nouveau nom. Si seul un invité est ajouté ou retiré, le nom de tri reste le
même. Si le champ de l’artiste était vide, seul un nom de tri confirmé peut remplacer
l’ancien. Les anciennes balises et les noms contradictoires restent intacts.
Le nettoyage de l’album peut effacer l’ancien nom de tri « Various Artists ». Le traitement
automatique complet ne modifie ces noms qu’en écrivant d’autres tags. La
[commande de remplissage](scanning-and-the-library.md#fill-missing-disc-titles-sort-names-and-artist-lists)
figure aussi dans le menu contextuel de votre sélection dans la Bibliothèque. Elle
complète uniquement les champs vides. Vous pouvez mettre l’écriture en pause et la reprendre.

Si vous supprimez ou remplacez un nom de tri ou un titre de disque avec Appliquer, vous
pouvez annuler ce changement. BeatNeat garde l’original même avec **Historique de la base de
données uniquement**. Vos réglages de sauvegarde habituels s’appliquent aux champs vides.

Pour chaque champ vide, un seul identifiant d’artiste, un seul crédit et un seul nom de tri
doivent correspondre dans les recherches enregistrées pour la parution MusicBrainz approuvée.
Le champ reste vide si plusieurs artistes sont crédités ou si le nom diffère du nom
principal de l’artiste. Les différences de casse, de ponctuation et d’accent sont admises.
Pour actualiser les anciens résultats, lancez l’identification ou la recherche approfondie
sur un ou plusieurs morceaux. Seul l’enregistrement de la première proposition est consulté
à nouveau pour compléter les informations sur l’artiste. Si MusicBrainz est indisponible,
BeatNeat utilise la page enregistrée et explique pourquoi le nom de tri manque.
Le traitement automatique, le traitement automatique complet et l’application des changements
ne lancent pas cette requête supplémentaire. MP3, MP2, M4A,
MP4, FLAC, Ogg Vorbis et Opus acceptent ces champs. Les autres formats ne sont pas pris en
charge. La vérification demande confirmation même si l’application immédiate est activée.
Gardez les sauvegardes complètes pour pouvoir annuler. L’historique de la base de données
ne suffit pas à rétablir un morceau.
