**Pendant une approbation ou l’application de modifications**, une ligne au bas de Vérification,
près de la barre ambrée d’application, décrit le déroulement étape par étape. Pour plusieurs
fichiers, elle indique aussi le nombre de fichiers traités, le temps restant (« 12 of 20 files
done · 60% · about 1 min left », soit 12 fichiers sur 20 traités, 60 %, environ 1 min restante)
et le fichier en cours d’écriture. Vous pouvez y lire « Recording the approval… » (Enregistrement
de l’approbation…), « Reading the file's current tags… » (Lecture des tags actuels du fichier…),
« Checking space in the recovery folder… » (Vérification de l’espace dans le dossier de récupération…),
« Backing up 1 file to the recovery folder… » (Sauvegarde d’un fichier dans le dossier de
récupération…), « Writing tags… » (Écriture des tags…), « Verifying the file… » (Vérification du
fichier…) et « Updating the Library… » (Mise à jour de la bibliothèque…). La barre d’activité
au bas de la fenêtre affiche la même tâche puis, à la fin, le travail accompli et l’heure de fin.
La fenêtre reste réactive pendant toute l’opération.

Les commandes de décision et de modification du morceau restent en attente jusqu’à la fin de
la tâche. Vous pouvez examiner une autre ligne entre-temps. **Cancel… (Annuler…)** apparaît
pendant les contrôles préalables à l’écriture. Ces contrôles ne modifient rien. Si vous
annulez, le fichier reste en l’état et l’approbation est maintenue. L’écriture elle-même n’est
jamais interrompue. La sauvegarde, la vérification et la consignation dans le journal vont à
leur terme. Pour annuler la modification, il faut avoir conservé la sauvegarde.

| Autre commande | Fonction |
|---|---|
| **Intégrer la pochette choisie** (volet des indices, Pochettes) | Disponible dès que vous sélectionnez une pochette candidate. Seule la pochette est écrite. Cette action n’approuve et n’applique aucune proposition de titre, d’artiste, d’album ou de chemin. |
| **Annuler la dernière modification de tags ou de chemin** (Plus) | Si la sauvegarde a été conservée, BeatNeat reconstitue la dernière écriture terminée à partir de son enregistrement, vérifie le fichier actuel et restaure la sauvegarde à l’identique, pochette comprise. Si le fichier a changé ou si son état est incertain, la commande explique pourquoi elle s’est arrêtée. Après un redémarrage, utilisez **Annuler la modification…** dans Activité si l’application des modifications a écrit une pochette. |
| **Undo the last bulk apply (Annuler la dernière application par lot)** (Plus) | Si toutes les sauvegardes ont été conservées, la fenêtre qui détient l’accès en écriture restaure les fichiers, en commençant par le dernier modifié. Activité conserve la progression du lot après un redémarrage. Si le lot a écrit des pochettes, utilisez le bouton d’annulation sur la ligne du lot dans Activité pour restaurer aussi les pochettes. S’il y a plusieurs modifications, le bouton **Annuler les N modifications…** en indique le nombre. |
| **Ouvrir la source** (volet des indices) | Disponible uniquement pour une URL HTTPS de fournisseur figurant sur la liste des adresses autorisées. La page ne s’ouvre que si vous cliquez sur la commande. |
| **Chercher sur MusicBrainz**, **Chercher sur Discogs** (volet des indices) | Préparent des recherches encodées de portée limitée à partir de la proposition sélectionnée. Elles ne s’ouvrent que si vous cliquez sur la commande. |

L’affichage de Vérification ne contacte jamais ces sites. Seul un clic explicite ouvre la page.
Les liens aident à consulter les sources et à effectuer des recherches. Ils n’importent aucune
donnée de Discogs et ne modifient aucune proposition.

Sélectionnez un seul morceau et choisissez **Plus > Discogs styles… (Styles Discogs…)** ou
**Discogs styles… (Styles Discogs…)** dans le menu du morceau. Choisissez **Look up styles
(Rechercher les styles)** pour consulter les styles de la parution associée sur Discogs. Le lien
**Data provided by Discogs (Données fournies par Discogs)** à côté de chaque style ouvre la
parution exacte. Si un style correspond à un genre MusicBrainz, le bouton **Add (Ajouter)**
affiche le nom du genre. Cette commande présente les genres actuels et proposés du morceau avant
une confirmation d’écriture distincte. Le résultat contient un lien vers le compte rendu de
l’écriture dans **Activity & Undo (Activité et annulation)**.

