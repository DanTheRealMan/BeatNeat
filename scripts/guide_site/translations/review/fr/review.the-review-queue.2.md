- Le champ de recherche au-dessus de la liste (appuyez sur `/` pour lancer une recherche)
  filtre les propositions d’après le nom ou le chemin du fichier, l’artiste, le titre et l’album
  actuels ou proposés, le fournisseur, l’état, le résultat du contrôle de durée et l’explication
  de la proposition. Si vous saisissez plusieurs termes, ils doivent tous correspondre. Vous
  pouvez aussi retrouver les sources endommagées d’après le type de dommage (« mpeg header »,
  « truncated »). Le filtrage ne modifie jamais les propositions enregistrées.
- Les lignes ont une couleur neutre. Les lignes sélectionnées sont en indigo clair.
- Cliquez avec le bouton droit sur une proposition (ou appuyez sur `Shift+F10` ou sur la touche
  Menu) pour accéder à toutes les actions de la barre de décision, du menu Approuver et du
  menu **Plus** qui portent sur la sélection. Les commandes pour revérifier toute la liste ou
  annuler la dernière modification restent dans Plus. Les actions sont regroupées par fonction.
  Vous trouverez aussi Lire, Ouvrir le dossier contenant le fichier, Voir dans la bibliothèque,
  Copier le chemin, Synchroniser avec Plex et les actions sur la pochette de la proposition.
  Voir [Menus contextuels](the-desktop-app.md#right-click-menus).
- **Fiche de survol.** Laissez le pointeur environ une seconde sur une ligne. Une petite fiche
  apparaît à côté du pointeur et résume la proposition. Elle suit le pointeur le long de la ligne
  et reste dans la fenêtre. Elle indique l’état et le nom du fichier (les dommages en premier si
  le fichier est endommagé), le verdict, la fiabilité retenue et uniquement les valeurs modifiées
  (l’ancienne valeur barrée, puis la nouvelle, avec une mention si l’album est déjà correct).
  La rubrique **Vérifier avant d’approuver** présente au plus deux
  motifs, en commençant par celui qui demande une écoute, puis les doutes sur le fichier ou
  le morceau et enfin les avertissements (et N de plus dans « Pourquoi cette proposition ? »). La fiche indique aussi les sources qui concordent, celles
  qui divergent ou celles qui ont servi, ainsi que les règles vérifiées. Elle reste ouverte tant
  que le pointeur est dessus. Éloignez-le, faites défiler la liste ou appuyez sur n’importe quelle
  touche pour la fermer. Si vous sélectionnez plusieurs lignes, le survol de l’une d’elles résume la sélection
  (« 3 à vérifier · 1 à écouter »). Après une annulation, la fiche indique **Modification annulée** et compte ce morceau séparément des morceaux sous **Appliquées**. Si la fiche est longue, placez le pointeur dessus pour la faire défiler au-dessus ou au-dessous du morceau. La fiche ne
  prend jamais le focus clavier (sélectionnez la ligne et lisez **Pourquoi cette proposition ?**),
  n’écrit jamais rien et ne se crée que pour la ligne sur laquelle vous vous arrêtez.
  **Paramètres > Identification et recherche > Vérification > Survol d’une ligne de Vérification**
  (`review_row_hover`) permet de choisir entre la fiche (par défaut), une simple infobulle
  avec le chemin et le verdict, ou aucun affichage.

**États et couleurs des lignes.**

| Ce que vous voyez | Signification |
|---|---|
| Valeurs en indigo | Les modifications attendent votre décision. |
| Valeurs encadrées d’indigo | L’approbation a figé les valeurs exactes. Rien n’est écrit avant l’utilisation d’Appliquer. |
| **Appliqué** ou **Annulé** | L’écriture dans le fichier par Appliquer a clos la proposition. Annuler la modification restaure le fichier et laisse la proposition close. **Approuver** et **Garder tel quel** restent donc indisponibles. Pour rechercher une nouvelle proposition, choisissez **Plus > Relancer la recherche**. |
| **Rien à modifier** | Toutes les valeurs proposées correspondent déjà au fichier. Le bouton indique **Approuver tel quel** (voir [Approuver tel quel](#approve-as-is)). Vous pouvez tout de même choisir une pochette au préalable. |
| **Prêt · Changement du nom ou du chemin** | Seul le nom ou le chemin du fichier diffère encore. La ligne reste dans cet état jusqu’à l’approbation. |
| **Album à recontrôler** | Une ancienne règle a attribué à l’album le titre d’une compilation. **Plus > Recontrôler les albums sélectionnés** lance une recherche approfondie que vous pouvez interrompre. Pour les propositions en attente, vous pouvez aussi accepter les choix affichés avec **Approuver** ou **Approuver et appliquer maintenant…**. **Tout approuver** (Bibliothèque) ignore ces lignes. |
| **Nom de fichier différent** (ligne d’avertissement) | Le morceau trouvé par la recherche ne correspond pas au nom du fichier. Vérification affiche les deux noms. Approuver enregistre vos choix pour la commande Appliquer. Cochez **Conserver** sur la ligne Nom du fichier pour conserver le nom actuel, ou choisissez **Relancer la recherche**. Si la recherche retrouve le même morceau, Vérification le signale. **Tout approuver** ignore ces lignes. |
| Ligne rouge, badge *Source endommagée · ...* | Le fichier est une [source endommagée](#damaged-sources-manual-review). |
| Badge *Contrôlé par une version antérieure. Recontrôler.* | Une ancienne version du contrôle d’intégrité a lu le fichier. Le résultat enregistré n’est plus fiable et n’est jamais comptabilisé comme un dommage. Le [contrôle d’intégrité](tools.md#integrity-check) permet de l’actualiser. Appliquer vérifie à nouveau le fichier avant d’y écrire. Si cette vérification est impossible, Appliquer l’écarte avec la mention *Recontrôler d’abord*. |

Pour une même entrée de l’inventaire, une décision appliquée antérieurement ne prend jamais
le pas sur une proposition plus récente en cours. Vérification n’affiche que la proposition
actuelle sur laquelle vous pouvez agir. L’ancienne décision reste dans Activité. Si seule la
pochette est écrite, la proposition en attente est conservée. Vous pouvez donc intégrer la
pochette avant d’approuver les métadonnées et décider de ces dernières par la suite.

La comparaison signale précisément les modifications qui pourraient passer inaperçues.
**Majuscules et minuscules uniquement**, **Espaces uniquement**,
**Style de ponctuation**, **Caractères ressemblants**,
**Caractères invisibles** et **Mêmes lettres, encodage différent** expliquent les différences de style. Vérification marque
les caractères modifiés à côté de la valeur actuelle. **Conserver** préserve la valeur exacte
du fichier, y compris les caractères d’aspect similaire. Si seul le style de l’apostrophe diffère,
le nom du fichier et son dossier restent inchangés.

Vérification propose la date la plus précise que justifient les indices de parution. Si le
fichier contient déjà une date plus précise qui concorde avec ces indices, elle est conservée.
Un 1er janvier utilisé comme date par défaut peut être remplacé par l’année seule. Si les dates
divergent, l’application de bureau et le navigateur affichent les deux. Utilisez **Conserver**
pour garder la date actuelle ou approuvez la date proposée. Tout approuver utilise la date
proposée sauf si vous avez coché **Conserver**. L’approbation enregistre le choix pour Appliquer.

Si une approbation antérieure à la version 0.8.65 ne comporte que l’année et que le fichier
contient une date plus précise de cette même année, Vérification affiche cette date et vous
demande une nouvelle approbation. Appliquer laisse ce morceau en attente jusqu’à ce que vous
l’approuviez à nouveau.

Une approbation peut aussi contenir un nom de **Band's preferred spellings** pour un artiste que
vous écrivez autrement dans **Noms des artistes**. Votre choix passe en premier : Appliquer n’écrit
pas cette approbation et indique pourquoi. Annulez l’approbation, puis approuvez à nouveau le
morceau.

Si vous choisissez une orthographe plus tard et que l’artiste approuvé reste le même, ce nom garde aussi l’orthographe approuvée dans les crédits de l’album. Le choix explicite de conserver un champ reste prioritaire.

Vérification affiche un artiste tel qu’une approbation l’écrit : d’abord votre choix, puis une
graphie préférée. Si vous choisissez une autre graphie après l’affichage des morceaux, ceux de cet
artiste restent dans Vérification lorsque vous en approuvez plusieurs, et la raison est indiquée.
Regardez-les à nouveau, puis approuvez-les.

Le contrôle du nom du fichier reconnaît les pseudonymes vérifiés des artistes et les noms
de fichiers au format `Artist - Album` ou `Album - Track number - Title` lorsqu’ils concordent
avec la proposition.
