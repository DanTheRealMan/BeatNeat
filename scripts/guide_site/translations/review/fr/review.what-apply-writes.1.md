## Ce que la commande Appliquer écrit

Si la taille, la date ou l’heure de modification d’un fichier change après l’approbation, la commande
**Appliquer** vérifie qu’il s’agit toujours de l’enregistrement que vous avez approuvé.
Un changement de pochette, un renommage ou une réparation dans BeatNeat met à jour la fiche
du morceau dans Bibliothèque, même si vous avez modifié le fichier dans un autre programme.
Si l’approbation reste valable, BeatNeat vérifie l’enregistrement avant de l’utiliser. Le Mode
automatique effectue aussi cette vérification avant d’écrire une pochette avec les tags.
L’aperçu laisse le fichier intact. Vous pouvez le consulter même si un autre programme détient
l’accès en écriture. Si BeatNeat ne peut pas enregistrer le résultat dans Bibliothèque, la
commande Appliquer refait la vérification avant d’écrire.

Si un morceau change après l’aperçu, demandez un nouvel aperçu, même si le son correspond
toujours. Le message de refus indique le fichier concerné. Si plusieurs morceaux ont changé,
le résumé indique le premier et le nombre d’autres morceaux concernés. Si un morceau manque
ou contient un autre enregistrement, l’explication précise aussi de quel morceau il s’agit.
Lorsque le Mode automatique ne peut pas déterminer quel morceau a changé, il affiche la
sélection en cours. L’aperçu énumère tous les morceaux écartés.
Si ce contrôle empêche le démarrage de l’application par lot, aucun fichier n’a été écrit
et il n’y a rien à récupérer. Si une modification interrompt un lot en cours, ouvrez
**Activité** pour voir où il s’est arrêté.

Dans **Paramètres > Sauvegarde et récupération > Écritures**, cherchez **Quand un autre
programme modifie un fichier**. **Ignorer le fichier** conserve le comportement habituel.
**Relire et afficher les différences** compare le fichier à l’aperçu et indique les
changements de titre, d’artiste, d’album et de genre si ces tags sont disponibles dans la
bibliothèque. **Demander avant de relire** propose cette comparaison une seule fois pour les
fichiers écartés. Fermez la fenêtre pour les ignorer.

Par exemple, ouvrez l’aperçu des nouveaux tags de deux morceaux et enregistrez l’un des
morceaux dans un autre programme. Quand vous confirmez, BeatNeat peut modifier l’autre morceau
et vous indique lequel a été écarté. L’annulation rétablit uniquement le morceau modifié par
BeatNeat. Si vous l’avez retouché depuis, votre modification reste en place. Vérifiez les
différences, analysez le morceau et ouvrez un nouvel aperçu avant de confirmer un autre
changement. La relecture ne valide pas la modification.

Lors d’une application par lot, cela fonctionne pour 256 morceaux au maximum si vous modifiez
uniquement les tags. Le mode automatique, le renommage, l’écriture des pochettes, la
conversion, le traitement du son et le retrait de la bibliothèque peuvent aussi écarter un
morceau modifié si les autres correspondent toujours à l’aperçu. Gardez l’aperçu ouvert dans la
même session. Une playlist commune, le déplacement d’un dossier, un réglage d’album ou le choix
d’une pochette peuvent imposer un nouvel aperçu du groupe. Si BeatNeat ne peut pas vérifier un
fichier, lisez la raison avant de réessayer.

Si vous interrompez l’écriture dans l’atelier audio, BeatNeat vérifie à nouveau les morceaux
restants à la reprise. Les morceaux déjà traités restent indiqués comme terminés. Toute
modification faite pendant la pause est conservée.

En mode album, si vous avez enregistré des tags ailleurs avant de demander l’aperçu, celui-ci
affiche les tags actuels. Lorsque vous confirmez, la commande Appliquer vérifie à nouveau
l’enregistrement et consigne la correspondance éventuelle. Vous pouvez utiliser le premier
aperçu tant que les fichiers et les propositions de l’album restent inchangés.

BeatNeat analyse le son localement avec **fpcalc**. Un morceau court peut correspondre exactement
même si un tag ou une image a modifié l’estimation de sa durée. Si le morceau contient au moins
deux minutes de son, BeatNeat vérifie aussi que sa durée de lecture ne s’écarte pas de plus de
deux secondes d’une durée enregistrée. Deux versions de même durée commençant de la même façon
peuvent différer par la suite. Le remplacement d’un fichier par un autre de même taille et de
même date et heure de modification peut passer inaperçu.

