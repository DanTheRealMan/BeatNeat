## La liste de vérification

L’espace Vérification présente, de gauche à droite, les filtres, la liste des propositions et
la proposition sélectionnée avec les décisions à prendre. Une barre ambrée en bas de la fenêtre
regroupe les modifications approuvées en attente.

**La barre de titre.**

- Le **sélecteur d’état** indique le nombre de propositions dans chaque état. Vous y trouverez
  **À décider**, **Approuvées** (approuvées mais pas encore écrites), **Appliquées**,
  **Conservées** (morceaux que vous avez conservés tels quels) et **Passées** (propositions
  que vous avez passées pendant cette session). Sélectionnez un état pour afficher uniquement
  les propositions correspondantes. Sélectionnez-le à nouveau pour afficher tous les états.
  Vérification s’ouvre sur **À décider**. Pour afficher tous les états dès l’ouverture, utilisez
  **Paramètres > Identification et recherche > Vérification >
  Vue initiale de Vérification**. Une fois votre décision prise, la proposition
  reste à sa place, par exemple à l’état Approuvées, jusqu’à ce que vous changiez d’état, de filtre
  ou de recherche. Les compteurs se mettent aussitôt à jour. **Conservées** remplace la liste par
  celle des morceaux conservés, les plus récents en premier, avec le bouton **Voir dans Bibliothèque**. Ces morceaux figurent à part car leurs propositions ont quitté
  Vérification.
- La ligne de progression indique où vous en êtes, par exemple « Décisions prises · 37 sur 214 ·
  environ 20 min · 5 min par lots ». Une décision correspond à
  une proposition approuvée ou appliquée. Le calcul du temps restant repose sur vos deux rythmes
  d’approbation affichés dans Accueil.
  - Pour les décisions individuelles, BeatNeat multiplie le nombre de propositions restantes
    par le temps que vous prenez d’ordinaire pour une décision.
  - Dès qu’il reste au moins deux propositions, BeatNeat calcule le nombre de lots de votre
    taille habituelle qu’il faudrait traiter et le multiplie par le temps que vous prenez
    d’ordinaire par lot.

  Chaque estimation apparaît dès qu’Accueil dispose du chiffre correspondant. Pour masquer les
  deux, utilisez **Paramètres > Apparence > Accueil > Rythme d’approbation**.
- **Identifier d’autres titres…** ouvre Bibliothèque sur les morceaux prêts pour une recherche
  auprès des fournisseurs. La commande Identifier y crée des propositions sans écrire dans
  les fichiers.

Si votre bibliothèque est volumineuse, Vérification peut afficher un aperçu pendant le chargement
du reste de la liste. Vous pouvez examiner les propositions visibles. Les compteurs et les
commandes de décision sont disponibles une fois la liste entièrement chargée.

**Le volet des filtres** se trouve à gauche. Chaque entrée indique combien de propositions elle
afficherait avec les autres filtres en place. Chaque compteur tient compte de l’état, de la
recherche et des autres filtres.

- La rubrique **FILES ENREGISTRÉES** regroupe **Fiables et prêtes**
  (propositions fiables, sans problème et avec des modifications à écrire, pour une approbation
  rapide), **À examiner** (propositions sous votre seuil de fiabilité, sources
  endommagées, vérifications à refaire et titres également proposés pour un autre fichier) et
  **Albums en désaccord** (les propositions des morceaux d’un même dossier
  d’album indiquent des albums différents, et le mode album permet de décider pour l’ensemble).
  **+ Enregistrer ces filtres…** permet de donner un nom à l’ensemble formé
  par l’état, la recherche et les filtres du volet. Sélectionnez un préréglage enregistré puis
  **Appliquer les filtres** pour appliquer les mêmes critères à la liste actuelle.
- La rubrique **PROBLÈMES** regroupe **Source endommagée**, **Vérifié par une ancienne version** (une ancienne version du contrôle d’intégrité a
  vérifié le fichier, ce qui est comptabilisé séparément des dommages et n’apparaît que si une
  proposition est concernée), **Autre copie existante** (Vérification
  propose le même titre du même album pour un autre fichier), **Confiance faible**
  (sous le seuil indiqué dans Pourquoi cette proposition ?) et **En attente à votre demande** (une décision que vous avez enregistrée maintient le morceau en attente).
