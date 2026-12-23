**Renommage limité à la casse.** Si le nom normalisé ne diffère du nom actuel que par les
majuscules et minuscules (par exemple `artist - title.mp3` devient `Artist - Title.mp3`), le
renommage passe par un nom temporaire après l’écriture des tags. La nouvelle graphie apparaît
ainsi sous Windows et sur les volumes SMB.

**Morceaux avec fichiers associés.** Avant de déplacer les paroles et images associées,
« Appliquer » et « Application par lot » affichent les changements de chemin exacts. Les images
du dossier peuvent suivre le seul morceau d’un dossier d’album reconnu ou un album entier qui
rejoint un même dossier dans un seul aperçu d’application par lot. Si certains morceaux restent,
le réglage **Paramètres > Tags et noms > File and folder names (Noms de fichiers et de dossiers) > Copy shared album images (Copier les images communes de l’album)**
(activé par défaut) copie les images reconnues du recto, du verso et du disque à côté des morceaux
déplacés s’ils vont dans le même dossier pour le même album. Un identifiant de parution identique
ou la concordance de l’album et de l’artiste de l’album établit qu’il s’agit du même album.
Les images d’origine restent avec les autres morceaux. L’aperçu explique les conflits entre
images. L’annulation rétablit les fichiers déplacés à partir
des sauvegardes vérifiées et place les copies vérifiées en récupération. Le Mode automatique
utilise son propre aperçu confirmé des chemins.

Quand les derniers morceaux rejoignent une copie de leur pochette, « Renommer »,
« Appliquer », « Application par lot » et le Mode automatique vérifient à nouveau les deux
images. Si chaque dossier contient une seule image pour ce rôle et que les fichiers sont
identiques octet par octet, les morceaux peuvent être déplacés. Les deux images restent
en place et l’ancien dossier est conservé. Une image différente bloque toujours le déplacement.

Si vous annulez une opération « Renommer » qui a copié une pochette, BeatNeat place
la copie en récupération. L’aperçu indique jusqu’à trois morceaux de l’album qui
resteraient dans le dossier sans pochette. Il précise où se trouve l’original si les
deux images sont toujours identiques. Si vous avez ensuite utilisé « Renommer » pour
déplacer les derniers morceaux dans ce dossier, annulez d’abord ce déplacement pour
qu’ils gardent leur pochette. Le Mode automatique peut aussi vous demander de le faire
avant d’annuler « Appliquer ».

Si « Renommer » a déplacé la pochette avec les derniers morceaux de l’album,
l’annulation remet la pochette à sa place. L’aperçu indique jusqu’à trois morceaux
de l’album arrivés plus tard qui resteraient sans pochette. Il précise aussi où
l’image retourne.

**Quand deux albums ont besoin du même dossier.** Supposons que les morceaux de
*Coastlines* se trouvent dans le dossier *Piers*. « Renommer » et « Application par lot »
peuvent les déplacer avec leur pochette et mettre les morceaux de *Piers* à leur place.
Si une autre pochette dans le dossier de destination empêche le départ de *Coastlines*,
*Piers* attend aussi. L’aperçu explique ce qui retient *Coastlines* et pourquoi *Piers*
attend. « Application par lot » peut tout de même écrire les tags approuvés aux
emplacements actuels. Si deux albums doivent échanger leurs dossiers et qu’au moins
l’un d’eux emporte une image, « Application par lot » laisse les deux albums en place.
Utilisez « Renommer » pour les échanger.

Si votre modèle de nommage place plusieurs albums dans le même dossier, ils peuvent
le partager. Un seul morceau mal rangé ne bloque pas l’arrivée d’un autre album.
« Renommer » et « Appliquer » vous préviennent si une pochette risque d’appartenir à un
autre album, y compris dans le dossier qui contient `CD1` et `CD2`. « Renommer » peut
aussi signaler que des morceaux d’un autre album s’y trouvaient auparavant. Vérifiez la
pochette avant de confirmer. Ces avertissements permettent de poursuivre le déplacement.

« Annuler » remet la pochette à sa place même si d’autres morceaux sont arrivés dans le
dossier d’origine. BeatNeat vous indique quand vérifier la pochette. Si `cover.png`
est arrivé entre-temps, « Annuler » remet `cover.jpg` à côté et affiche le nom des
deux fichiers. Déplacez l’une des pochettes dans un autre dossier avant de
renommer l’album. Si les deux sont toujours là, l’aperçu de « Renommer » indique
le nom des deux fichiers et laisse l’album à sa place. L’annulation reste bloquée
si le nom d’origine est pris.

**Fichiers de listes de lecture locaux.** « Appliquer » dans Vérification, « Application par lot »
et « Renommer » mettent à jour les chemins correspondants dans les fichiers M3U et M3U8 des
dossiers de bibliothèque enregistrés. Le même aperçu montre chaque ligne concernée avant la
confirmation. La commande Appliquer conserve les chemins relatifs et absolus sous leur forme
respective, ainsi que l’encodage, l’indicateur d’ordre des octets (BOM) et les fins de ligne.
Sous Windows, si un fichier M3U ne contient que des caractères ASCII et que le nouveau nom
nécessite des accents ou d’autres caractères hors ASCII, BeatNeat utilise la page de codes ANSI
du système. Dans Activité, « Annuler la modification… » restaure les fichiers audio et les listes
de lecture d’origine à partir des sauvegardes vérifiées. Si plusieurs morceaux ont changé dans
une même liste de lecture, annulez toute l’application par lot. Si une liste mentionnée change
après l’aperçu ou l’application, vérifiez le fichier modifié ou actualisez l’aperçu avant de
réessayer.