Si un autre programme écrit dans le fichier, fermez-le et demandez un nouvel aperçu. Si
**fpcalc** manque, configurez-le dans **Paramètres > Identification et recherche > Fingerprints (Empreintes)**
puis demandez un nouvel aperçu. Vous pouvez conserver votre approbation pendant ce temps.

Si vous avez modifié le fichier ailleurs puis ajouté une pochette ou renommé le morceau dans
BeatNeat, Bibliothèque affiche déjà les nouvelles informations. La proposition nécessite
toujours une vérification de l’enregistrement, même avant sa première approbation. Ce contrôle
reste nécessaire si vous retirez une approbation, analysez de nouveau le même fichier ou
choisissez **Tout approuver**.

Si le son diffère ou si BeatNeat ne peut pas le comparer, **écoutez le morceau**. Vérifiez
les tags proposés. S’ils conviennent, choisissez **Approuver** pour ce morceau uniquement.
Vous acceptez ainsi le fichier en l’état. Si vous retirez ensuite votre approbation, cette
vérification de l’enregistrement reste acquise.

Le Mode automatique indique le nombre d’enregistrements vérifiés. Vous pouvez suspendre ou
arrêter le traitement entre deux morceaux. Si **fpcalc** manque, vous recevez un seul avis
de configuration pour l’ensemble des morceaux concernés, jusqu’à ce que BeatNeat trouve le
programme ou que la liste de ces morceaux change.

Le Mode automatique signale le morceau une seule fois dans Vérification. Si le contrôle a
dépassé le temps imparti, le Mode automatique réessaie au prochain passage et continue si
l’enregistrement correspond. S’il a détecté un enregistrement différent, il attend que vous
vérifiiez le morceau. Une réparation ou un raccourcissement après la modification externe
nécessite également une nouvelle approbation. Écoutez le résultat avant de l’approuver.

Tout changement après confirmation nécessite un nouvel aperçu, même si seuls les tags ont changé.

La commande **Appliquer** écrit uniquement les valeurs affichées des tags gérés, y compris
la date vérifiée de l’album d’origine.

- Si des champs manquent dans la proposition, l’album, la date, le genre et les crédits actuels
  sont conservés. L’absence d’un champ ne demande jamais sa suppression.
- Les anciens tags utilisent parfois le numéro de piste ou de disque `0` pour « inconnu ».
  Zéro, les numéros hors limites et les totaux impossibles sont traités comme des informations
  manquantes. Ils n’interrompent pas l’application des modifications approuvées. BeatNeat
  n’invente aucun numéro de remplacement.
- Chaque fois que vous appliquez des modifications sur ordinateur, BeatNeat associe un nouvel instantané
  d’exécution à une décision approuvée. Si une exécution antérieure a déjà utilisé cette
  décision ou si les valeurs ont changé, BeatNeat enregistre d’abord une nouvelle décision.
  Les anciens enregistrements de récupération restent visibles. Si l’approbation est inutilisée
  et inchangée, Activité affiche une seule décision avec l’état **Approuvé** pour les commandes
  Approuver puis Appliquer.
- La mention **Retiré** du côté de la proposition signifie que la commande Appliquer supprimera
  la date, le genre, le numéro de piste et le total des pistes, ou le numéro de disque et le
  total des disques. La suppression reste prévue si vous approuvez un autre champ. Pour garder
  une valeur, cochez **Conserver** pour ce champ et approuvez à nouveau la proposition. Si vous
  annulez l’application des modifications, l’approbation est conservée et le fichier reste intact.
- Lors de l’application de modifications ou de l’intégration d’une pochette, BeatNeat vérifie
  avant et après la préparation du fichier temporaire que l’audio est bien au format MPEG Layer III.
  Un flux AAC/ADTS ou tout autre flux dont le nom de fichier se termine simplement par `.mp3`
  est refusé même s’il est lisible. Le fichier préparé n’est pas mis en place. Le renommage seul
  reste possible car il ne modifie pas les données multimédias. Avant de modifier les tags,
  utilisez le contrôle d’intégrité et un convertisseur fiable pour créer un fichier portant
  le bon nom et utilisant le bon format de conteneur.