- **CE QUI CHANGE** propose **Album**, **Titre**, **Artiste**,
  **Nom de fichier ou dossier**, **Pochette** (le fichier n’a pas
  encore de pochette), **Genre**, **Date**, **Compositeur**, **Production**,
  **Éditeur**, **Artiste de l’album**, **Piste** et
  **Disque**. Sur ordinateur comme dans le navigateur, Vérification propose les mêmes
  choix lorsqu’une proposition modifie ces champs.
- La rubrique **INDICES** regroupe **Empreinte**, **MusicBrainz**, **Discogs**
  et les autres types d’indices à l’appui des propositions (une boutique, Wikidata, la durée
  du fichier, ses tags et son nom, les paroles, Live Music Archive, une copie de sauvegarde,
  la durée des pistes du dossier et vos décisions antérieures).
- Les filtres se combinent. Dans chaque groupe utilisé, une proposition doit correspondre à au
  moins une des entrées sélectionnées. Elle doit remplir cette condition dans tous ces groupes.
  Une pastille au-dessus de la liste représente chaque filtre sélectionné. Cliquez sur sa
  **✕** pour le retirer. **Effacer les filtres** efface la recherche, l’état
  et tous les filtres.
- La rubrique **AUTRES LISTES** permet d’afficher à la place de la liste **Fichiers endommagés** (toutes les sources endommagées conservées pour vérification manuelle,
  avec ou sans proposition, voir [Sources endommagées](#damaged-sources-manual-review)),
  **Vos décisions** (voir [Décisions de vérification](#reviewer-decisions-0771))
  et **Musique à importer**. **← Propositions** ramène
  aux propositions.

**La liste.**

- Cliquez sur un en-tête pour trier la colonne correspondante. Les colonnes sont **Titre**,
  **Artiste**, **Album**, **Modifications** (ce que modifie la proposition,
  par exemple « Titre · Album · Dossier · Pochette »), **Fiabilité** (le chiffre, la
  jauge de correspondance du morceau et sa mention **Fiable** ou **À vérifier**, comme dans
  Pourquoi cette proposition ?) et **Intégrité** (un badge **OK**, **Endommagé** ou une anomalie de durée, dont vous pouvez lire le texte complet au survol).
  Le bouton **Colonnes**, ou un clic droit sur l’en-tête, permet d’afficher **Indices**
  (les types d’indices à l’appui de la proposition), **État**, **Fichier** et
  **Fournisseur** et donne accès à **Ajuster les colonnes à la fenêtre**. Vérification
  mémorise les colonnes affichées ou masquées, leur largeur et le tri.
- Pour redimensionner une colonne, faites glisser le bord de son en-tête. La largeur des colonnes
  et le sens du tri sont conservés. Le tri en cours se réapplique aussitôt après chaque mise à
  jour liée aux propositions, aux approbations, à l’application de modifications, aux pochettes,
  aux recherches ou aux filtres.
- Si la fenêtre fait 1 366 pixels de large ou si vous réduisez la largeur de la liste,
  **Titre** et **Fiabilité** restent lisibles. **Intégrité**,
  puis **Fournisseur**, **Modifications**, **Album** et **Artiste**
  disparaissent tour à tour et réapparaissent dès que l’espace le permet. La proposition et la
  fiche de survol affichent toutes les valeurs. Une colonne que vous avez redimensionnée reste
  toujours visible.
- La liste, la proposition sélectionnée et le volet des indices partagent un même séparateur.
  Dans une fenêtre large, la proposition occupe au départ un tiers de la largeur qu’elle partage
  avec la liste. Si vous déplacez le séparateur, BeatNeat mémorise votre répartition. Dans une
  fenêtre plus étroite, la proposition dispose par défaut d’au moins 420 pixels si la place
  disponible pour la liste le permet. **Masquer la liste** masque les filtres et la liste, et
  le même bouton les réaffiche. À l’ouverture, le volet des indices dispose de sa propre largeur
  (voir [Décider et appliquer](#deciding-and-applying)).