Si « Appliquer » dans Vérification, « Application par lot » ou « Renommer » ne peut pas mettre
à jour une liste de lecture, ouvrez **Compléments** dans le même aperçu pour voir le chemin et
la raison. Pour appliquer les modifications audio et les autres changements de listes de lecture
déjà vérifiés, sélectionnez **Leave these playlists unchanged (Laisser ces listes de lecture inchangées)**.
Ce choix vaut pour cet aperçu.

Un dossier de bibliothèque que la recherche n’a pas pu parcourir ne bloque jamais l’application.

- L’aperçu indique le nombre de dossiers concernés (« La recherche de listes de lecture n’a pas
  pu parcourir 1 dossier de la bibliothèque. Les éventuelles listes de ce dossier n’ont donc pas
  été vérifiées »). **Afficher la liste** indique chaque dossier et la raison.
- La commande Appliquer reste disponible et met à jour toutes les listes de lecture trouvées.
- Un dossier de bibliothèque enregistré dans un autre dossier enregistré qui inclut ses
  sous-dossiers ne figure pas dans la liste. La recherche dans le dossier parent le parcourt déjà.
- Si un dossier de bibliothèque enregistré n’existe plus, la liste indique l’étape à suivre.
  Retirez-le de **Dossiers** dans Bibliothèque. Ce retrait ne touche à aucun fichier.
- Pour un dossier déplacé ou supprimé, le message indique que le dossier n’existe plus.
  Si le lecteur ou le partage réseau ne répond pas, le message le précise. Réessayez dès
  qu’il est de nouveau accessible.
- Quand la recherche dans tous les dossiers (sans index des listes de lecture) atteint la
  limite d’entrées de répertoire, la ligne indique que la recherche s’est arrêtée prématurément
  et que les listes des dossiers non parcourus n’ont pas été vérifiées.
- Si **Apply approved changes immediately (no confirmation window) (Appliquer immédiatement les modifications approuvées sans fenêtre de confirmation)**
  est activé, la présence d’un tel dossier ne suffit pas à ouvrir la fenêtre de confirmation.
  La ligne de progression de Vérification et celle de l’application dans Activité le signalent.
- Si un tel dossier apparaît ou disparaît entre la confirmation et l’écriture, par exemple
  après une réparation, l’écriture se poursuit et la ligne correspondante dans Activité le précise.
- Si une liste de lecture affichée dans la confirmation se trouve dans un dossier que la recherche
  ne peut plus parcourir au moment de l’écriture, elle reste inchangée. BeatNeat écrit le reste
  et indique le nom de la liste dans Activité.

Sans index des listes de lecture, la vérification parcourt tous les dossiers et s’arrête après
2 millions d’entrées de répertoire. La recherche avec index n’a pas cette limite globale.
Dans les deux cas, BeatNeat lit au maximum 8 Mio par liste de lecture et 128 Mio en tout.
Un aperçu permet de mettre à jour jusqu’à 64 listes de lecture et 4 096 entrées dans une même
liste. **Compléments** énumère les listes de lecture ou les dossiers que BeatNeat n’a pas pu
vérifier ou mettre à jour et signale quand cette énumération atteint sa propre limite.
Les fichiers M3U8 nécessitent un encodage UTF-8 valide et les fichiers M3U en UTF-16 un
indicateur d’ordre des octets. L’aperçu signale les entrées HLS et les URI de fichiers
correspondants à vérifier manuellement. Il indique aussi les entrées UNC qui pourraient
désigner un morceau sélectionné sur un lecteur doté d’une lettre.

Le Mode automatique indique les morceaux dont le chemin pourrait changer si une liste de lecture
locale les désigne ou ne peut pas être vérifiée. Appliquez les modifications pour ces morceaux
dans Vérification pour voir les changements exacts dans les listes de lecture. Le Mode automatique
peut toujours appliquer les tags si le chemin confirmé ne change pas.

**Trouver rapidement les listes de lecture.** BeatNeat conserve un index des listes de lecture
dans un fichier à côté de la base de données. Il contient les sous-dossiers et les listes de
lecture de chaque dossier de la bibliothèque, sa dernière date de modification et les morceaux
désignés par chaque liste. À chaque recherche, BeatNeat procède ainsi.

- Il interroge tous les dossiers de bibliothèque enregistrés, plusieurs à la fois, pour savoir
  s’ils ont changé depuis la dernière recherche.
- Il énumère le contenu des seuls dossiers modifiés et lit uniquement les listes de lecture
  nouvelles ou modifiées.
- Il ne lit que les listes susceptibles de désigner le fichier à déplacer.

Les lignes de l’aperçu proviennent toujours du contenu actuel de chaque liste de lecture.
Une liste ajoutée depuis la dernière recherche est détectée, car l’ajout d’un fichier modifie
l’horodatage du dossier. Tout dossier modifié au cours des cinq dernières minutes fait de
nouveau l’objet d’une vérification complète.

La première recherche et une recherche par semaine énumèrent tous les dossiers et lisent chaque
liste de lecture. Comptez environ une minute pour une bibliothèque réseau de 25 000 dossiers.
Les autres recherches prennent quelques secondes. Une analyse terminée effectue elle-même ce
recensement hebdomadaire. La prochaine commande Appliquer n’a donc pas à le refaire.