Pour gérer cette recherche, utilisez **Offer genres from Discogs styles (Proposer des genres à
partir des styles Discogs)** dans **Paramètres > Tags et noms > Genres**.
Si ce réglage est désactivé, la boîte de dialogue indique où l’activer et rend **Look up styles
(Rechercher les styles)** indisponible.

<a id="discogs-style-genre-proposals"></a>

**Les styles Discogs comme propositions de genres.** Par défaut, un style Discogs ne devient
un genre que si vous le choisissez de cette façon. Pour recevoir automatiquement ces propositions,
activez **Offer matching Discogs styles as genre proposals (Proposer comme genres les styles
Discogs correspondants)** (`genre_discogs_style_proposals`, désactivé par défaut) dans le même
groupe.

- Quand la recherche établit avec certitude la parution Discogs exacte d’un morceau, elle consulte
  les styles de cette parution.
- Chaque style qui correspond à un genre MusicBrainz rejoint les genres de la proposition sous
  son nom MusicBrainz. Si la proposition ne contient aucun genre, elle conserve ceux du fichier
  et y ajoute le genre correspondant à la suite.
- La proposition l’affiche sous forme de pastille de genre supplémentaire et ses indices incluent
  un lien vers la parution Discogs.
- Vous pouvez approuver, modifier ou appliquer cette proposition comme toute autre. Retirez la
  pastille pour écarter ce genre.

Cette fonction nécessite **Discogs catalog (Catalogue Discogs)** avec un jeton, **Discogs release
proof (Preuve de parution Discogs)** et **Exact source edition (Édition source exacte)**. Elle
s’applique aux recherches lancées après son activation et reste propre à cet ordinateur. Les
profils de paramètres ne la transmettent pas.

**Les décisions groupées** mettent uniquement à jour l’état des propositions candidates et de
la vérification dans SQLite. Avant toute modification d’une ligne, BeatNeat vérifie que chaque
proposition sélectionnée appartient au traitement en cours et permet encore une action. Si la
sélection n’est plus à jour, le lot entier est refusé. La même transaction enregistre un
instantané immuable de chaque décision et des indices présentés avec la proposition.

**Une décision par approbation.** L’approbation enregistre votre choix. Avant d’écrire, la commande Appliquer associe un nouvel instantané d’exécution à la décision approuvée. Si l’approbation n’a pas encore servi et que les valeurs sont inchangées, Activité affiche une seule décision **Approuvé** après les commandes Approuver puis Appliquer. Si l’approbation a déjà servi, même lors d’une opération interrompue, ou si la décision ou les valeurs ont changé, BeatNeat enregistre d’abord une nouvelle décision.

**Approuver et appliquer maintenant… en détail.**

- La proposition sélectionnée prend le contour d’une proposition approuvée et la ligne d’état
  confirme le clic avant le début des contrôles préalables à l’enregistrement définitif.
- Si la recherche de pochettes est toujours en cours, la commande combinée enregistre la pochette
  choisie et arrête le reste de la recherche. Elle utilise cette pochette pour le fichier approuvé
  même si vous passez à une autre ligne.
- Pour réutiliser une pochette du même album, BeatNeat effectue une recherche limitée dans la
  base de données sans parcourir toute la bibliothèque.
- Une action en file d’attente vérifie la proposition approuvée et le fichier au démarrage. Si
  l’un ou l’autre a changé, la ligne explique pourquoi Appliquer s’est arrêté.
- Les nouvelles sauvegardes créées par Appliquer conservent le lecteur ou le chemin réseau saisi
  dans Paramètres. La récupération et l’annulation des modifications utilisent toujours le chemin
  de sauvegarde enregistré par les versions précédentes. Le contrôle de l’espace reconnaît les
  deux formes du chemin d’un dossier de récupération associé à un lecteur réseau.
- Pour vérifier l’espace dans le dossier de récupération, BeatNeat réutilise les chiffres d’un
  parcours récent du dossier (`recovery_usage_check`, comme pour les écritures du service
  d’automatisation). Un parcours en arrière-plan les actualise. Cela évite de reparcourir le
  dossier entier avant chaque application des modifications, ce qui prend plusieurs minutes sur
  un grand dossier réseau.
- Pendant l’application, la progression actualise la ligne d’état et Activité sans retrier la
  liste. Après l’écriture, Vérification prépare en arrière-plan les mises à jour importantes de
  la liste. Les décisions attendent que les lignes actualisées apparaissent. La liste triée par
  « État » et le morceau suivant repéré à l’avance s’affichent en même temps. Si vous sélectionnez
  une autre proposition pendant l’actualisation, Vérification conserve cette sélection si elle
  figure encore dans la liste actualisée.
