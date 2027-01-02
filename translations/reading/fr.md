# BeatNeat en français

BeatNeat vous aide à organiser votre bibliothèque musicale. Comparez la traduction proposée avec le texte anglais. Comprenez-vous ce qui va changer, ce qui sera conservé et dans quels cas vous pourrez annuler l’opération ? Dans votre réponse, indiquez le numéro de la phrase et suggérez un autre texte.

BeatNeat remplace les champs comme `{count}` par des valeurs. Les nombres devant les variantes indiquent quand chaque forme apparaît.

Cette liste compte 2 parties. Pour retrouver le numéro d’une phrase :

| Partie | Pages | Numéros |
| ---: | --- | --- |
| [Partie 1](fr.md) | Accueil, Vérification, Bibliothèque, Doublons, Activité | 1–186, 400–944, 1567–1575, 1579–1600, 1623–1626, 1682–1689, 1704, 1800–1813, 1853–2040, 2110–2118, 2122–2139, 2143–2233, 2239–2248, 3120, 3212–3213, 3264–3265, 3286, 3289–3292, 3385–3515, 3519–3528, 3532–3536, 3633–3718, 3819–3836, 3933–3949, 4140–4166, 4250–4274 |
| [Partie 2](fr-2.md) | Outils, Statistiques, Paramètres, Installation, Menus, fenêtres et aide | 190–397, 948–1566, 1576–1578, 1601–1622, 1627–1681, 1690–1702, 1705–1708, 1850–1852, 2100–2102, 2120–2121, 2140–2141, 2234–2238, 2249–3118, 3123–3210, 3240–3263, 3280–3285, 3287–3288, 3293–3384, 3516–3517, 3529–3531, 3537–3632, 3719–3818, 3837–3932, 3950–4105, 4167–4242 |

## 1. Avertissements et confirmations (1194)

### À lire en premier · risque de perte de données (348)

#### Accueil

| Nº | Anglais | Traduction proposée |
| ---: | --- | --- |
| 1 | Review normally asks first. With “Apply approved changes immediately (no confirmation window)” on, routine changes can be written without asking again. Activity offers one Undo for the batch while its backups are kept. | Vérification demande normalement confirmation. Si « Appliquer immédiatement les modifications approuvées (sans fenêtre de confirmation) » est activé, les modifications courantes peuvent être écrites sans autre question. Dans Activité, vous pouvez annuler le lot tant que ses sauvegardes sont conservées. |
| 2 | Home has no record of a verified backup of the library database. A backup puts the database back as it was if the file is ever damaged or lost. | Aucune sauvegarde vérifiée de la base de la bibliothèque n’est répertoriée ici. Une sauvegarde permet de restaurer la base si le fichier est endommagé ou perdu. |
| 3 | Ratings and plays not carried for {detail} | Notes et écoutes non reprises pour {detail} |
| 4 | Lidarr can retag shared files | Lidarr peut modifier les tags des fichiers partagés |
| 5 | Check {label}'s settings: Lidarr can retag shared files | Vérifiez les paramètres de {label}. Lidarr peut modifier les tags des fichiers partagés |
| 6 | {label} saves managed fields in file tags | {label} enregistre les champs gérés dans les tags des fichiers |
| 7 | No verified backup has been recorded here | Aucune sauvegarde vérifiée n’est enregistrée ici |
| 8 | Open the list of files whose audio can't be read, each with why and its readable copy; remove the ones you have another copy of (recoverable), or replace their audio from a backup. | Afficher les fichiers audio illisibles avec la raison et la copie lisible. Retirez les fichiers dont vous avez une autre copie (récupération possible) ou remplacez leur audio depuis une sauvegarde. |
| 9 | {label}: ratings and plays of removed copies not carried ({detail}) | {label} : notes et écoutes des copies retirées non reprises ({detail}) |
| 10 | Restore the exact files and paths from their verified backups. A confirmation follows. | Restaurer les fichiers et chemins exacts depuis leurs sauvegardes vérifiées. Une confirmation suivra. |
| 11 | Restore the folder as it was before this choice. A confirmation follows. | Restaurer le dossier dans son état avant ce choix. Une confirmation suivra. |
| 12 | {drives} free. Home asks below {warning}% (Cache volume: warn below); writes need room for their backups. | {drives}. La page d’accueil signale tout espace libre inférieur au seuil de {warning} % défini pour le volume du cache. Les écritures nécessitent de la place pour les sauvegardes. |
| 13 | This build cannot leave files untouched | Cette version ne peut pas laisser les fichiers intacts |
| 14 | Files already written stay written. Check Activity for available Undo actions. | Les modifications déjà enregistrées sont conservées. Consultez Activité pour voir les modifications que vous pouvez annuler. |

#### Vérification

| Nº | Anglais | Traduction proposée |
| ---: | --- | --- |
| 15 | Changes applied in {elapsed} s · Undo available | Modifications appliquées en {elapsed} s · Annulation possible |
| 16 | Undo keeps the old picture for {kept} of {count} cover writes. The other cover writes cannot be undone. | L’ancienne image reste disponible pour {kept} pochettes sur {count}. Les autres changements de pochette sont irréversibles. |
| 19 | Remove {fields} | Champs à retirer : {fields} |
| 20 | BeatNeat can't read its record of this Rename. So it can't undo the Rename or finish it. | BeatNeat ne peut pas lire le compte rendu de ce renommage. Il ne peut donc ni l’annuler ni le terminer. |
| 21 | opens one confirmation listing every change before anything is written. Activity offers one Undo for the batch while its backups are kept (the default). | une seule confirmation présente toutes les modifications avant l’écriture. Dans Activité, vous pouvez annuler tout le lot tant que les sauvegardes sont conservées (par défaut). |
| 22 | Only the album frames change: the original-date frames follow the album date, and the compilation flag and a Various Artists album-artist sort are cleared | Seuls les champs de l’album changent. Les champs de date d’origine reprennent la date de l’album. L’indicateur de compilation et le tri par artiste de l’album « Various Artists » sont effacés |
| 1579 | 1 · Skip the selected proposals that need a decision (S). {n} is approved: Skip leaves it in the next Apply; use Undo the decision (U) to take it out.<br>2 · Skip the selected proposals that need a decision (S). {n} are approved: Skip leaves them in the next Apply; use Undo the decision (U) to take them out.<br>1 000 000 · Skip the selected proposals that need a decision (S). {n} are approved: Skip leaves them in the next Apply; use Undo the decision (U) to take them out. | 1 · Passer les propositions sélectionnées qui attendent une décision (S). {n} est approuvée. « Passer » la garde pour la prochaine application. Utilisez « Annuler la décision » (U) pour la retirer.<br>2 · Passer les propositions sélectionnées qui attendent une décision (S). {n} sont approuvées. « Passer » les garde pour la prochaine application. Utilisez « Annuler la décision » (U) pour les retirer.<br>1 000 000 · Passer les propositions sélectionnées qui attendent une décision (S). {n} sont approuvées. « Passer » les garde pour la prochaine application. Utilisez « Annuler la décision » (U) pour les retirer. |
| 1801 | With your backup setting, these changes cannot be undone. Change it in Settings &gt; Backups and recovery. | Votre réglage de sauvegarde ne permet pas d’annuler ces modifications. Modifiez-le dans Paramètres &gt; Sauvegarde et récupération. |
| 1813 | The previous disc title is cleared. No new title is confirmed. | L’ancien titre du disque est retiré. Aucun nouveau titre n’est confirmé. |
| 1955 | Undo is possible. The original is kept (about {size} on {drive}). | Vous pouvez annuler cette modification. L’original est conservé (environ {size} sur {drive}). |
| 1957 | Saving originals and writing the letters… | Sauvegarde des originaux et écriture des caractères… |
| 1958 | Only the checked fields will change. | Seuls les champs cochés changeront. |
| 1963 | Needs the repaired album title. | Nécessite le titre corrigé de l’album. |
| 1965 | One Undo restores all originals (about {size} on {drive}). | Une seule annulation restaure tous les originaux (environ {size} sur {drive}). |
| 1967 | {song} changed. Check the refreshed list and confirm again. | {song} a changé. Vérifiez la liste actualisée et confirmez de nouveau. |
| 1977 | Older ID3v1 tags stay as they are. Some players may still show the garbled name. | Les anciens tags ID3v1 restent inchangés. Certains lecteurs peuvent encore afficher le nom avec des caractères illisibles. |
| 3501 | 1 · Puts {n} file back as it was before Apply, from its checked backup.<br>2 · Puts {n} files back as they were before Apply, each from its checked backup.<br>1 000 000 · Puts {n} files back as they were before Apply, each from its checked backup. | 1 · Remet {n} fichier dans son état d’avant l’application, à partir de sa sauvegarde contrôlée.<br>2 · Remet {n} fichiers dans leur état d’avant l’application, chacun à partir de sa sauvegarde contrôlée.<br>1 000 000 · Remet {n} fichiers dans leur état d’avant l’application, chacun à partir de sa sauvegarde contrôlée. |
| 3502 | Put back each file from its checked backup, the last one first. | Restaurer chaque fichier à partir de sa sauvegarde contrôlée, en commençant par le dernier. |
| 3503 | Stop if a file changed since, or another file is in its old place. Nothing is written over. | S’arrêter si un fichier a changé depuis ou si un autre fichier occupe son ancien emplacement. Rien n’est écrasé. |
| 3519 | Undo this Review change | Annuler cette modification de Vérification |
| 3520 | goes to the recovery folder | va dans le dossier de récupération |
| 3521 | as before, unless it changed since | comme avant, sauf modification depuis |
| 3522 | Put back the covers this Apply replaced. | Rétablir les pochettes que cette application a remplacées. |
| 3523 | Other files, your settings and the earlier entries in Activity | Les autres fichiers, vos paramètres et les entrées précédentes dans Activité |
| 3524 | To write the changes again, approve and apply them again in Review. | Pour écrire à nouveau ces modifications, approuvez-les et appliquez-les de nouveau dans Vérification. |
| 3535 | Each file is backed up and verified first. BeatNeat then keeps the old tags, so Activity can undo the change. | Chaque fichier est d’abord sauvegardé et vérifié. BeatNeat conserve ensuite les anciens tags : vous pouvez annuler la modification dans Activité. |
| 3536 | Keep the old tags for Undo, record the change in Activity, then release the temporary backups. | Conserver les anciens tags pour l’annulation, noter la modification dans Activité, puis libérer les sauvegardes temporaires. |
| 4144 | This track | Ce morceau |
| 4145 | Approve or Keep as is. Neither writes the file. | Approuver ou Garder tel quel. Le fichier reste intact. |
| 4146 | Approved files: {n} ready to write | Fichiers approuvés à écrire : {n} |
| 4147 | Check title | Vérifier le titre |
| 4148 | Check song | Vérifier le morceau |
| 4149 | Check the title | Vérifiez le titre |
| 4150 | MusicBrainz changed this recording after BeatNeat matched your file. Is {title} right? | MusicBrainz a modifié cet enregistrement après la comparaison. Le titre {title} est-il correct ? |
| 4151 | Check the title before you approve. Nothing is written yet. | Vérifiez le titre avant d’approuver. Rien n’est encore écrit. |
| 4154 | kept, not {value} | conservé au lieu de {value} |
| 4160 | This song only. | Ce morceau uniquement. |
| 4161 | You keep this cover. | Vous gardez cette pochette. |
| 4162 | This cover will not be written with the tags. | Cette pochette ne sera pas écrite avec les tags. |
| 4165 | 1 · You keep {n} tag as it is.<br>2 · You keep {n} tags as they are.<br>1 000 000 · You keep {n} tags as they are. | 1 · Vous gardez {n} tag tel quel.<br>2 · Vous gardez {n} tags tels quels.<br>1 000 000 · Vous gardez {n} tags tels quels. |
| 4260 | Use for this album | Utiliser pour cet album |
| 4261 | Keep the covers as they are | Garder les pochettes actuelles |
| 4262 | You decide for the whole album | Vous décidez pour tout l’album |
| 4263 | Nothing is written yet. | Rien n’est encore écrit. |
| 4267 | Songs with a saved choice keep it. | Les choix déjà enregistrés sont conservés. |

#### Bibliothèque

| Nº | Anglais | Traduction proposée |
| ---: | --- | --- |
| 23 | Move the selected albums' files to the BeatNeat recovery folder, after one confirmation. Nothing is deleted permanently. | Après une seule confirmation, déplace les fichiers des albums sélectionnés vers le dossier de récupération de BeatNeat. Rien n’est supprimé définitivement. |
| 24 | Move the selected albums' files to the Windows Recycle Bin, or to the BeatNeat recovery folder for network files, after one confirmation. Nothing is deleted permanently. | Après une seule confirmation, déplace les fichiers des albums sélectionnés vers la corbeille Windows et les fichiers réseau vers le dossier de récupération de BeatNeat. Rien n’est supprimé définitivement. |
| 25 | Look for each selected file in the mirror folders (Settings &gt; Tags and names &gt; Genres &gt; Genre repair: mirror folders); when a copy is the same recording and decodes with fewer errors, the file gets that copy's audio and keeps its own tags and cover. Never automatic; Undo is in Activity. | Chercher chaque fichier dans les dossiers miroir (Paramètres &gt; Tags et noms &gt; Genres &gt; Réparation des genres). Utiliser l’audio de la même prise si le décodage produit moins d’erreurs. Les tags et la pochette du fichier sont conservés. Jamais automatique. Annulation dans Activité. |
| 26 | Replace this file with a good copy (from the original CD, a purchase, a download of the audio itself or a backup), then scan and check it again. BeatNeat doesn't write to a damaged file automatically: Full Auto refuses it, and Approve All and approvals of several rows skip it. | Remplacez ce fichier par une bonne copie (depuis le CD d’origine, un achat, un téléchargement de l’audio lui-même ou une sauvegarde), puis relancez l’analyse et le contrôle. BeatNeat n’écrit pas automatiquement dans un fichier endommagé : le mode automatique le refuse, et Tout approuver comme l’approbation de plusieurs lignes l’ignorent. |
| 27 | A forgotten padding block between the tags and the audio is joined to the tags (nothing re-encoded); anything else is encoded again with the same sample rate, bit depth and channels. The preview says how many samples, if any, the decoder already drops. Never automatic; Undo is in Activity. | Rattacher aux tags un bloc de remplissage oublié avant l’audio sans réencodage. Sinon, réencoder à fréquence, profondeur et canaux identiques. L’aperçu indique le nombre d’échantillons déjà omis par le décodeur. Jamais automatique. Annulation dans Activité. |
| 28 | Remove the incomplete last piece (at most 26 ms, which no player can play) of the selected MP3 files that need it. The rest of the sound and the tags stay exactly the same. You can undo it in Activity. | Retire le dernier fragment incomplet (26 ms au plus, qu’aucun lecteur ne peut lire) des MP3 sélectionnés qui en ont besoin. Le reste du son et les tags restent exactement les mêmes. Vous pouvez annuler la réparation dans Activité. |
| 1901 | Use saved research to fill empty fields. Existing values stay as they are. | Complétez les champs vides à partir des recherches enregistrées. Les valeurs existantes restent intactes. |
| 1906 | Fill empty fields | Compléter les champs vides |
| 1907 | Songs checked {checked} · To fill {changes} · Need research first {research} | Morceaux vérifiés {checked} · À compléter {changes} · Recherches nécessaires {research} |
| 1914 | Songs changed {changes} · Left out while writing {skipped} | Morceaux modifiés {changes} · Ignorés à l’écriture {skipped} |
| 1915 | The table shows the first {n} songs in the preview. | Le tableau présente les {n} premiers morceaux de l’aperçu. |
| 1916 | Check each song again and leave out any that have changed since the preview. | Vérifiez chaque morceau et ignorez ceux qui ont changé depuis l’aperçu. |
| 1978 | For each song it restores, Undo also clears any Review approvals you gave after Fill. | Pour chaque morceau restauré, l’annulation efface aussi les approbations données dans Vérification après le remplissage. |
| 2001 | Copy lyrics between a song and a file beside it | Copier les paroles entre un morceau et un fichier du même dossier |
| 2004 | Use the lyrics in the song or choose its .lrc or .txt file. Later changes stay separate. | Utilisez les paroles du morceau ou choisissez son fichier .lrc ou .txt. Les modifications ultérieures restent séparées. |
| 2020 | Fill empty lyrics tag | Remplir le champ de paroles vide |
| 2021 | Create a UTF-8 file beside this song. The song stays as it is. | Créer un fichier UTF-8 dans le même dossier. Le morceau reste intact. |
| 2022 | Copy the words from this file into the song. The lyrics file stays as it is. | Copier les paroles du fichier sélectionné dans le morceau. Le fichier de paroles reste intact. |
| 2023 | BeatNeat verifies a backup before saving. Undo restores the original song. | BeatNeat vérifie une sauvegarde avant d’enregistrer. L’annulation rétablit le morceau d’origine. |
| 2024 | BeatNeat verifies a backup before saving. Undo removes only the unchanged file it created. | BeatNeat vérifie une sauvegarde avant d’enregistrer. L’annulation ne retire que le fichier créé par BeatNeat s’il est intact. |
| 2025 | Later edits to one copy leave the other alone. | Les modifications ultérieures d’une copie laissent l’autre intacte. |
| 2029 | Remove the exported lyrics file | Retirer le fichier de paroles exporté |
| 2030 | Restore the original song | Rétablir le morceau d’origine |
| 2031 | BeatNeat checks the file and its backup first. A file that changed stays in place. | BeatNeat vérifie d’abord le fichier et sa sauvegarde. Un fichier modifié reste en place. |
| 2214 | Preview the saved pattern in every library folder. Selections and filters have no effect. | Afficher le modèle enregistré pour tous les dossiers de la bibliothèque. La sélection et les filtres sont ignorés. |
| 2215 | Also keep a copy of every song | Conserver aussi une copie de chaque morceau |
| 2216 | Undo can move an unchanged song back. Without a copy, it cannot recover a lost or damaged song. | L’annulation peut remettre un morceau intact à sa place. Sans copie, impossible de récupérer un morceau perdu ou endommagé. |
| 2217 | BeatNeat keeps verified copies for Undo. Audio and tags stay the same. | BeatNeat conserve des copies vérifiées pour l’annulation. Le son et les tags restent identiques. |
| 2220 | Rename {songs} in {albums}? | Renommer {songs} dans {albums} ? |
| 2224 | Undo this album | Annuler pour cet album |
| 2225 | Move this album back to its earlier paths. | Remettre cet album à ses emplacements précédents. |
| 2226 | This album moved without a copy. Undo requires the same unchanged files. | Cet album a été déplacé sans copie. L’annulation exige les mêmes fichiers intacts. |
| 2239 | Tags written: {tags} · Covers written: {covers} of {planned}. {reason} | Tags écrits : {tags} · Pochettes écrites : {covers} sur {planned}. {reason} |
| 2240 | Pick the song whose album details are right. The ticked fields go to the other selected songs. A field that is empty on that song is skipped, never cleared. | Choisissez le morceau dont les détails de l’album sont justes. Les champs cochés vont aux autres morceaux sélectionnés. Un champ vide sur ce morceau est ignoré, jamais effacé. |
| 3504 | 1 · {n} file ({size}) moves out of its folder and leaves the Library. The list below shows where it goes.<br>2 · {n} files ({size}) move out of their folders and leave the Library. The list below shows where they go.<br>1 000 000 · {n} files ({size}) move out of their folders and leave the Library. The list below shows where they go. | 1 · {n} fichier ({size}) quitte son dossier et la bibliothèque. La liste ci-dessous indique où il va.<br>2 · {n} fichiers ({size}) quittent leurs dossiers et la bibliothèque. La liste ci-dessous indique où ils vont.<br>1 000 000 · {n} fichiers ({size}) quittent leurs dossiers et la bibliothèque. La liste ci-dessous indique où ils vont. |
| 3505 | 1 · Remove {n} file<br>2 · Remove {n} files<br>1 000 000 · Remove {n} files | 1 · Retirer {n} fichier<br>2 · Retirer {n} fichiers<br>1 000 000 · Retirer {n} fichiers |
| 3506 | Undo in Activity brings the files back from the recovery folder. | L’annulation dans Activité ramène les fichiers depuis le dossier de récupération. |
| 3507 | Files in the Windows Recycle Bin can only be restored there. Undo does not bring them back. | Les fichiers placés dans la Corbeille de Windows ne peuvent être restaurés que là. L’annulation dans BeatNeat ne les ramène pas. |
| 3508 | Delete could not start. No file was moved. | La suppression n’a pas pu démarrer. Aucun fichier n’a été déplacé. |
| 3509 | Delete was cancelled. The files stay where they are. | Suppression annulée. Les fichiers restent à leur place. |
| 3510 | Delete was cancelled · {moved} moved · {left} not moved | Suppression annulée · Déplacés : {moved} · Non déplacés : {left} |
| 3511 | Delete paused · {moved} moved · {left} left · Continue moves them | Suppression en pause · Déplacés : {moved} · Restants : {left} · « Reprendre » les déplace |
| 3512 | Delete is still paused. No more files were moved. | La suppression est toujours en pause. Aucun autre fichier n’a été déplacé. |
| 3513 | Delete is still paused. The files left could not be checked. Continue checks them again. | La suppression est toujours en pause. Les fichiers restants n’ont pas pu être contrôlés. « Reprendre » les contrôle à nouveau. |
| 3514 | Delete finished · {moved} moved · {failed} failed | Suppression terminée · Déplacés : {moved} · Échecs : {failed} |
| 3515 | Stays in place. {reason} | Reste en place. {reason} |
| 3525 | A written change was undone. The file is as it was before. | Une modification écrite a été annulée. Le fichier est comme avant. |
| 3712 | Remove the saved view {name}? | Retirer la vue enregistrée {name} ? |
| 3819 | BeatNeat can't read the audio of these files. Remove the ones you have another readable copy of. Activity can restore the batch from the recovery folder. When a backup copy decodes better, replace the file's audio from it instead. | BeatNeat ne peut pas lire le son de ces fichiers. Retirez ceux dont vous avez une autre copie lisible. Activité peut restaurer le lot depuis le dossier de récupération. Si une sauvegarde se décode mieux, utilisez son audio à la place. |
| 3820 | End the replacement after the current file (it asks first); the files done so far stay replaced, and Undo puts them back. It can't pause part-way. | Après confirmation, arrêter le remplacement après ce fichier. Les fichiers remplacés le restent. « Annuler la modification » permet de les restaurer. Pause impossible. |
| 3821 | Take the selected files' audio from the backup copies that decode better, under their own tags (asks first). | Après confirmation, prendre l’audio des sauvegardes mieux décodées et garder les balises des fichiers choisis. |
| 3822 | Remove the selected files that have a readable copy (all of them when none is selected): recoverable, asks first. | Retirer les fichiers choisis ayant une copie lisible (tous si aucune sélection). Confirmation et restauration possible. |
| 3823 | No selected file has a readable copy to keep instead. | Aucun fichier choisi n’a de copie lisible à conserver. |
| 3824 | Select files whose backup decodes better (Check backups finds them). | Choisissez les fichiers avec une meilleure sauvegarde (Vérifier les sauvegardes). |
| 3825 | {words} · the removal stays paused with {left} left | {words} · retrait en pause, reste : {left} |
| 3826 |  · paused with {files} left; Continue checks them again and asks you to confirm them |  · en pause, reste : {files}. Reprendre lance une vérification et demande confirmation |
| 3827 | Nothing can be removed:  | Retrait impossible :  |
| 3828 | Removal cancelled. No files changed. | Retrait annulé. Aucun fichier modifié. |
| 3829 | Removal cancelled · nothing changed | Retrait annulé · aucun changement |
| 3933 | Check each file and its readable copy are exactly as they were in the preview. | Vérifier que chaque fichier et sa copie lisible sont identiques à ceux de l’aperçu. |
| 3934 | Give each file's Plex rating, plays, collections and labels to its readable copy, and record it. | Transférer la note, les lectures, les collections et les étiquettes Plex de chaque fichier à sa copie lisible et enregistrer ce transfert. |
| 3935 | Move each file to the Recycle Bin or the recovery folder (never deleted) and point its Plex playlist entries at its copy. | Déplacer chaque fichier vers la corbeille ou le dossier de récupération (sans le supprimer) et le remplacer par sa copie dans les listes Plex. |
| 3936 | Ask Plex to rescan the folders and check it no longer lists the removed files. | Demander à Plex de réanalyser les dossiers et vérifier que les fichiers retirés ne figurent plus dans la liste. |
| 3937 | Undo in Activity brings the files back from the recovery folder and takes back what moved in Plex. Restore files in the Recycle Bin in Windows. | « Annuler la modification » dans Activité récupère les fichiers du dossier de récupération et annule les transferts dans Plex. Restaurez les fichiers de la corbeille dans Windows. |
| 3938 | 1 · Each file's Plex playlist entries go to its readable copy, and {count} file gives its Plex rating, plays, collections and labels to its copy.<br>2 · Each file's Plex playlist entries go to its readable copy, and {count} files give their Plex ratings, plays, collections and labels to their copies.<br>1 000 000 · Each file's Plex playlist entries go to its readable copy, and {count} files give their Plex ratings, plays, collections and labels to their copies. | 1 · Dans les listes Plex, chaque fichier est remplacé par sa copie lisible. Pour {count} fichier, la copie reçoit aussi la note, les lectures, les collections et les étiquettes Plex.<br>2 · Dans les listes Plex, chaque fichier est remplacé par sa copie lisible. Pour {count} fichiers, les copies reçoivent aussi les notes, les lectures, les collections et les étiquettes Plex.<br>1 000 000 · Dans les listes Plex, chaque fichier est remplacé par sa copie lisible. Pour {count} fichiers, les copies reçoivent aussi les notes, les lectures, les collections et les étiquettes Plex. |
| 3939 | Each file's Plex playlist entries go to its readable copy. | Dans les listes de lecture Plex, chaque fichier est remplacé par sa copie lisible. |
| 3940 | This moves {destinations}.  | Ce déplacement concerne {destinations}.  |
| 3941 | Their readable copies keep their place in Plex playlists. Restore in Activity brings them back. | Les copies lisibles gardent leur place dans les listes de lecture Plex. Restaurer dans Activité rétablit les fichiers. |

#### Doublons

| Nº | Anglais | Traduction proposée |
| ---: | --- | --- |
| 29 | Some companion files could not enter recovery. Check their paths above. | Certains fichiers associés n’ont pas pu être placés en récupération. Vérifiez les chemins ci-dessus. |
| 30 | 1 · {n} copy was not removed (status {status}); they stay where they were.<br>2 · {n} copies were not removed (status {status}); they stay where they were.<br>1 000 000 · {n} copies were not removed (status {status}); they stay where they were. | 1 · {n} copie n’a pas été retirée et reste en place (état : {status}).<br>2 · {n} copies n’ont pas été retirées et restent en place (état : {status}).<br>1 000 000 · {n} copies n’ont pas été retirées et restent en place (état : {status}). |
| 31 | These copies cannot be removed now: {reasons} | Impossible de retirer ces copies pour le moment : {reasons} |
| 32 | Recovery settings changed. Choose Remove again. | Les réglages de récupération ont changé. Choisissez à nouveau « Retirer ». |
| 33 | A copy changed during the byte check. Compare again before retrying. | Une copie a changé pendant le contrôle des octets. Comparez à nouveau avant de réessayer. |
| 34 | The removal stopped: {detail} | Retrait interrompu : {detail} |
| 35 | These copies are kept or removed with their whole albums, so another copy cannot be chosen here. | Ces copies sont gardées ou retirées avec leur album entier. Vous ne pouvez donc pas choisir une autre copie ici. |
| 36 | Preview removal for this group on different albums. A separate confirmation applies. | Voir l’aperçu du retrait de ce groupe présent sur différents albums. Une confirmation distincte est requise. |
| 37 | Review where the copies marked Remove will go and what the kept copy will receive before confirming the removal. | Avant de confirmer, vérifiez où iront les copies à retirer et ce que recevra la copie conservée. |
| 38 | Back up and verify the listed companion files before moving them. | Sauvegarder et vérifier les fichiers associés indiqués avant de les déplacer. |
| 39 | Move the listed audio files to the {trash}. | Déplacer les fichiers audio indiqués vers la {trash}. |
| 40 | Apply the listed Plex changes and record each transfer. | Appliquer les modifications Plex indiquées et consigner chaque transfert. |
| 41 | Copy the listed audio files to the recovery folder and verify them before removal. | Copier les fichiers audio indiqués dans le dossier de récupération et les vérifier avant le retrait. |
| 42 | {size} could be freed. The removal moves {destinations}. Nothing is deleted permanently. | Espace libérable : {size}. Le retrait déplace les fichiers suivants : {destinations}. Rien n’est supprimé définitivement. |
| 43 | Undo takes back the carries where backups are available. | L’annulation défait les transferts pour lesquels une sauvegarde est disponible. |
| 44 | Undo restores files from the recovery folder and takes back the carries where backups are available. | L’annulation restaure les fichiers depuis le dossier de récupération et défait les transferts pour lesquels une sauvegarde est disponible. |
| 45 | Restore audio copies moved to the {trash} from there. | Restaurez les copies audio envoyées dans la {trash} depuis celle-ci. |
| 46 | Write the removed copies' reviewed tags and rating frames to the kept copy, backed up and verified first (only when there are any). | S’il y en a, écrire les tags et trames de notation vérifiés des copies retirées dans la copie conservée, après sauvegarde et vérification. |
| 47 | From your backup in {path}, with its older tags; tags researched after restore. It is not byte-identical to the removed copy. | Depuis votre sauvegarde dans {path}, avec ses anciens tags. Ils seront recherchés après la restauration. Les octets diffèrent de ceux de la copie retirée. |
| 48 | End after the current swap and forget the swaps not started; it asks first. The swaps carried out stay carried out, and Activity shows how to bring their copies back. | Terminer après le remplacement en cours et oublier ceux qui n’ont pas commencé, après confirmation. Les remplacements effectués sont conservés. La rubrique Activité indique comment récupérer les copies. |
| 49 | No two copies have the same bytes (their tags or audio data differ). | Aucune copie n’est identique octet par octet à une autre. Les tags ou les données audio diffèrent. |
| 50 | {largest} of {copies} copies are byte-identical; the others differ in their bytes. | {largest} copies sur {copies} sont identiques octet par octet. Les autres diffèrent. |
| 51 | Removing one group's copies is one confirmed step: it can't pause or be cancelled part-way, and Restore brings them back. | Le retrait des copies d’un groupe forme une seule étape confirmée, sans pause ni annulation en cours. « Restaurer » permet de les récupérer. |
| 52 | Removing one group's copies is one confirmed step (each copy to the Recycle Bin or recovery, recorded): it can't hold part-way. | Le retrait des copies d’un groupe constitue une seule étape confirmée, sans pause possible. Chaque déplacement vers la corbeille ou le dossier de récupération est enregistré. |
| 53 | Check the affected playlists and restore the entries this repair changed. | Vérifier les listes concernées et restaurer les entrées modifiées par cette réparation. |
| 54 | Past duplicate removals compared again with today's ranking and proof. Each row is a swap that would bring a better copy or another recording back from the recovery folder, from a backup copy proven to be the removed file, or from your backup's original with its older tags (researched after restore). Review swaps before carrying them out. The swap repairs a copy with a repairable finding. Activity shows how to restore the copies a swap removed. | Les retraits passés ont été réévalués selon le classement et les preuves actuels. Chaque ligne propose de récupérer une meilleure copie ou un autre enregistrement depuis le dossier de récupération, une sauvegarde dont l’identité a été vérifiée ou l’original de votre sauvegarde avec ses anciens tags. Ceux-ci seront recherchés après la restauration. Vérifiez les remplacements avant de les effectuer. Les défauts réparables seront corrigés. La rubrique Activité indique comment restaurer les copies retirées. |
| 55 | When the copy you keep is not in a playlist yet, it takes the place of the removed one. When it is there already, only the entry of the removed copy goes. No song is in a playlist twice after that. Smart playlists and music files are not changed. Undo takes the added entries out and puts the old ones back, as long as Plex still has them. | Si la copie que vous gardez ne figure pas encore dans une liste de lecture, elle y prend la place de la copie retirée. Si elle y figure déjà, seule l’entrée de la copie retirée disparaît. Aucun morceau ne se trouve ensuite deux fois dans une liste. Les listes de lecture intelligentes et les fichiers musicaux ne changent pas. L’annulation retire les entrées ajoutées et remet les anciennes, tant que Plex les possède encore. |
| 56 | Point the entry at the retained copy, or remove it where the playlist holds that copy already. | Faire pointer l’entrée vers la copie conservée, ou la retirer si la liste contient déjà cette copie. |
| 57 | The app could not verify where to move the copies. | Impossible de vérifier la destination des copies. |
| 58 | The app could not check space in the recovery folder. | Impossible de contrôler l’espace disponible dans le dossier de récupération. |
| 60 | The whole albums only partly overlap (not every track of one has a proven copy in the other); both are kept whole and nothing is removed from them. | Les albums complets ne se recoupent qu’en partie. Certains morceaux n’ont pas de copie avérée sur l’autre album. Les deux albums sont conservés en entier. |
| 61 | Another track of this whole album cannot be removed; an album is removed whole or not at all, so every copy in it is kept. | Un autre morceau de cet album ne peut pas être retiré. Un album est retiré en entier ou pas du tout, toutes ses copies sont donc conservées. |
| 62 | The selection names only some files of whole albums the rule decides together; name every file of both albums so the losing album is removed whole, never in part. | La sélection ne couvre qu’une partie des deux albums traités ensemble. Sélectionnez tous les fichiers des deux albums pour que l’album écarté soit retiré en entier. |
| 63 | The kept copy's metadata carry was not written; nothing was removed. | Impossible d’écrire les métadonnées sur la copie à conserver. Rien n’a été retiré. |
| 64 | The removed copy's reviewed title names another version than the kept copy's tags; its metadata is not carried and the group is not removed. | Le titre vérifié de la copie à retirer indique une version différente de celle des tags de la copie à conserver. Les métadonnées ne sont pas transférées et le groupe est conservé. |
| 65 | The copy the rule keeps is a damaged source; nothing is removed. | La copie retenue par la règle est endommagée. Rien n’est retiré. |
| 66 | A removed copy is in a static Plex playlist but the kept copy is outside the Plex folder mapping, so its entries could not follow it. | Une copie à retirer figure dans une liste de lecture Plex statique. La copie conservée est hors des dossiers associés à Plex et ne peut donc pas recevoir ces entrées. |
| 67 | The copy the rule keeps could not be read just now (its storage did not answer); compare again when it answers. Nothing is removed. | Impossible de lire la copie retenue par la règle, car le stockage ne répond pas. Comparez à nouveau lorsqu’il répondra. Rien n’est retiré. |
| 68 | A removed copy is in a static Plex playlist and playlist carry is off in Settings; its entries would be lost. | Une copie à retirer figure dans une liste de lecture Plex statique. Le transfert des listes est désactivé dans les réglages. Ses entrées seraient perdues. |
| 69 | The Plex playlists could not be read, so the removed copies' playlist entries cannot be recorded; try again when Plex answers. | Impossible de lire les listes de lecture Plex et donc d’enregistrer les entrées des copies à retirer. Réessayez quand Plex répondra. |
| 70 | A copy to remove is the same file as the kept copy (another name for it: a link, a hard link, a folder junction, or a mapped drive and its network name); removing it would remove the kept copy, so nothing in the group is removed. | Une copie à retirer est le même fichier que la copie à conserver sous un autre nom, par un lien, un lien physique, une jonction de dossiers ou un lecteur réseau. Le retrait toucherait aussi la copie à conserver. Rien n’est retiré dans ce groupe. |
| 71 | The removed copies' user data was not carried to the retained copy; nothing was removed (what was applied was undone). | Les données utilisateur n’ont pas été transférées à la copie conservée. Les modifications appliquées ont été annulées. Rien n’a été retiré. |
| 72 | A copy's rating and play-count frames could not be read, so they could not be carried. | Impossible de lire et donc de transférer les trames de note et de nombre d’écoutes d’une copie. |
| 73 | A removed copy has a Plex rating, plays or tags, but the retained copy that would receive them is not in Plex; synchronize it and preview again. | Une copie à retirer a une note, des écoutes ou des tags Plex. La copie qui les recevrait n’est pas dans Plex. Synchronisez-la et affichez à nouveau l’aperçu. |
| 74 | Plex did not answer, so the removed copies' ratings, plays and tags could not be recorded. Try again when Plex answers, or choose Carry what can be carried in Duplicate copies: user data to allow such removals and report what could not be carried. | Plex n’a pas répondu. Impossible d’enregistrer les notes, écoutes et tags des copies à retirer. Réessayez quand Plex répondra, ou choisissez « Transférer ce qui est possible » dans « Doublons : données utilisateur » pour autoriser le retrait et signaler les transferts impossibles. |
| 75 | The retained copy cannot be written with the removed copy's rating and play-count frames (see refusal&#95;detail). | Impossible d’écrire les trames de note et de nombre d’écoutes de la copie à retirer dans la copie à conserver (voir refusal&#95;detail). |
| 76 | Copy it back to its folder (never over a file that is there now) and verify it. | Recopier chaque fichier dans son dossier, sans jamais écraser un fichier existant, puis le vérifier. |
| 77 | Some copies could not be restored. Check Activity for details. | Certaines copies n’ont pas pu être restaurées. Consultez Activité pour en savoir plus. |
| 78 | 1 · {n} copy is in the {trash}. Restore those from there.<br>2 · {n} copies are in the {trash}. Restore those from there.<br>1 000 000 · {n} copies are in the {trash}. Restore those from there. | 1 · {n} copie est dans la {trash}. Restaurez-la depuis celle-ci.<br>2 · {n} copies sont dans la {trash}. Restaurez-les depuis celle-ci.<br>1 000 000 · {n} copies sont dans la {trash}. Restaurez-les depuis celle-ci. |
| 79 | Restore verified copies from the recovery folder and reverse any changes to the kept copy where possible. Restore copies in the {trash} from there. | Restaurer les copies vérifiées du dossier de récupération et, si possible, annuler les modifications de la copie conservée. Restaurez directement les copies placées dans la {trash} depuis celle-ci. |
| 80 | Undo any supported transfers of ratings, plays, tags and rating frames. | Annuler les transferts de notes, d’écoutes, de tags et de trames de notation pris en charge. |
| 81 | 1 · {n} copy comes back, {backups} of them copied from backup copies (the backup copies don't change)<br>2 · {n} copies come back, {backups} of them copied from backup copies (the backup copies don't change)<br>1 000 000 · {n} copies come back, {backups} of them copied from backup copies (the backup copies don't change) | 1 · {n} copie revient, dont {backups} issue de sauvegardes (les sauvegardes restent intactes)<br>2 · {n} copies reviennent, dont {backups} à partir de sauvegardes (les sauvegardes restent intactes)<br>1 000 000 · {n} copies reviennent, dont {backups} à partir de sauvegardes (les sauvegardes restent intactes) |
| 82 | Fingerprint the restored copies, then remove the copies they replace through the normal duplicate removal checks for proof, whole albums, carries and Plex. | Calculer les empreintes des copies restaurées, puis retirer les copies qu’elles remplacent après les contrôles habituels d’un retrait de doublons : preuves, albums complets, transferts et Plex. |
| 83 | Repair a restored copy's repairable finding (the existing repairs). | Corriger les défauts réparables d’une copie restaurée avec les outils existants. |
| 84 | Playlist entries, Plex user data and reviewed tags follow the kept copy. | Les entrées de listes de lecture, les données utilisateur Plex et les tags vérifiés suivent la copie conservée. |
| 85 | 1 · {n} copy leaves the Library<br>2 · {n} copies leave the Library<br>1 000 000 · {n} copies leave the Library | 1 · {n} copie quitte la bibliothèque<br>2 · {n} copies quittent la bibliothèque<br>1 000 000 · {n} copies quittent la bibliothèque |
| 86 | 1 · {n} copy moves to the recovery folder<br>2 · {n} copies move to the recovery folder<br>1 000 000 · {n} copies move to the recovery folder | 1 · {n} copie rejoint le dossier de récupération<br>2 · {n} copies rejoignent le dossier de récupération<br>1 000 000 · {n} copies rejoignent le dossier de récupération |
| 87 | 1 · {n} copy is your backup's original, not byte-identical to the removed copy: restored with its older tags, no tag is written or carried onto it, and its tags are researched after restore.<br>2 · {n} copies are your backup's original, not byte-identical to the removed copy: restored with its older tags, no tag is written or carried onto it, and its tags are researched after restore.<br>1 000 000 · {n} copies are your backup's original, not byte-identical to the removed copy: restored with its older tags, no tag is written or carried onto it, and its tags are researched after restore. | 1 · {n} copie est l’original de votre sauvegarde. Ses octets diffèrent de ceux de la copie retirée. Elle revient avec ses anciens tags, sans écriture ni transfert. Ses tags sont recherchés après la restauration.<br>2 · {n} copies sont les originaux de votre sauvegarde. Leurs octets diffèrent de ceux des copies retirées. Elles reviennent avec leurs anciens tags, sans écriture ni transfert. Leurs tags sont recherchés après la restauration.<br>1 000 000 · {n} copies sont les originaux de votre sauvegarde. Leurs octets diffèrent de ceux des copies retirées. Elles reviennent avec leurs anciens tags, sans écriture ni transfert. Leurs tags sont recherchés après la restauration. |
| 88 | 1 · {n} restored copy is repaired<br>2 · {n} restored copies are repaired<br>1 000 000 · {n} restored copies are repaired | 1 · {n} copie restaurée est réparée<br>2 · {n} copies restaurées sont réparées<br>1 000 000 · {n} copies restaurées sont réparées |
| 89 | 1 · {n} copy comes back from the recovery folder<br>2 · {n} copies come back from the recovery folder<br>1 000 000 · {n} copies come back from the recovery folder | 1 · {n} copie revient du dossier de récupération<br>2 · {n} copies reviennent du dossier de récupération<br>1 000 000 · {n} copies reviennent du dossier de récupération |
| 90 | The copies the swap restored from the recovery folder stay in the Library; Undo moves the copies it copied from backup copies to the recovery folder. | Les copies restaurées depuis le dossier de récupération restent dans la bibliothèque. L’annulation déplace celles issues de sauvegardes vers le dossier de récupération. |
| 91 | Restore each better copy from the recovery folder, or copy it from your backup, and check that it is the same file. | Restaurer chaque meilleure copie depuis le dossier de récupération ou la copier depuis votre sauvegarde, puis vérifier qu’il s’agit du même fichier. |
| 92 | Choose the recovery folder for local removals before confirming a swap. | Avant de confirmer un remplacement, choisissez le dossier de récupération pour les retraits locaux. |
| 1567 | No retention-expired backups · retention preserves current Undo evidence · Clear All can retire {count} terminal directories ({files} files · {size}); {protected} recovery/unknown directories remain protected{totals}{note} | Aucune sauvegarde expirée · Les éléments nécessaires à l’annulation sont conservés. « Tout effacer » peut retirer {count} dossiers d’opérations terminées ({files} fichiers · {size}). Dossiers de récupération ou inconnus toujours protégés : {protected}{totals}{note} |
| 1568 | Clear all backups paused · {scope} · {left} transactions left; Continue checks them again and asks you to confirm them | Effacement de toutes les sauvegardes en pause · {scope} · Opérations restantes : {left}. « Reprendre » les vérifie à nouveau et vous demande de les confirmer. |
| 1569 | Clear all backups paused while previewing · {scope}; Continue checks the folders left | Effacement de toutes les sauvegardes en pause pendant l’aperçu · {scope}. « Reprendre » vérifie les dossiers restants. |
| 1570 | No retention-expired backups · current Undo and recovery evidence remains protected | Aucune sauvegarde expirée · Les éléments nécessaires à l’annulation et à la récupération restent protégés. |
| 1571 | Also the Undo backups of older changes | Retirer aussi les sauvegardes permettant d’annuler les anciennes modifications |
| 1572 | Every finished change older than the chosen age loses its backup: those changes can no longer be undone. | Chaque modification terminée datant de plus de la durée choisie perd sa sauvegarde. Vous ne pourrez plus annuler ces modifications. |
| 1573 | Only backups Undo no longer needs · Recommended | Uniquement les sauvegardes devenues inutiles pour l’annulation · Recommandé |
| 1574 | Changes that failed, were rolled back or were already undone. Every change you can still undo keeps its backup. | Modifications qui ont échoué, ont été annulées automatiquement ou ont déjà été annulées. Chaque modification que vous pouvez encore annuler conserve sa sauvegarde. |
| 1575 | 3. Restart BeatNeat with no other BeatNeat process running: the start writes and checks the copy and swaps it in; the current file is kept beside it. | 3. Redémarrez BeatNeat sans autre processus BeatNeat en cours. Au démarrage, BeatNeat crée la copie, la vérifie et la met en place. Le fichier actuel reste à côté. |
| 3120 | The copy the rule keeps wins only by its higher bit depth or sample rate, and nothing measured shows that the extra detail is real. Choose Analyse the audio, or choose the copy to keep. | La copie retenue par la règle ne l’emporte que par sa profondeur de bits ou sa fréquence d’échantillonnage supérieure. Aucune mesure ne montre que ces détails supplémentaires sont réels. Choisissez « Analyser l’audio » ou choisissez la copie à conserver. |
| 3212 | The rule would keep a lossy copy and remove a lossless one. Nothing is removed until you choose the copy to keep. | La règle conserverait une copie avec perte et retirerait une copie sans perte. Rien n’est retiré tant que vous n’avez pas choisi la copie à conserver. |
| 3213 | Nothing shows for certain which copy is better: the one the rule keeps may come from a file of lower quality, such as an MP3, or the recording itself has no higher frequencies. Nothing is removed until you choose the copy to keep. | Rien n’indique avec certitude quelle copie est la meilleure : celle que la règle conserve provient peut-être d’un fichier de qualité inférieure, comme un MP3, ou l’enregistrement lui-même ne contient pas de fréquences plus élevées. Rien n’est retiré tant que vous n’avez pas choisi la copie à conserver. |
| 3289 | The copy that would stay has more damage. Choose which copy to keep before removing any. | La copie qui resterait est plus endommagée. Choisissez la copie à conserver avant d’en retirer une. |
| 3290 | The sound of one or more copies has not been measured. Choose Analyse the audio before removing any copies. | Le son d’une ou de plusieurs copies n’a pas été mesuré. Choisissez « Analyser l’audio » avant de retirer des copies. |
| 3291 | BeatNeat repairs a small fault in this file when it removes the others. The sound stays the same. | BeatNeat répare un petit défaut de ce fichier quand il retire les autres. Le son reste le même. |
| 3292 | You cleared “Remove this copy”, so it stays. | Vous avez décoché « Retirer cette copie », elle reste donc en place. |
| 3528 | Moves files where you can get them back | Déplace les fichiers là où vous pourrez les récupérer |

#### Activité

| Nº | Anglais | Traduction proposée |
| ---: | --- | --- |
| 115 | Undo the tag change first, then the repair Apply ran before it, each through its own Undo, so the file is exactly as it was before Apply. The row's own Undo undoes the tag change alone and keeps the repair. A confirmation follows. | Annuler séparément la modification des tags, puis la réparation effectuée juste avant par Appliquer. Le fichier retrouve ainsi son état exact avant l’application. Le bouton de la ligne annule uniquement la modification des tags et conserve la réparation. Une confirmation suivra. |
| 116 | Put this song's original back from the backup folder. The other songs stay trimmed. A confirmation follows. | Restaurer l’original de ce morceau depuis le dossier de sauvegarde. Les autres morceaux restent raccourcis. Une confirmation suivra. |
| 117 | Put back every file this Bulk Apply wrote and kept, newest first, each from its verified backup. A file changed since, or without a backup, is left as it is and listed. A confirmation follows. | Restaurer tous les fichiers écrits et conservés lors de cette application par lot, du plus récent au plus ancien, depuis leur sauvegarde vérifiée. Les fichiers modifiés depuis ou sans sauvegarde restent tels quels et sont répertoriés. Une confirmation suivra. |
| 118 | Undo the repairs too? | Annuler aussi les réparations ? |
| 119 | 1 · Put back the {n} file Review wrote, newest first, each from its verified backup and at its old place.<br>2 · Put back the {n} files Review wrote, newest first, each from its verified backup and at its old place.<br>1 000 000 · Put back the {n} files Review wrote, newest first, each from its verified backup and at its old place. | 1 · Restaurer {n} fichier écrit dans Vérification depuis sa sauvegarde vérifiée à son emplacement d’origine.<br>2 · Restaurer les {n} fichiers écrits dans Vérification depuis leurs sauvegardes vérifiées à leur emplacement d’origine, du plus récent au plus ancien.<br>1 000 000 · Restaurer les {n} fichiers écrits dans Vérification depuis leurs sauvegardes vérifiées à leur emplacement d’origine, du plus récent au plus ancien. |
| 120 | 1 · Put back the {n} file Review wrote, newest first, each from its verified backup and at its old place, and undo the repairs Apply ran before its tags.<br>2 · Put back the {n} files Review wrote, newest first, each from its verified backup and at its old place, and undo the repairs Apply ran before their tags.<br>1 000 000 · Put back the {n} files Review wrote, newest first, each from its verified backup and at its old place, and undo the repairs Apply ran before their tags. | 1 · Restaurer {n} fichier écrit dans Vérification depuis sa sauvegarde vérifiée à son emplacement d’origine. Annuler les réparations effectuées avant l’écriture des tags.<br>2 · Restaurer les {n} fichiers écrits dans Vérification depuis leurs sauvegardes vérifiées à leur emplacement d’origine, du plus récent au plus ancien. Annuler les réparations effectuées avant l’écriture des tags.<br>1 000 000 · Restaurer les {n} fichiers écrits dans Vérification depuis leurs sauvegardes vérifiées à leur emplacement d’origine, du plus récent au plus ancien. Annuler les réparations effectuées avant l’écriture des tags. |
| 121 | Leave a file that changed since, or has no backup, as it is, and list it. | Laisser tels quels les fichiers modifiés depuis ou sans sauvegarde et les répertorier. |
| 122 | Restore it from its verified backup through its own Undo, newest first, then undo its repairs, newest first. | Restaurer chaque fichier depuis sa sauvegarde vérifiée en annulant sa modification, du plus récent au plus ancien. Annuler ensuite ses réparations, de la plus récente à la plus ancienne. |
| 123 | 1 · Put back the {n} file this Bulk Apply wrote and kept, newest first, each from its verified backup and at its old place.<br>2 · Put back the {n} files this Bulk Apply wrote and kept, newest first, each from its verified backup and at its old place.<br>1 000 000 · Put back the {n} files this Bulk Apply wrote and kept, newest first, each from its verified backup and at its old place. | 1 · Restaurer {n} fichier écrit et conservé lors de cette application par lot depuis sa sauvegarde vérifiée à son emplacement d’origine.<br>2 · Restaurer les {n} fichiers écrits et conservés lors de cette application par lot depuis leurs sauvegardes vérifiées à leur emplacement d’origine, du plus récent au plus ancien.<br>1 000 000 · Restaurer les {n} fichiers écrits et conservés lors de cette application par lot depuis leurs sauvegardes vérifiées à leur emplacement d’origine, du plus récent au plus ancien. |
| 124 | 1 · Put back the {n} file this Bulk Apply wrote and kept, newest first, each from its verified backup and at its old place, and undo the repairs Apply ran before its tags.<br>2 · Put back the {n} files this Bulk Apply wrote and kept, newest first, each from its verified backup and at its old place, and undo the repairs Apply ran before their tags.<br>1 000 000 · Put back the {n} files this Bulk Apply wrote and kept, newest first, each from its verified backup and at its old place, and undo the repairs Apply ran before their tags. | 1 · Restaurer {n} fichier écrit et conservé lors de cette application par lot depuis sa sauvegarde vérifiée à son emplacement d’origine. Annuler les réparations effectuées avant l’écriture des tags.<br>2 · Restaurer les {n} fichiers écrits et conservés lors de cette application par lot depuis leurs sauvegardes vérifiées à leur emplacement d’origine, du plus récent au plus ancien. Annuler les réparations effectuées avant l’écriture des tags.<br>1 000 000 · Restaurer les {n} fichiers écrits et conservés lors de cette application par lot depuis leurs sauvegardes vérifiées à leur emplacement d’origine, du plus récent au plus ancien. Annuler les réparations effectuées avant l’écriture des tags. |
| 125 | Save any displaced file in recovery. Restore the previous file or its absence. | Conserver tout fichier remplacé dans l’espace de récupération. Rétablir le fichier précédent ou son absence. |
| 126 | Restore the folder as it was just before you settled this change. | Rétablir le dossier tel qu’il était juste avant votre décision sur cette modification. |
| 127 | Undo this choice? | Annuler ce choix ? |
| 128 | End after the current file and forget the files left; it asks first. The files put back so far stay put back, and the files left keep their changes, each with its own Undo. | Après confirmation, arrêter après le fichier en cours et oublier la liste des fichiers restants. Les fichiers restaurés le restent. Les autres conservent leurs modifications, que vous pouvez annuler séparément. |
| 129 | {reason} Files already written stay written. Check Activity for available Undo actions. | {reason} Les modifications déjà enregistrées sont conservées. Consultez Activité pour voir les modifications que vous pouvez annuler. |
| 130 | Check each file is still the one its Apply left; a changed or missing file is left as it is and its cover stays saved. | Vérifier que chaque fichier est resté tel qu’après l’application. Tout fichier modifié ou manquant est laissé tel quel et sa pochette reste enregistrée. |
| 131 | 1 · Embed the cover chosen in Review in {n} file whose approved tags were already applied.<br>2 · Embed the cover chosen in Review in {n} files whose approved tags were already applied.<br>1 000 000 · Embed the cover chosen in Review in {n} files whose approved tags were already applied. | 1 · Intégrer la pochette choisie dans Vérification à {n} fichier dont les tags approuvés ont déjà été appliqués.<br>2 · Intégrer la pochette choisie dans Vérification à {n} fichiers dont les tags approuvés ont déjà été appliqués.<br>1 000 000 · Intégrer la pochette choisie dans Vérification à {n} fichiers dont les tags approuvés ont déjà été appliqués. |
| 132 | The old picture is not kept. These cover writes cannot be undone. | L’ancienne image n’est pas conservée. Ces écritures de pochettes ne pourront pas être annulées. |
| 133 | Could not confirm which covers were written. Check Activity. | Impossible de confirmer quelles pochettes ont été écrites. Consultez Activité. |
| 134 | Confirm the listed files to embed each waiting cover. BeatNeat backs up and verifies each file. Undo needs the backup, which BeatNeat keeps by default. | Confirmez la liste des fichiers pour y intégrer les pochettes en attente. BeatNeat sauvegarde et vérifie chaque fichier. Pour annuler, il faut la sauvegarde que BeatNeat conserve par défaut. |
| 135 | The changed file goes to the recovery folder and the original is in its place again with its tags, as before the conversion. Activity keeps both the change and its Undo. | Le fichier modifié va dans le dossier de récupération et l’original reprend sa place avec ses tags, comme avant la conversion. Activité conserve la modification et son annulation. |
| 136 | The changed file goes to the recovery folder and the original is in its place again with its tags, as before the leveling. Activity keeps both the change and its Undo. | Le fichier modifié va dans le dossier de récupération et l’original reprend sa place avec ses tags, comme avant la normalisation du volume. Activité conserve la modification et son annulation. |
| 137 | Move the changed file to the recovery folder and put back an original it replaced, verified. | Déplacer le fichier modifié vers le dossier de récupération, puis restaurer et vérifier l’original qu’il a remplacé, le cas échéant. |
| 138 | Restore the original audio bytes recorded for this repair. | Restaurer les octets audio d’origine enregistrés pour cette réparation. |
| 139 | None of the songs left has a backup to go back to. | Aucun des morceaux restants n’a de sauvegarde à restaurer. |
| 140 | The album cover Undo could not be verified. Check Activity. | Impossible de vérifier l’annulation de la modification de la pochette d’album. Consultez Activité. |
| 141 | Undo did not finish · check Activity | Restauration inachevée · consultez Activité |
| 142 | BeatNeat can't tell whether the Undo worked. Look in Activity. | BeatNeat ne sait pas si l’annulation a fonctionné. Consultez Activité. |
| 143 | The file was not restored. | Le fichier n’a pas été restauré. |
| 144 | The folder change could not be verified. Check Activity. | Impossible de vérifier la modification du dossier. Consultez Activité. |
| 145 | Could not confirm the folder choice · check Activity | Choix pour le dossier non confirmé · consultez Activité |
| 146 | Undo did not finish · nothing more was changed | Restauration inachevée · aucune autre modification |
| 147 | {outcome} Left as they are: {files}. | {outcome} Fichiers laissés tels quels : {files}. |
| 148 | 1 · {outcome} Left as they are: {files}; and {n} more.<br>2 · {outcome} Left as they are: {files}; and {n} more.<br>1 000 000 · {outcome} Left as they are: {files}; and {n} more. | 1 · {outcome} Fichiers laissés tels quels : {files} et {n} autre.<br>2 · {outcome} Fichiers laissés tels quels : {files} et {n} autres.<br>1 000 000 · {outcome} Fichiers laissés tels quels : {files} et {n} autres. |
| 149 | Its cleanup is waiting: the file could not be read to check it, so both copies of the original are kept. | Le nettoyage est en attente. Le fichier n’a pas pu être lu pour vérification. Les deux copies de l’original sont donc conservées. |
| 150 | The tag change was undone, but a repair could not be: {problems} Undo it from its own row in Activity. | La modification des tags a été annulée, mais une réparation n’a pas pu l’être. {problems} Annulez-la depuis sa propre ligne dans Activité. |
| 151 | The repair Undo is incomplete. Check Activity for its result. | L’annulation de la réparation est incomplète. Consultez le résultat dans Activité. |
| 152 | Tags undone · a repair is still in place | Tags rétablis · une réparation reste en place |
| 153 | The sidecar Undo did not verify. | Impossible de vérifier la restauration du fichier annexe. |
| 154 | Some files were not put back | Certains fichiers n’ont pas été restaurés |
| 155 | Undo did not finish · Activity names the songs | Restauration inachevée · morceaux indiqués dans Activité |
| 156 | That change can no longer be undone from here | Cette modification ne peut plus être annulée ici |
| 157 | Move it to the recovery folder and restore any picture it replaced. | Déplacer l’image vers le dossier de récupération et restaurer celle qu’elle a remplacée, le cas échéant. |
| 158 | The saved pictures could not be checked. Look in Activity. | Impossible de contrôler les images enregistrées. Consultez Activité. |
| 159 | 1 · Move {n} picture to the recovery folder. Leave all other files in place.<br>2 · Move {n} pictures to the recovery folder. Leave all other files in place.<br>1 000 000 · Move {n} pictures to the recovery folder. Leave all other files in place. | 1 · Déplacer {n} image vers le dossier de récupération. Laisser tous les autres fichiers en place.<br>2 · Déplacer {n} images vers le dossier de récupération. Laisser tous les autres fichiers en place.<br>1 000 000 · Déplacer {n} images vers le dossier de récupération. Laisser tous les autres fichiers en place. |
| 160 | Verify a recovery copy before removing each matching picture. | Vérifier une copie de récupération avant de retirer chaque image correspondante. |
| 161 | 1 · {n} interrupted change needs a check: {names}.<br>2 · {n} interrupted changes need a check: {names}.<br>1 000 000 · {n} interrupted changes need a check: {names}. | 1 · {n} modification interrompue est à contrôler : {names}.<br>2 · {n} modifications interrompues sont à contrôler : {names}.<br>1 000 000 · {n} modifications interrompues sont à contrôler : {names}. |
| 162 | 1 · BeatNeat couldn't prove whether it took effect<br>2 · BeatNeat couldn't prove whether they took effect<br>1 000 000 · BeatNeat couldn't prove whether they took effect | 1 · BeatNeat n’a pas pu vérifier si elle a pris effet<br>2 · BeatNeat n’a pas pu vérifier si elles ont pris effet<br>1 000 000 · BeatNeat n’a pas pu vérifier si elles ont pris effet |
| 163 | 1 · BeatNeat couldn't prove whether {n} of them took effect<br>2 · BeatNeat couldn't prove whether {n} of them took effect<br>1 000 000 · BeatNeat couldn't prove whether {n} of them took effect | 1 · BeatNeat n’a pas pu vérifier si {n} d’entre elles a pris effet<br>2 · BeatNeat n’a pas pu vérifier si {n} d’entre elles ont pris effet<br>1 000 000 · BeatNeat n’a pas pu vérifier si {n} d’entre elles ont pris effet |
| 164 | 1 · {n} is written but not yet recorded in the library<br>2 · {n} are written but not yet recorded in the library<br>1 000 000 · {n} are written but not yet recorded in the library | 1 · {n} modification a été écrite mais n’est pas encore enregistrée dans la bibliothèque<br>2 · {n} modifications ont été écrites mais ne sont pas encore enregistrées dans la bibliothèque<br>1 000 000 · {n} modifications ont été écrites mais ne sont pas encore enregistrées dans la bibliothèque |
| 165 | These files stay in the Windows Recycle Bin, including items removed before the recovery folder became the default. Right-click a file in the Recycle Bin and choose Restore to put it back. | Ces fichiers restent dans la Corbeille de Windows, y compris ceux retirés avant que le dossier de récupération ne devienne le choix par défaut. Pour remettre un fichier en place, faites un clic droit dessus dans la Corbeille et choisissez Restaurer. |
| 166 | Move the repaired file to the recovery folder and copy the original back, verified. | Déplacer le fichier réparé vers le dossier de récupération, puis recopier et vérifier l’original. |
| 167 | The original file comes back from the recovery folder, byte for byte; the repaired file goes there in its place. Activity keeps both the repair and its Undo. | Le fichier d’origine revient du dossier de récupération, à l’octet près, et le fichier réparé y prend sa place. Activité conserve la réparation et son annulation. |
| 168 | This list shows what still needs attention now, not every earlier warning. Some files may be written already, and only Library or Review still shows the old state. Nothing here writes a music file. | Cette liste montre ce qui nécessite encore une intervention, pas toutes les anciennes alertes. Certains fichiers sont peut-être déjà écrits, et seule Bibliothèque ou Vérification montre encore l’ancien état. Rien ici n’écrit de fichier musical. |
| 169 | The selected files need a new decision in Review. Activity never writes them again by itself. | Les fichiers sélectionnés nécessitent une nouvelle décision dans Vérification. Activité ne les réécrit jamais de sa propre initiative. |
| 170 | The comparison does not match this change. Check the file in Activity again. | La comparaison ne correspond pas à cette modification. Vérifiez à nouveau le fichier dans Activité. |
| 171 | Keeping the folder as shown closes this change. It leaves the files alone. | Conserver le dossier tel qu’il est affiché clôt cette modification sans toucher aux fichiers. |
| 172 | What should be in the folder? | Que doit contenir le dossier ? |
| 173 | Choosing the earlier state moves the current file to {folder}. You can undo this in Activity. | Le choix de l’état précédent déplace le fichier actuel vers {folder}. Vous pouvez annuler cette modification dans Activité. |
| 174 | Keep the written bytes and restore the verified original when there was one. | Conserver les octets écrits et restaurer l’original vérifié s’il existait. |
| 175 | Move the written sidecar to recovery. If it replaced a sidecar, put the original back. | Déplacer le fichier annexe écrit vers l’espace de récupération. S’il a remplacé un fichier annexe, restaurer l’original. |
| 176 | A repair that cannot be undone stays in place and is named; its own row in Activity offers its Undo. | Toute réparation impossible à annuler est conservée et signalée. Sa propre ligne dans Activité propose de l’annuler. |
| 177 | Restore the tags, original path and any linked files or cover changed by this Apply. | Restaurer les tags, le chemin d’origine et tout fichier lié ou toute pochette modifiés lors de cette application. |
| 178 | Restore one song from its verified backup. The other songs in this group stay as they are. | Restaurer un morceau depuis sa sauvegarde vérifiée. Les autres morceaux du groupe restent tels quels. |
| 179 | Undo the Review change for this song? | Annuler la modification de Vérification pour ce morceau ? |
| 180 | Undo the tag change, then the repair Apply ran before it, so the file is exactly as it was before Apply. | Annuler la modification des tags, puis la réparation qui l’a précédée, pour retrouver exactement le fichier d’avant l’application. |
| 181 | Album Undo needs every verified backup. The copies can be cleared under the {days}-day retention setting after this date. | L’annulation pour un album nécessite toutes les sauvegardes vérifiées. Après cette date, le délai de conservation de {days} jours permet de les supprimer. |
| 182 | 1 · {n} could not be put back.<br>2 · {n} could not be put back.<br>1 000 000 · {n} could not be put back. | 1 · Impossible de restaurer {n} morceau.<br>2 · Impossible de restaurer {n} morceaux.<br>1 000 000 · Impossible de restaurer {n} morceaux. |
| 183 | 1 · {n} could not be put back: {reason}.<br>2 · {n} could not be put back: {reason}.<br>1 000 000 · {n} could not be put back: {reason}. | 1 · Impossible de restaurer {n} morceau : {reason}.<br>2 · Impossible de restaurer {n} morceaux : {reason}.<br>1 000 000 · Impossible de restaurer {n} morceaux : {reason}. |
| 184 | Save the trimmed file in the backup folder and put the original back, verified. | Placer le fichier raccourci dans le dossier de sauvegarde, puis restaurer et vérifier l’original. |
| 185 | 1 · The original file of {n} song comes back from the backup folder, byte for byte, and the trimmed file goes there. A song that changed after the trim is left as it is and named.<br>2 · The original files of {n} songs come back from the backup folder, byte for byte, and the trimmed files go there. A song that changed after the trim is left as it is and named.<br>1 000 000 · The original files of {n} songs come back from the backup folder, byte for byte, and the trimmed files go there. A song that changed after the trim is left as it is and named. | 1 · Le fichier d’origine de {n} morceau est restauré octet par octet depuis le dossier de sauvegarde. Le fichier raccourci y prend sa place. Tout morceau modifié depuis est laissé tel quel et signalé.<br>2 · Les fichiers d’origine de {n} morceaux sont restaurés octet par octet depuis le dossier de sauvegarde. Les fichiers raccourcis y prennent leur place. Tout morceau modifié depuis est laissé tel quel et signalé.<br>1 000 000 · Les fichiers d’origine de {n} morceaux sont restaurés octet par octet depuis le dossier de sauvegarde. Les fichiers raccourcis y prennent leur place. Tout morceau modifié depuis est laissé tel quel et signalé. |
| 186 | 1 · The {n} file this change wrote goes back to its verified backup: tags and paths as they were before it. Activity keeps both the change and its Undo.<br>2 · The {n} files this change wrote go back to their verified backups: tags and paths as they were before it. Activity keeps both the change and its Undo.<br>1 000 000 · The {n} files this change wrote go back to their verified backups: tags and paths as they were before it. Activity keeps both the change and its Undo. | 1 · {n} fichier modifié sera restauré depuis sa sauvegarde vérifiée avec ses tags et chemins d’origine. Activité conserve la modification et son annulation.<br>2 · Les {n} fichiers modifiés seront restaurés depuis leurs sauvegardes vérifiées avec leurs tags et chemins d’origine. Activité conserve la modification et son annulation.<br>1 000 000 · Les {n} fichiers modifiés seront restaurés depuis leurs sauvegardes vérifiées avec leurs tags et chemins d’origine. Activité conserve la modification et son annulation. |
| 2034 | BeatNeat could not verify an interrupted lyrics copy. | BeatNeat n’a pas pu vérifier une copie de paroles interrompue. |
| 2035 | Keep this file and close the entry | Garder ce fichier et fermer l’entrée |
| 2036 | Leave the song, lyrics file and any backup as they are. Close only this entry. | Le morceau, les paroles et la sauvegarde restent en l’état. Seule cette entrée sera fermée. |
| 2037 | You cannot reopen this entry or undo this copy. | Vous ne pourrez plus ouvrir cette entrée ni annuler la copie. |
| 3286 | The result of the Undo is not known | Le résultat de l’annulation est inconnu |
| 3526 | Check every file before you confirm. This closes the recovery entry and records your decision in Activity. BeatNeat will leave every file where it is. | Vérifiez chaque fichier avant de confirmer. Cette action clôt l’entrée de récupération et consigne votre décision dans Activité. BeatNeat laissera chaque fichier à son emplacement actuel. |
| 3527 | Decision recorded in Activity. No files changed. | Décision consignée dans Activité. Aucun fichier n’a été modifié. |
| 3633 | When an Apply, a cover write or an Undo was interrupted before it published anything, startup recovery moved its own incomplete copy into the backup folder's interrupted-stage folder and kept it. The file the operation started from was unchanged, so these copies are no longer needed. Nothing is removed until you confirm the preview. | Si une application, une écriture de pochette ou une annulation a été interrompue avant tout changement, la récupération a conservé la copie incomplète dans interrupted-stage du dossier de sauvegarde. Le fichier de départ reste intact. Ces copies sont inutiles. Rien n’est retiré avant confirmation de l’aperçu. |
| 3634 | Clears the copies of {folders}: {files}, {size}. | Retire les copies de {folders} : {files}, {size}. |
| 3635 | 1 · {folders} kept: its operation still needs recovery attention or is still open.<br>2 · {folders} kept: their operation still needs recovery attention or is still open.<br>1 000 000 · {folders} kept: their operation still needs recovery attention or is still open. | 1 · {folders} conservé : opération ouverte ou récupération nécessaire.<br>2 · {folders} conservés : opération ouverte ou récupération nécessaire.<br>1 000 000 · {folders} conservés : opération ouverte ou récupération nécessaire. |
| 3636 | They go to the Windows Recycle Bin, where you can restore them until it is emptied. | Vous pourrez les restaurer depuis la Corbeille Windows tant qu’elle n’est pas vidée. |
| 3637 | Clear {folders} of interrupted-stage copies? | Retirer les copies interrompues de {folders} ? |
| 3638 | Moves copies to the Recycle Bin | Déplace les copies vers la corbeille |
| 3639 | The incomplete copies of {folders} ({files}, {size}) go to the Windows Recycle Bin. | Les copies incomplètes de {folders} ({files}, {size}) vont dans la Corbeille Windows. |
| 3640 | In the Windows Recycle Bin | Dans la Corbeille Windows |
| 3641 | the copies of operations that still need recovery | les copies des opérations à récupérer |
| 3642 | Check every planned file is exactly as it was in the preview; stop and remove nothing if one changed. | Comparer chaque fichier à l’aperçu. Au moindre changement, arrêter sans rien retirer. |
| 3643 | Move each planned folder to the Windows Recycle Bin. | Déplacer chaque dossier prévu vers la Corbeille Windows. |
| 3644 | Record the cleanup in Activity. | Consigner le nettoyage dans Activité. |
| 3645 | Restore them from the Windows Recycle Bin until it is emptied. | Restaurer depuis la Corbeille Windows avant son vidage. |
| 3646 | Preview what would be cleared first. | Vérifiez d’abord l’aperçu des copies à retirer. |
| 3647 | Review what goes, then clear the copies. | Vérifiez puis retirez les copies. |
| 3648 | Cleanup cancelled. The folders already cleared stay in the Recycle Bin. | Nettoyage annulé. Les dossiers déjà retirés restent dans la corbeille. |
| 3657 | Decide the files again in Review instead; a fresh decision is needed before any write. | Réexaminez les fichiers dans Vérification. Toute écriture exige une nouvelle décision. |
| 3658 | BeatNeat can prove what happened to this entry: record it. No file is changed. | BeatNeat peut établir ce qui s’est passé. Enregistrez le résultat sans modifier de fichier. |
| 3659 | Record that you checked these files and they are as you expect. Only the journal changes; Undo puts the entry back. | Confirmez la vérification et l’état attendu des fichiers. Seul le journal change. « Annuler la modification » rétablit l’entrée. |
| 3660 | Put this entry back in the recovery list. No file changes. | Remettre cette entrée dans la liste de récupération sans modifier les fichiers. |
| 3661 | This entry cannot be settled from its records. | Les données ne suffisent pas à résoudre cette entrée. |
| 3662 | Check this entry before marking it resolved. | Vérifiez l’entrée avant de la marquer comme résolue. |
| 3663 | This entry has no recovery decision to undo. | Aucune décision à annuler pour cette entrée. |
| 3664 | Marked as resolved. Undo puts it back in the recovery list. | Marquée comme résolue. « Annuler la modification » remet l’entrée dans la liste de récupération. |
| 3665 | If these files are as you expect, mark the entry as resolved. No file changes. | Si les fichiers sont conformes, marquez l’entrée comme résolue. Aucun fichier ne change. |
| 3670 | Full file backup (the default) keeps the originals for Undo. Remove older backups to free space in the recovery folder. Library files are never touched, and nothing is removed until you confirm the preview. | La sauvegarde complète par défaut garde les originaux pour pouvoir utiliser « Annuler la modification ». Retirez les anciennes sauvegardes pour libérer de l’espace dans le dossier de récupération. Les fichiers de la bibliothèque restent intacts. Rien n’est retiré avant confirmation de l’aperçu. |
| 3671 | On a network share the Windows Recycle Bin cannot take them, so they are removed from the recovery folder. The NAS may keep them in its own recycle bin until it is emptied, so the space may not come back until then. | Sur un partage réseau, la Corbeille Windows ne peut pas les recevoir. Ils sont retirés du dossier de récupération. Le NAS peut les garder dans sa corbeille. L’espace ne sera alors libéré qu’en la vidant. |
| 3672 | They go to the Windows Recycle Bin, where you can restore them until it is emptied. | Vous pourrez les restaurer depuis la Corbeille Windows tant qu’elle n’est pas vidée. |
| 3673 | On a network share the Windows Recycle Bin cannot take them, so they are removed from the recovery folder. This share has a recycle bin folder ({folder}): while the NAS recycle bin is on, it keeps them until it is emptied, so the space may not come back until then. | Sur le réseau, la Corbeille Windows ne peut pas les recevoir. Ils sont retirés du dossier de récupération. Si la corbeille du NAS ({folder}) est active, elle les garde et l’espace ne sera libéré qu’en la vidant. |
| 3674 | They are removed from the recovery folder. | Ils sont retirés du dossier de récupération. |
| 3675 | Nothing to remove: no change older than {days} (before {cutoff}) has a backup this choice removes. | Rien à retirer : aucune sauvegarde correspondante pour les modifications de plus de {days} (avant le {cutoff}). |
| 3676 | Removes the backups of {changes} older than {days} (before {cutoff}): {files}, {size}. | Retire les sauvegardes de {changes} de plus de {days} (avant le {cutoff}) : {files}, {size}. |
| 3677 | Space that comes back: {size} once the Recycle Bin is emptied. | Espace récupéré après vidage de la corbeille : {size}. |
| 3678 | Space that comes back: up to {size}, once the NAS recycle bin is emptied if the share keeps one. | Espace récupéré : jusqu’à {size}, après vidage de la corbeille du NAS si elle existe. |
| 3679 | Space that comes back: {size}. | Espace récupéré : {size}. |
| 3680 | Undo is lost: {changes} can no longer be undone. | Annulation impossible pour {changes}. |
| 3681 | Undo is kept: these changes failed, were rolled back or were already undone; every change you can still undo keeps its backup. | « Annuler la modification » reste disponible. Ces modifications ont échoué ou ont déjà été annulées. Toute modification encore réversible garde sa sauvegarde. |
| 3682 | 1 · {changes} older than the cutoff remains for the next run (at most {limit} at a time); run Free recovery space again to continue.<br>2 · {changes} older than the cutoff remain for the next run (at most {limit} at a time); run Free recovery space again to continue.<br>1 000 000 · {changes} older than the cutoff remain for the next run (at most {limit} at a time); run Free recovery space again to continue. | 1 · Il reste {changes} avant la limite (maximum {limit} par passage). Relancez la libération d’espace.<br>2 · Il reste {changes} avant la limite (maximum {limit} par passage). Relancez la libération d’espace.<br>1 000 000 · Il reste {changes} avant la limite (maximum {limit} par passage). Relancez la libération d’espace. |
| 3683 | 1 · {count} backup stays, because a change that is not finished still needs it.<br>2 · {count} backups stay, because a change that is not finished still needs them.<br>1 000 000 · {count} backups stay, because a change that is not finished still needs them. | 1 · {count} sauvegarde reste nécessaire à une modification inachevée.<br>2 · {count} sauvegardes restent nécessaires aux modifications inachevées.<br>1 000 000 · {count} sauvegardes restent nécessaires aux modifications inachevées. |
| 3684 | 1 · {changes} older than the cutoff keeps its backup because Undo still needs it. Choose Also the Undo backups of older changes to remove it too.<br>2 · {changes} older than the cutoff keep their backups because Undo still needs them. Choose Also the Undo backups of older changes to remove them too.<br>1 000 000 · {changes} older than the cutoff keep their backups because Undo still needs them. Choose Also the Undo backups of older changes to remove them too. | 1 · {changes} antérieure à la limite garde sa sauvegarde pour pouvoir utiliser « Annuler la modification ». Incluez les sauvegardes d’annulation pour la retirer.<br>2 · {changes} antérieures à la limite gardent leurs sauvegardes pour pouvoir utiliser « Annuler la modification ». Incluez les sauvegardes d’annulation pour les retirer.<br>1 000 000 · {changes} antérieures à la limite gardent leurs sauvegardes pour pouvoir utiliser « Annuler la modification ». Incluez les sauvegardes d’annulation pour les retirer. |
| 3685 | {changes} can no longer be undone. | Impossible d’annuler : {changes}. |
| 3686 | Every change you can still undo keeps its backup. | Toute modification réversible garde sa sauvegarde. |
| 3687 | removal from the network recovery folder | retrait du dossier de récupération réseau |
| 3688 | Free {size} of recovery space? | Libérer {size} d’espace de récupération ? |
| 3689 | Moves backups to the Recycle Bin | Déplace les sauvegardes vers la corbeille |
| 3690 | Removes backups | Retire les sauvegardes |
| 3691 | The backups of {changes} older than {days} ({files}, {size}) go to {where}. {undo} | Sauvegardes de {changes} de plus de {days} ({files}, {size}) : {where}. {undo} |
| 3692 | In the Windows Recycle Bin | Dans la Corbeille Windows |
| 3693 | Removed from the recovery folder | Retirées du dossier de récupération |
| 3694 | No longer possible | Plus possible |
| 3695 | Check every planned backup file is exactly as it was in the preview; stop and remove nothing if one changed. | Comparer chaque sauvegarde à l’aperçu. Au moindre changement, arrêter sans rien retirer. |
| 3696 | Move the planned backup folders to the Windows Recycle Bin together. | Déplacer ensemble les dossiers prévus vers la Corbeille Windows. |
| 3697 | Remove the planned backup files and their emptied folders from the network recovery folder (the NAS may keep them in its own recycle bin). | Retirer les sauvegardes prévues et leurs dossiers vidés du partage réseau. Le NAS peut les garder dans sa corbeille. |
| 3698 | Measure the recovery folder again. | Mesurer à nouveau le dossier de récupération. |
| 3699 | Restore them from the Windows Recycle Bin until it is emptied. | Restaurer depuis la Corbeille Windows avant son vidage. |
| 3700 | Only the NAS recycle bin, if the share has one, can give them back. | Seule la corbeille du NAS, si elle existe, permet la restauration. |
| 3701 | Preview what would be removed first. | Vérifiez d’abord l’aperçu des retraits. |
| 3702 | Review what goes, then free the space. | Vérifiez les retraits puis libérez l’espace. |
| 3703 | Removed the backups of {changes} ({files}, {size}) {where}. | Sauvegardes de {changes} ({files}, {size}) retirées : {where}. |
| 3704 |  The NAS may keep them in its own recycle bin until it is emptied. |  Le NAS peut les garder dans sa corbeille jusqu’au vidage. |
| 3705 | 1 ·  {changes} older than the cutoff remains: preview again to continue.<br>2 ·  {changes} older than the cutoff remain: preview again to continue.<br>1 000 000 ·  {changes} older than the cutoff remain: preview again to continue. | 1 ·  Il reste {changes} avant la limite. Relancez l’aperçu.<br>2 ·  Il reste {changes} avant la limite. Relancez l’aperçu.<br>1 000 000 ·  Il reste {changes} avant la limite. Relancez l’aperçu. |
| 3706 | Nothing was removed: {detail} Preview again. | Aucun retrait : {detail} Relancez l’aperçu. |

### Autres avertissements et confirmations (846)

#### Accueil

| Nº | Anglais | Traduction proposée |
| ---: | --- | --- |
| 400 | The last verified backup ({amount}) finished {age}. Home asks for one every {interval}. | La dernière sauvegarde vérifiée ({amount}) s’est terminée {age}. L’accueil en demande une tous les {interval}. |
| 401 | Database backup is overdue | Sauvegarde de la base en retard |
| 402 | A confirmation follows. | Une confirmation suivra. |
| 403 | Continue needs a new confirmation of what is left: open it in Activity. | Pour reprendre, vous devez confirmer à nouveau les tâches restantes. Ouvrez Activité. |
| 404 | Your changes appear here. Undo needs the saved backup. | Vos modifications apparaissent ici. Gardez la sauvegarde pour les annuler. |
| 405 | measured overnight; nothing is written until you preview and confirm | mesure de nuit. Aucune écriture avant aperçu et confirmation |
| 406 | {percent}% of its limit is in use ({detail}). | {percent} % de la limite sont utilisés ({detail}). |
| 407 | The recovery folder is near its limit | Le dossier de récupération approche de sa limite |
| 408 | This window can only read, because another window or the background server is writing. It can't save decisions or apply changes. | Cette fenêtre peut seulement lire, car une autre fenêtre ou le serveur en arrière-plan est en train d’écrire. Elle ne peut ni enregistrer de décisions ni appliquer de modifications. |
| 409 | Check the reconnected drive and settle the interrupted file change. | Vérifier le lecteur reconnecté et résoudre la modification interrompue du fichier. |
| 410 | Review the matching album pictures before moving them to recovery. | Vérifiez les images d’album correspondantes avant de les déplacer vers la récupération. |
| 411 | Compare the folder now with the earlier file and choose what to keep. | Comparer le dossier actuel à l’ancien fichier et choisir ce qu’il faut conserver. |
| 412 | Preview names shortened at word breaks. With “Apply approved changes immediately (no confirmation window)” on, routine renames run without asking again. Undo requires a kept backup. | Aperçu des noms raccourcis entre les mots. Si « Appliquer immédiatement les modifications approuvées (sans fenêtre de confirmation) » est activé, les renommages courants se font sans autre question. Pour les annuler, conservez la sauvegarde. |
| 413 | Every file's backup and result were verified before it counted. | La sauvegarde et le résultat de chaque fichier ont été vérifiés avant le décompte. |
| 1580 | BeatNeat checks unfinished{since} · {checks}. Restart BeatNeat to try again. | Vérifications de BeatNeat inachevées{since} · {checks}. Redémarrez BeatNeat pour réessayer. |
| 1581 | Server checks unfinished{since} · {checks}. Restart the server to try again. | Vérifications du serveur inachevées{since} · {checks}. Redémarrez le serveur pour réessayer. |
| 2110 | Undoing a tag edit | Annulation d’une modification des tags |
| 2111 | Tag edit undone | Modification des tags annulée |
| 2112 | Repairing garbled letters | Correction des caractères illisibles |
| 2113 | Garbled letters repaired | Caractères illisibles corrigés |
| 2114 | Checking disc titles, sort names, artist lists and conductors | Contrôle des titres de disque, noms de tri, listes d’artistes et chefs d’orchestre |
| 2115 | Disc titles, sort names, artist lists and conductors preview | Aperçu des titres de disque, noms de tri, listes d’artistes et chefs d’orchestre |
| 2116 | Filling disc titles, sort names, artist lists and conductors | Ajout des titres de disque, noms de tri, listes d’artistes et chefs d’orchestre |
| 2117 | Disc titles, sort names, artist lists and conductors filled | Titres de disque, noms de tri, listes d’artistes et chefs d’orchestre ajoutés |
| 2118 | Songs | Morceaux |

#### Vérification

| Nº | Anglais | Traduction proposée |
| ---: | --- | --- |
| 414 | Tags change in 1 file. Each file is backed up and verified first, and Activity can undo the change. | Les tags d’un fichier vont changer. BeatNeat sauvegarde et vérifie d’abord le fichier. Vous pourrez annuler la modification dans Activité. |
| 415 | Back up the file under {folder} and verify the copy. | Sauvegarder le fichier dans {folder} et vérifier la copie. |
| 416 | Undo restores every file of the batch from its verified backup, in reverse order. | L’annulation restaure les fichiers du lot dans l’ordre inverse à partir de leurs sauvegardes vérifiées. |
| 417 | Undo is available for the whole batch. | Vous pouvez annuler tout le lot. |
| 418 | Check the file is exactly as it was when you approved it. | Vérifier que le fichier est resté identique depuis votre approbation. |
| 419 | Keep the verified backups and record the change in Activity so Undo can restore it. | Garder les sauvegardes vérifiées et consigner la modification dans Activité pour pouvoir l’annuler. |
| 420 | Put the verified copy in place without replacing any other file; for a rename or a move, retire the old path only after the new one is verified. | Mettre la copie vérifiée en place sans écraser d’autre fichier. En cas de changement de nom ou de dossier, ne retirer l’ancien chemin qu’après avoir vérifié le nouveau. |
| 421 | Each file is backed up and verified first, and Activity can undo the whole batch. | Chaque fichier est d’abord sauvegardé et sa sauvegarde vérifiée. Vous pouvez annuler tout le lot dans Activité. |
| 422 | Each file is backed up and verified first, and Activity can undo the change. | Une sauvegarde est d’abord créée et vérifiée. Vous pouvez annuler la modification dans Activité. |
| 423 | Activity can restore the exact originals. | Vous pouvez restaurer les originaux à l’identique dans Activité. |
| 424 | Changes applied in {elapsed} s · verified backup: {path} · Undo available | Modifications appliquées en {elapsed} s · sauvegarde vérifiée : {path} · annulation possible |
| 425 | Undo restores the exact backup and the original path. | L’annulation restaure la copie exacte à son emplacement d’origine. |
| 426 | Write only the listed tag and path changes into a staged copy and verify it. | Appliquer uniquement les modifications de tags et de chemin indiquées à une copie de travail et vérifier cette copie. |
| 427 | Unchanged: {items}. | Sans changement : {items}. |
| 428 | Approved · Apply in the bar below lists every change in one confirmation before writing. | Proposition approuvée · Cliquez sur « Appliquer » dans la barre du bas pour vérifier et confirmer les changements avant l’écriture. |
| 429 | Decision required · Approve or Keep as is; neither writes the file. | Choisissez « Approuver » ou « Garder tel quel ». Le fichier reste intact dans les deux cas. |
| 430 | Embedded image is not decodable | L’image intégrée est illisible |
| 431 | Choose a current persisted candidate for one file. Multi-row approval uses each file's top-ranked proposal. | Choisissez une proposition enregistrée pour un fichier. Si vous approuvez plusieurs lignes, le premier choix de chaque fichier est retenu. |
| 432 | Requires an explicit full-resolution preview and configured verified backup directory. | Nécessite la consultation de l’aperçu en pleine résolution et un dossier de sauvegarde vérifié et configuré. |
| 433 | {dimensions} · Current artwork kept; proposed cover excluded | {dimensions} · Pochette actuelle conservée, proposition exclue |
| 434 | Use a JPEG or PNG file (local or on a network share) as this proposal's cover. It is validated like a provider image; Embed refuses it if the file changes. | Utilise un fichier JPEG ou PNG local ou partagé sur le réseau. Il est vérifié comme une image de fournisseur. Toute modification empêche son intégration. |
| 435 | {dimensions} · Approved; included with Apply | {dimensions} · Approuvée, sera intégrée lors de l’application |
| 436 | Exclude the selected proposed cover from Embed and Approve &amp; Apply while keeping the metadata proposal available. | Exclut la pochette proposée de l’intégration et de l’action « Approuver et appliquer ». La proposition de métadonnées reste disponible. |
| 437 | {dimensions} · Selected; approve to include with Apply | {dimensions} · Sélectionnée, à approuver pour l’intégrer lors de l’application |
| 438 | Nothing will be replaced | Aucun remplacement prévu |
| 439 | Embedded art could not be read | Lecture de la pochette intégrée impossible |
| 440 | Pick a cover (the gallery's selection is filled in), preview the files it is written to and the decoded image, confirm, write and Undo. Tags and names stay. | Choisissez une pochette. La sélection de la galerie est préremplie. Vérifiez les fichiers et l’image décodée avant de confirmer l’écriture. Vous pouvez l’annuler. Les tags et noms restent intacts. |
| 441 | "{album}" keeps its folder: a song of it can't move, and the album stays together. | « {album} » garde son dossier. Un morceau ne peut pas être déplacé et les morceaux de l’album restent ensemble. |
| 442 | The renamed file changed before BeatNeat recorded it. | Le fichier renommé a changé avant que BeatNeat ne l’enregistre. |
| 443 | "{album}" has {count} songs. BeatNeat renames up to {total} at a time, so its folder keeps its name. | « {album} » contient {count} morceaux. BeatNeat en renomme au maximum {total} à la fois. Le dossier garde donc son nom. |
| 444 | Another album is called "{album}", so the year and genre are left out. | Un autre album s’appelle « {album} ». L’année et le genre sont donc omis. |
| 445 | Another album is called "{album}", so the genre is left out. | Un autre album s’appelle « {album} ». Le genre est donc omis. |
| 446 | Another album is called "{album}", so the year is left out. | Un autre album s’appelle « {album} ». L’année est donc omise. |
| 447 | 1 · "{album}" keeps its folder: {n} song of another album is in it too. Select it as well.<br>2 · "{album}" keeps its folder: {n} songs of another album are in it too. Select them as well.<br>1 000 000 · "{album}" keeps its folder: {n} songs of another album are in it too. Select them as well. | 1 · « {album} » garde son dossier. Il contient aussi {n} morceau d’un autre album. Sélectionnez-le également.<br>2 · « {album} » garde son dossier. Il contient aussi {n} morceaux d’un autre album. Sélectionnez-les également.<br>1 000 000 · « {album} » garde son dossier. Il contient aussi {n} morceaux d’un autre album. Sélectionnez-les également. |
| 448 | "{album}" keeps its folder: {count} of its {total} songs are selected. Select all of them to give the folder its new name. | « {album} » garde son dossier. Morceaux sélectionnés : {count} sur {total}. Sélectionnez-les tous pour renommer le dossier. |
| 449 | The rename failed, and the files moved so far are back in their places. The renamed file changed before BeatNeat recorded it. | Le renommage a échoué. Les fichiers déjà déplacés sont revenus à leur place. Le fichier renommé a changé avant que BeatNeat ne l’enregistre. |
| 450 | "{album}" stays in {count} folders because the years differ. | « {album} » reste dans {count} dossiers car les années diffèrent. |
| 451 | 1 · {n} other file stays in the old folder "{folder}": {names}.<br>2 · {n} other files stay in the old folder "{folder}": {names}.<br>1 000 000 · {n} other files stay in the old folder "{folder}": {names}. | 1 · {n} autre fichier reste dans l’ancien dossier « {folder} » : {names}.<br>2 · {n} autres fichiers restent dans l’ancien dossier « {folder} » : {names}.<br>1 000 000 · {n} autres fichiers restent dans l’ancien dossier « {folder} » : {names}. |
| 452 | These {count} songs have so many long names, lyrics files or playlist lines that one Rename can't record them all. Nothing was renamed. Select fewer songs and rename them in two or more steps. | Ces {count} morceaux ont trop de noms longs, de fichiers de paroles ou de lignes de liste de lecture pour que BeatNeat puisse tout consigner en une seule fois. Rien n’a été renommé. Sélectionnez moins de morceaux et renommez-les en plusieurs étapes. |
| 453 | 1 · "{album}" keeps its folder: {n} file in it isn't in the Library yet. Scan it, then rename the whole album.<br>2 · "{album}" keeps its folder: {n} files in it aren't in the Library yet. Scan them, then rename the whole album.<br>1 000 000 · "{album}" keeps its folder: {n} files in it aren't in the Library yet. Scan them, then rename the whole album. | 1 · « {album} » garde son dossier. Il contient {n} fichier qui manque encore dans la bibliothèque. Analysez-le, puis renommez l’album entier.<br>2 · « {album} » garde son dossier. Il contient {n} fichiers qui manquent encore dans la bibliothèque. Analysez-les, puis renommez l’album entier.<br>1 000 000 · « {album} » garde son dossier. Il contient {n} fichiers qui manquent encore dans la bibliothèque. Analysez-les, puis renommez l’album entier. |
| 454 | "{album}" gets the year {year}: {count} of {total} songs say {stated&#95;year}. | Le dossier de « {album} » portera l’année {year}. Sur {total} morceaux, {count} indiquent {stated&#95;year}. |
| 455 | Preview again. | Affichez de nouveau l’aperçu. |
| 456 | The file changed or is in use. Preview the album again. | Le fichier a changé ou est en cours d’utilisation. Affichez de nouveau l’aperçu de l’album. |
| 457 | The file changed. Preview the album again. | Le fichier a changé. Affichez de nouveau l’aperçu de l’album. |
| 458 | The confirmed album members changed. Preview the album again. | Les morceaux confirmés de l’album ont changé. Affichez de nouveau l’aperçu de l’album. |
| 459 | The approval changed. Review it again. | L’approbation a changé. Vérifiez-la de nouveau. |
| 460 | Approved. {reason} | Approuvé. {reason} |
| 461 | This file sounds different from the one you approved. Listen to it and approve it again. | Ce fichier ne sonne pas comme celui que vous avez approuvé. Écoutez-le et approuvez-le de nouveau. |
| 462 | This file changed outside BeatNeat after you approved it, and its sound can't be compared. Listen to it and approve it again. | Ce fichier a été modifié en dehors de BeatNeat après votre approbation. La comparaison audio est impossible. Écoutez-le et approuvez-le de nouveau. |
| 463 | Check that the file is available and retry. | Vérifiez que le fichier est disponible et réessayez. |
| 464 | Bulk Apply needs at least two approved files that are still exactly as approved. {reason} | L’application par lot exige au moins deux fichiers approuvés qui n’ont pas changé depuis leur approbation. {reason} |
| 465 | {names} can't be read now. | Lecture désormais impossible : {names}. |
| 466 | {names} changed since the preview. | Modifications depuis l’aperçu : {names}. |
| 467 | 1 · {reason} Check {n} more before applying.<br>2 · {reason} Check {n} more before applying.<br>1 000 000 · {reason} Check {n} more before applying. | 1 · {reason} Vérifiez encore {n} enregistrement avant d’appliquer les modifications.<br>2 · {reason} Vérifiez encore {n} enregistrements avant d’appliquer les modifications.<br>1 000 000 · {reason} Vérifiez encore {n} enregistrements avant d’appliquer les modifications. |
| 468 | This file sounds different from the one this proposal describes. Listen to it before approving this proposal. | Ce fichier ne sonne pas comme celui que décrit cette proposition. Écoutez-le avant d’approuver cette proposition. |
| 469 | Another program has this file open. Close that program, then preview again. | Ce fichier est ouvert dans un autre programme. Fermez ce programme, puis affichez de nouveau l’aperçu. |
| 470 | Left out: {reason} | Écarté : {reason} |
| 471 | Left out: {name}: {reason}. It stays in Review. | Fichier écarté : {name} : {reason}. Il reste dans Vérification. |
| 472 | the confirmation does not match what this Apply would write now. | La confirmation ne correspond plus aux modifications prévues. |
| 473 | the confirmation does not match what this Bulk Apply would write now. | La confirmation ne correspond plus aux modifications prévues pour ce lot. |
| 474 | The file changed. The fingerprint tool (fpcalc) is missing. Set it up in Settings &gt; Identification and research &gt; Fingerprints, then preview again. | Le fichier a changé. L’outil d’empreintes audio (fpcalc) manque. Configurez-le dans Paramètres &gt; Identification et recherche &gt; Empreintes audio, puis affichez de nouveau l’aperçu. |
| 475 | The song moved. Review it again. | Le morceau a été déplacé. Vérifiez-le de nouveau. |
| 476 | Not recorded: {details} | Non enregistré : {details} |
| 477 | Nothing was written. {reason} | Rien n’a été écrit. {reason} |
| 478 | 1 · Only one approved file is left after {n} left out ({reason}); apply it on its own.<br>2 · Only one approved file is left after {n} left out ({reason}); apply it on its own.<br>1 000 000 · Only one approved file is left after {n} left out ({reason}); apply it on its own. | 1 · Après l’exclusion de {n} fichier, il ne reste qu’un fichier approuvé ({reason}). Appliquez les modifications à ce fichier seul.<br>2 · Après l’exclusion de {n} fichiers, il ne reste qu’un fichier approuvé ({reason}). Appliquez les modifications à ce fichier seul.<br>1 000 000 · Après l’exclusion de {n} fichiers, il ne reste qu’un fichier approuvé ({reason}). Appliquez les modifications à ce fichier seul. |
| 479 | This file holds a different recording than the one you approved. Scan it, then check it again. | Ce fichier contient un autre enregistrement que celui que vous avez approuvé. Analysez le fichier, puis vérifiez-le de nouveau. |
| 480 | The file changed outside BeatNeat after this proposal. Check the recording. | Le fichier a été modifié en dehors de BeatNeat après cette proposition. Vérifiez l’enregistrement. |
| 481 | The file changed outside BeatNeat after this proposal. Its length is unchanged. Check the recording. | Le fichier a été modifié en dehors de BeatNeat après cette proposition. Sa durée n’a pas changé. Vérifiez l’enregistrement. |
| 482 | The proposal changed. Review the song again. | La proposition a changé. Vérifiez de nouveau le morceau. |
| 483 | The write was refused before it started. {reason} | L’écriture a été refusée avant de commencer. {reason} |
| 484 | A reviewer rejected the release this track was approved for. Choose again in Review. | Un réviseur a rejeté la parution approuvée pour ce morceau. Refaites votre choix dans Vérification. |
| 485 | What would be written for {names} changed since the preview. | Le contenu à écrire a changé depuis l’aperçu pour les fichiers suivants : {names}. |
| 486 | Review the song again. | Vérifiez de nouveau le morceau. |
| 487 | {reason} Its length is unchanged. | {reason} Sa durée n’a pas changé. |
| 488 | Nothing was written: {said} {advice} | Aucune donnée n’a été écrite : {said} {advice} |
| 489 | The file changed outside BeatNeat and its sound can't be compared. Listen to it before approving this proposal. | Le fichier a été modifié en dehors de BeatNeat et la comparaison audio est impossible. Écoutez l’enregistrement avant d’approuver cette proposition. |
| 490 | The file changed and BeatNeat could not verify the recording you approved. Scan it, then check it again. | Le fichier a changé et BeatNeat n’a pas pu vérifier l’enregistrement que vous avez approuvé. Analysez le fichier, puis vérifiez-le de nouveau. |
| 491 | Apply the approved changes (asks first by default) | Appliquer les modifications approuvées (confirmation par défaut) |
| 492 | Requires one selected proposal, a saved containing library root, verified backup settings, and either the normal confirmation or the saved immediate-Apply preference. | Sélectionnez une proposition. Le dossier qui contient le fichier doit figurer dans la bibliothèque et les paramètres de sauvegarde doivent avoir été vérifiés. Confirmez la modification, sauf si vous avez choisi de l’appliquer immédiatement. |
| 493 | Approve the selected proposals and open the confirmation to write them now. | Approuver les propositions sélectionnées et ouvrir la confirmation de l’écriture immédiate. |
| 494 | records your decision; no file is written until you apply. | votre décision est enregistrée. Le fichier ne change que lorsque vous appliquez la modification. |
| 495 | one confirmation lists every change first | confirmation après vérification de la liste complète |
| 496 | Changes {items}. | Modifications prévues · {items}. |
| 497 | approve values research never offered (album, date, credits) for one selected track with a required evidence note; Apply writes them as usual. | approuver pour un seul morceau des valeurs absentes des résultats de recherche (album, date, crédits). Une justification est obligatoire. « Appliquer » inscrit ces valeurs comme d’habitude. |
| 498 | Media writes are disabled in Safe Mode | Le mode sans échec empêche toute modification des fichiers musicaux. |
| 499 | No changes selected. | Aucune modification sélectionnée. |
| 500 | Apply not started · first approve this proposal or keep it unresolved | Aucune modification appliquée · Approuvez d’abord cette proposition ou laissez-la en attente. |
| 501 | the audio changed: another recording or another file | l’audio a changé, autre enregistrement ou autre fichier |
| 502 | the written values are gone (an Undo or a later write) | les valeurs écrites ont disparu après une annulation ou une autre écriture |
| 503 | Never write the track automatically. | Ne jamais modifier ce morceau automatiquement. |
| 504 | The current tags are right: close the Review row; Full Auto leaves the track. | Les tags actuels sont corrects. La ligne de Vérification se ferme. Le mode automatique laisse le morceau intact. |
| 505 | A stale decision no longer decides the track. Full Auto follows Settings &gt; Automation &gt; Full Auto &gt; Advanced &gt; Stale decisions. Revoke it or record a new one. | Une décision obsolète ne s’applique plus au morceau. Le mode automatique suit le réglage dans Paramètres &gt; Automatisation &gt; Mode automatique &gt; Avancé &gt; Décisions obsolètes. Révoquez la décision ou enregistrez-en une autre. |
| 506 | Record a decision that stays for the selected track or tracks: it is kept when BeatNeat researches or renames them again, and Full Auto follows it first. Nothing is written to the files. | Enregistre une décision durable pour la sélection : elle est conservée quand BeatNeat relance la recherche ou renomme les morceaux, et le mode automatique la suit en premier. Rien n’est écrit dans les fichiers. |
| 507 | Never propose or approve automatically the candidate's MusicBrainz release (one row: the chosen candidate; several: each row's proposal). | Ne jamais proposer ni approuver automatiquement cette édition de MusicBrainz. Sur une ligne, le choix sélectionné s’applique. Sur plusieurs, la proposition de chaque ligne s’applique. |
| 508 | Withdraw one of this track's open decisions, with a reason. The Review row and any approval it made stay as they are. | Retire une décision en cours pour ce morceau avec un motif. La ligne de Vérification et l’éventuelle approbation restent inchangées. |
| 509 | the tags the reviewer kept changed | les tags conservés ont changé |
| 510 | Your own values for one selected track become its approval, now and later. | Vos valeurs pour un morceau sélectionné valent approbation maintenant et à l’avenir. |
| 511 | Check before approving | Vérifier avant d’approuver |
| 512 | Listen before approving | Écouter avant d’approuver |
| 513 | You approved these values. They are written exactly as recorded when you apply. | Vous avez approuvé ces valeurs. Elles seront écrites telles qu’enregistrées lors de l’application. |
| 514 | You approved this proposal. It is written when you apply. | Vous avez approuvé cette proposition. Elle sera écrite lors de l’application. |
| 515 | The act's album came out before its single; choose which counts. | L’album de l’artiste est sorti avant son single. Choisissez la parution à retenir. |
| 516 | The album is dated years before the song's own single, so its date is probably wrong. | La date indiquée pour l’album précède de plusieurs années la sortie du morceau en single. Elle est donc probablement erronée. |
| 517 | Copies you approved with the file's fingerprint name different songs or albums. | Les copies que vous avez approuvées et qui portent l’empreinte de ce fichier indiquent des morceaux ou des albums différents. |
| 518 | Research found nothing to confirm these values; they are the values written to a copy you approved. | La recherche n’a pas pu confirmer ces valeurs. Ce sont celles qui ont été écrites dans une copie que vous avez approuvée. |
| 519 | Copies you approved with the same fingerprint disagree, or one sits on a compilation. | Les copies de même empreinte que vous avez approuvées se contredisent ou l’une d’elles figure sur une compilation. |
| 520 | Copies you approved chose another release than research; both are offered. | Les copies que vous avez approuvées indiquent une autre parution que celle retenue par la recherche. Les deux sont proposées. |
| 521 | The recording was released by the singer's band; the band is credited. | Le groupe de l’interprète a publié cet enregistrement, qui lui est attribué. |
| 522 | The song is a bonus track on only some first-year editions of the album. | Le morceau ne figure en bonus que sur certaines éditions parues l’année de sortie de l’album. |
| 523 | This proposal was built from MusicBrainz's release history for an album rule. | Une règle de choix d’album a utilisé l’historique des parutions de MusicBrainz pour établir cette proposition. |
| 524 | The catalog's album is dated years before every studio album with this recording. | Le catalogue date l’album de plusieurs années avant tous les albums studio contenant cet enregistrement. |
| 525 | This new recording was first released on the act's own collection. | Ce nouvel enregistrement est paru pour la première fois sur une compilation propre à l’artiste. |
| 526 | Research found no original album, only this compilation. | La recherche n’a trouvé aucun album d’origine, seulement cette compilation. |
| 527 | The act's albums of two countries cannot be ordered by date. | Les dates ne permettent pas de déterminer dans quel ordre sont sortis les albums de l’artiste dans les deux pays. |
| 528 | The act's debut LP is titled like a best-of collection. | Le titre du premier 33 tours de l’artiste évoque une compilation de ses plus grands succès. |
| 529 | The act's debut LP collects its earlier singles. | Le premier 33 tours de l’artiste rassemble ses singles précédents. |
| 530 | A Discogs album master of the act may carry the song later. | D’après la fiche principale d’un album de l’artiste sur Discogs, le morceau pourrait figurer sur un album paru plus tard. |
| 531 | Only Discogs knows this release; MusicBrainz has none of the song as early. | Seul Discogs répertorie cette parution. MusicBrainz n’en indique aucune d’aussi ancienne pour ce morceau. |
| 532 | Discogs lists several singles of the song in its first year; the earliest leads. | Discogs répertorie plusieurs singles du morceau pour l’année de sa sortie. Le plus ancien est prioritaire. |
| 533 | This album belongs to the duet's other singer, not the credited primary artist. | Cet album est celui de l’autre voix du duo et non de l’artiste principal indiqué. |
| 534 | The duet's primary artist has no album that carries it. | Le duo ne figure sur aucun album de l’artiste principal. |
| 535 | An earlier album of the act is not classified yet, so the original is unproven. | Un album antérieur de l’artiste n’est pas encore classé. L’album d’origine reste donc à confirmer. |
| 536 | An earlier album of the act carries the same song. | Le même morceau figure sur un album antérieur de l’artiste. |
| 537 | An earlier album of the act may be the original; nothing proves this one is. | Un album antérieur de l’artiste pourrait être l’album d’origine. Rien ne prouve que ce soit celui-ci. |
| 538 | The recording first appeared on a compilation before this album. | L’enregistrement a d’abord été publié sur une compilation, avant la sortie de cet album. |
| 539 | This edit's full take was first released as a B-side. | La prise complète dont est tirée cette version montée est d’abord parue en face B. |
| 540 | This edit was not released in the album's era; it may be another performance. | Cette version montée n’est pas sortie à l’époque de l’album. Il peut s’agir d’une autre interprétation. |
| 541 | The song's only original release is the edition or collection that added it. | La seule parution d’origine du morceau est l’édition ou la compilation à laquelle il a été ajouté. |
| 542 | Research's first choice was flagged, so this release moved up. | Le premier choix de la recherche a fait l’objet d’une alerte. Cette parution est donc remontée dans le classement. |
| 543 | Research's first choice was flagged; the earliest clean release leads instead. | Le premier choix de la recherche a fait l’objet d’une alerte. La parution la plus ancienne sans alerte passe en tête. |
| 544 | This take is only on the bonus disc of a hits collection. | Cette prise figure uniquement sur le disque bonus d’une compilation de succès. |
| 545 | The album collects the act's earlier recordings, so it is probably not the song's original album. | L’album rassemble des enregistrements antérieurs de l’artiste. Ce n’est donc probablement pas l’album d’origine du morceau. |
| 546 | This is a brand-new song first released on the act's hits collection. | Ce tout nouveau morceau est paru pour la première fois sur la compilation des succès de l’artiste. |
| 547 | Research's choice is a later hits, budget or reissue compilation. | La recherche a retenu une compilation ultérieure de succès, à petit prix ou en réédition. |
| 548 | The song is only a bonus or later-disc track of a much later album. | Le morceau figure uniquement en bonus ou sur l’un des disques suivants d’un album sorti bien plus tard. |
| 549 | A long version takes the release it first appeared on. | Une version longue est attribuée à la première parution sur laquelle elle figure. |
| 550 | The album came out much later than the song's first release. | L’album est sorti bien après la première parution du morceau. |
| 551 | The soundtrack is credited both to the artist and to Various Artists. | La bande originale est attribuée à la fois à l’artiste et à « Divers artistes ». |
| 552 | The song's only albums are later collections, remakes or bonus editions. | Le morceau figure uniquement sur des compilations, de nouvelles versions ou des éditions avec bonus parues plus tard. |
| 553 | This album is a part of the act's album of the same year. | Cet album fait partie d’un album de l’artiste sorti la même année. |
| 554 | The proposed album came out more than a year after the file's own release. | L’album proposé est sorti plus d’un an après la parution dont provient le fichier. |
| 555 | The edition is a volume of a reissue series. | Cette édition fait partie d’une série de rééditions. |
| 556 | No copy in your library confirms by fingerprint that this is the remix album's mix. | Aucune empreinte de copie dans votre bibliothèque ne confirme qu’il s’agit du mix de l’album de remixes. |
| 557 | An earlier automatic approval kept the file's old album instead of this proposal. | Une approbation automatique antérieure a conservé l’ancien album du fichier à la place de celui proposé ici. |
| 558 | An earlier automatic approval wrote the file's old compilation album instead of this proposal. | Une approbation automatique antérieure a inscrit l’ancienne compilation dans le fichier à la place de l’album proposé ici. |
| 559 | The duet's albums came out the same day. | Les albums contenant le duo sont sortis le même jour. |
| 560 | The single was collected on an album more than five years later. | Le single a été repris sur un album plus de cinq ans après sa sortie. |
| 561 | The single and the soundtrack cannot be ordered by date. | Les dates ne permettent pas de savoir si le single est sorti avant la bande originale. |
| 562 | The song may have debuted on the compilation the file comes from. | Le morceau a pu paraître pour la première fois sur la compilation dont provient le fichier. |
| 563 | No source shows the song on the album's original tracklist. | Aucune source ne mentionne le morceau dans la liste des pistes d’origine de l’album. |
| 564 | The release's tracklist gives this recording another song's title. | La liste des pistes de cette parution donne à cet enregistrement le titre d’un autre morceau. |
| 565 | Nothing dates the edition that ties the recording to this album. | Aucune date n’est connue pour l’édition qui relie cet enregistrement à l’album. |
| 566 | The single and a Various Artists compilation cannot be ordered by date. | Les dates ne permettent pas de savoir si le single est sorti avant la compilation de divers artistes. |
| 567 | The single and the act's hits collection cannot be ordered by date. | Les dates ne permettent pas de savoir si le single est sorti avant la compilation des succès de l’artiste. |
| 568 | A copy you approved sits on a Various Artists compilation, which proves no original; that copy needs another look. | Une copie que vous avez approuvée figure sur une compilation de divers artistes. Cela ne prouve pas qu’il s’agit de la première parution. Vérifiez à nouveau cette copie. |
| 569 | The soundtrack is credited to Various Artists; it counts as its lead act's album. | La bande originale est attribuée à « Divers artistes ». Elle compte comme un album de l’artiste principal. |
| 570 | The album's version has another length, so the exact version is unproven. | La durée de la version de l’album est différente. La version exacte reste donc à confirmer. |
| 571 | A catalog dates the album differently than MusicBrainz. | Un catalogue donne pour l’album une date différente de celle de MusicBrainz. |
| 572 | No catalog confirms the month or day of the original date. | Aucun catalogue ne confirme le mois ou le jour de la première parution. |
| 573 | This classical excerpt stays on its album only because a copy you approved sits on a Various Artists set; it waits until its original recording is matched. | Cet extrait de musique classique reste sur son album uniquement parce qu’une copie que vous avez approuvée figure sur une compilation de divers artistes. La décision reste en attente de l’identification de l’enregistrement d’origine. |
| 574 | The audio runs far longer than the file's header says; it may be damaged or several recordings joined. | Le son dure bien plus longtemps que ne l’indique l’en-tête du fichier. Le fichier peut être endommagé ou contenir plusieurs enregistrements à la suite. |
| 575 | The fingerprint's best match is another act's recording, not the one the tags name. | L’enregistrement qui correspond le mieux à l’empreinte acoustique est d’un autre artiste que celui indiqué dans les tags. |
| 576 | The proposed recording is not one the fingerprint names. | L’enregistrement proposé ne figure pas parmi les résultats de la recherche par empreinte acoustique. |
| 577 | The file name says “{file&#95;name}”, which disagrees with the fingerprint and the tags. | Le nom du fichier « {file&#95;name} » contredit l’empreinte acoustique et les tags. |
| 578 | The file name says something else, which disagrees with the fingerprint and the tags. | Le nom du fichier contredit l’empreinte acoustique et les tags. |
| 579 | The fingerprint's match has no MusicBrainz recording and is far from every copy of the song in your library. | Aucun enregistrement MusicBrainz ne correspond au résultat de la recherche par empreinte. Ce résultat diffère beaucoup de toutes les copies du morceau dans votre bibliothèque. |
| 580 | The file name says instrumental or a cappella, but the tags name the vocal song. | Le nom du fichier indique une version instrumentale ou a cappella, mais les tags désignent la version chantée. |
| 581 | The proposal looks like a much later remake of the song. | La proposition semble correspondre à une nouvelle version du morceau enregistrée bien plus tard. |
| 582 | The file comes from a live album, but the proposal is a studio release. | Le fichier provient d’un album en concert, mais la proposition correspond à une version studio. |
| 583 | The file name names another song; the tags and the folder decided. | Le nom du fichier indique un autre morceau. Les tags et le nom du dossier ont fait la différence. |
| 584 | The file name and the tags name different acts. | Le nom du fichier et les tags indiquent des artistes différents. |
| 585 | This mix is close to the album version; choose the album or the mix's own release. | Ce mix est proche de la version de l’album. Choisissez l’album ou la parution propre à ce mix. |
| 586 | The artist or title may differ. The fingerprint did not confirm this recording. | L’artiste ou le titre peut différer. L’empreinte acoustique n’a pas confirmé cet enregistrement. |
| 587 | The proposal is another version of the song than the file's own recording. | La version du morceau proposée diffère de celle du fichier. |
| 588 | The file comes from a remix album and runs longer than the proposed recording. | Le fichier provient d’un album de remixes et dure plus longtemps que l’enregistrement proposé. |
| 589 | The fingerprint and the length cannot tell the soundtrack original from its acoustic or live re-recording. | L’empreinte acoustique et la durée ne permettent pas de distinguer l’enregistrement de la bande originale d’un nouvel enregistrement acoustique ou en concert. |
| 590 | This is a stereo copy of a song first released before stereo, so it is probably a re-recording. | Cette copie stéréo d’un morceau paru avant l’arrivée de la stéréo est probablement un nouvel enregistrement. |
| 591 | The names embedded by a tagging program differ from the file and folder names. | Les noms inscrits par un logiciel de gestion des tags diffèrent des noms du fichier et du dossier. |
| 592 | The file could not be fingerprinted, so it was researched from its tags alone. | Impossible de calculer l’empreinte acoustique du fichier. La recherche s’est donc appuyée uniquement sur les tags. |
| 593 | The proposal credits the song's composer as its performer. | La proposition attribue l’interprétation du morceau à la personne qui l’a composé. |
| 594 | The artist tag names the song's composer; the fingerprint's recording names the performer. | Le tag de l’artiste indique qui a composé le morceau. L’enregistrement trouvé par empreinte acoustique indique qui l’interprète. |
| 595 | The file is tagged as the band, but the song is a solo single of one of its members. | Les tags du fichier indiquent le groupe, mais le morceau est un single sorti en solo par un de ses membres. |
| 596 | The soundtrack's credit may name one act or several. | La bande originale pourrait être attribuée à un ou plusieurs artistes. |
| 597 | Nothing tells whether this is a film soundtrack or a stage cast album. | Rien ne permet de savoir s’il s’agit de la bande originale d’un film ou d’un album enregistré par la troupe d’un spectacle. |
| 598 | MusicBrainz changed this recording after the track was matched. Check the new values before you approve them. | MusicBrainz a modifié cet enregistrement après l’identification du morceau. Vérifiez les nouvelles valeurs avant de les approuver. |
| 1585 | 1 · {n} damaged source is skipped and stays in Review &gt; Damaged sources for manual review.<br>2 · {n} damaged sources are skipped and stay in Review &gt; Damaged sources for manual review.<br>1 000 000 · {n} damaged sources are skipped and stay in Review &gt; Damaged sources for manual review. | 1 · {n} source endommagée est ignorée et reste dans Vérification &gt; Sources endommagées pour vérification manuelle.<br>2 · {n} sources endommagées sont ignorées et restent dans Vérification &gt; Sources endommagées pour vérification manuelle.<br>1 000 000 · {n} sources endommagées sont ignorées et restent dans Vérification &gt; Sources endommagées pour vérification manuelle. |
| 1586 | 1 · {n} proposal has a different date. Approval uses the file's date.<br>2 · {n} proposals have a different date. Approval uses the file's date.<br>1 000 000 · {n} proposals have a different date. Approval uses the file's date. | 1 · {n} proposition indique une autre date. L’approbation conserve la date du fichier.<br>2 · {n} propositions indiquent une autre date. L’approbation conserve la date de chaque fichier.<br>1 000 000 · {n} propositions indiquent une autre date. L’approbation conserve la date de chaque fichier. |
| 1587 | This records decisions only. It does not write any MP3 file. | Seules vos décisions sont enregistrées. Rien n’est écrit dans les fichiers MP3. |
| 1588 | 1 · {n} proposal has a different date. Approval uses the proposed date.<br>2 · {n} proposals have a different date. Approval uses the proposed date.<br>1 000 000 · {n} proposals have a different date. Approval uses the proposed date. | 1 · {n} proposition indique une autre date. L’approbation utilise la date proposée.<br>2 · {n} propositions indiquent une autre date. L’approbation utilise la date de chaque proposition.<br>1 000 000 · {n} propositions indiquent une autre date. L’approbation utilise la date de chaque proposition. |
| 1589 | 1 · Approve {n} current metadata proposal?<br>2 · Approve {n} current metadata proposals?<br>1 000 000 · Approve {n} current metadata proposals? | 1 · Approuver {n} proposition actuelle de métadonnées ?<br>2 · Approuver {n} propositions actuelles de métadonnées ?<br>1 000 000 · Approuver {n} propositions actuelles de métadonnées ? |
| 1590 | 1 · {n} proposal from an unrecognized source left for individual review<br>2 · {n} proposals from an unrecognized source left for individual review<br>1 000 000 · {n} proposals from an unrecognized source left for individual review | 1 · {n} proposition d’une source non reconnue reste à vérifier séparément<br>2 · {n} propositions d’une source non reconnue restent à vérifier séparément<br>1 000 000 · {n} propositions d’une source non reconnue restent à vérifier séparément |
| 1591 | Every proposed change is kept back. This confirms the file as it is. It leaves Review as Up to date, and research waits until it changes. Nothing is written. | Toutes les modifications proposées sont écartées. Vous confirmez le fichier tel quel. Il quitte la page Vérification avec le statut « À jour ». La recherche attend que le fichier change. Rien n’est écrit. |
| 1592 | Nothing needs to change. This confirms the file as it is. It leaves Review as Up to date, and research waits until it changes. Nothing is written. | Aucune modification nécessaire. Vous confirmez le fichier tel quel. Il quitte la page Vérification avec le statut « À jour ». La recherche attend que le fichier change. Rien n’est écrit. |
| 1593 | The selected songs need no changes. Each confirmed song leaves Review as Up to date. Research waits until it changes. If something now needs changing, Review names the song it left out. | Les morceaux sélectionnés ne nécessitent aucune modification. Chaque morceau confirmé quitte la page Vérification avec le statut « À jour ». La recherche attend qu’il change. Si une modification s’impose entre-temps, la page Vérification indique le morceau écarté. |
| 1594 | Approve the {n} selected proposals (A). Approval writes nothing; a damaged source is approved on its own. | Approuver les {n} propositions sélectionnées (A). L’approbation n’écrit rien. Chaque source endommagée doit être approuvée séparément. |
| 1595 | Keep the {n} selected files as they are{key}: their proposals leave Review and nothing is written. | Garder les {n} fichiers sélectionnés tels quels{key}. Les propositions quittent la page Vérification. Rien n’est écrit. |
| 1596 | Nothing to change · Approve as is confirms the file and takes it out of Review; nothing is written. A cover can still be chosen first. | Rien à modifier · « Approuver tel quel » confirme le fichier et le retire de la page Vérification. Rien n’est écrit. Vous pouvez encore choisir une pochette avant de confirmer. |
| 1597 | Check again first. An older version of the integrity check found a problem in this file, and it could not be checked again just now, so Apply leaves it as it is. Use Tools &gt; Audio files &gt; Integrity check, then apply it again. | À recontrôler d’abord. Une ancienne version du contrôle d’intégrité a détecté un problème dans ce fichier. Comme il n’a pas pu être recontrôlé à l’instant, l’application des modifications le laisse tel quel. Choisissez Outils &gt; Fichiers audio &gt; Contrôle d’intégrité, puis appliquez à nouveau les modifications. |
| 1598 | Damaged sources · {damaged} of the {selected} selected files are damaged sources. A multi-row approval skips them; approve a damaged source on its own. | Sources endommagées · Fichiers endommagés dans la sélection : {damaged} sur {selected}. Une approbation groupée les ignore. Approuvez chaque source endommagée séparément. |
| 1599 | Apply skipped: the file is damaged · nothing changed | Application ignorée : fichier endommagé · aucune modification |
| 1600 | Apply skipped: check again first · nothing changed | Application ignorée : à recontrôler d’abord · aucune modification |
| 1623 | By default, Full Auto uses its usual rules for the track. In Settings &gt; Automation &gt; Full Auto &gt; Advanced &gt; Stale decisions, you can also flag the track for attention or hold it for review. | Par défaut, le mode automatique applique ses règles habituelles au morceau. Dans Paramètres &gt; Automatisation &gt; Mode automatique &gt; Avancé &gt; Décisions obsolètes, vous pouvez aussi demander de signaler le morceau ou de le mettre en attente. |
| 1624 | Reconcile every track with an open decision (at most 500)? | Vérifier les décisions pour chaque morceau ayant une décision en cours (500 au maximum) ? |
| 1625 | Reconcile the {tracks} of the selected decisions? | Vérifier les décisions pour la sélection ({tracks}) ? |
| 1626 | A decision is recorded as stale if the audio or kept tags changed, research no longer offers the chosen release or the written values are gone. A candidate or values decision that still fits becomes the track's manual Review approval on its current research. No file is written. | Une décision devient obsolète si le son ou les tags conservés ont changé, si la recherche ne propose plus la parution choisie ou si les valeurs écrites ont disparu. Une décision encore valable sur une proposition ou des valeurs vaut approbation manuelle dans Vérification pour la recherche actuelle. Aucun fichier ne sera modifié. |
| 1682 | The edition is longer than 40 characters, so it is left out. | L’édition dépasse 40 caractères. Elle est donc omise. |
| 1684 | Two versions of this album share one folder. Give them different album titles to keep them apart. | Deux versions de cet album partagent un dossier. Donnez-leur des titres d’album différents pour les séparer. |
| 1687 | Another album is called "{album}", so the edition is left out. | Un autre album s’appelle « {album} ». L’édition est donc omise. |
| 1688 | Another album is called "{album}", so the release type is left out. | Un autre album s’appelle « {album} ». Le type de parution est donc omis. |
| 1689 | Some details are left out because another album is called "{album}". | Certains détails sont omis car un autre album s’appelle « {album} ». |
| 1704 | The release labels would make the path too long. | Les mentions de la parution rendraient le chemin trop long. |
| 1800 | Undo is possible. The originals are kept (about {size} on {drive}). | Vous pouvez annuler les modifications. Les originaux sont conservés (environ {size} sur {drive}). |
| 1802 | Disc title from approved MusicBrainz release {release}. | Titre du disque tiré de l’édition MusicBrainz approuvée {release}. |
| 1803 | 1 · Add {n} disc title from an approved MusicBrainz release.<br>2 · Add {n} disc titles from approved MusicBrainz releases.<br>1 000 000 · Add {n} disc titles from approved MusicBrainz releases. | 1 · Ajouter {n} titre de disque tiré d’une édition MusicBrainz approuvée.<br>2 · Ajouter {n} titres de disque tirés d’éditions MusicBrainz approuvées.<br>1 000 000 · Ajouter {n} titres de disque tirés d’éditions MusicBrainz approuvées. |
| 1804 | 1 · The disc title stays as it is in {n} file. See How this is done.<br>2 · Disc titles stay as they are in {n} files. See How this is done.<br>1 000 000 · Disc titles stay as they are in {n} files. See How this is done. | 1 · Le titre du disque reste inchangé dans {n} fichier. Voir « Déroulement ».<br>2 · Le titre du disque reste inchangé dans {n} fichiers. Voir « Déroulement ».<br>1 000 000 · Le titre du disque reste inchangé dans {n} fichiers. Voir « Déroulement ». |
| 1805 | The file may already have a disc title. BeatNeat leaves it alone. | Le fichier contient peut-être déjà un titre de disque. BeatNeat le laisse tel quel. |
| 1806 | The saved track list is incomplete. Research the song again to get the disc title. | La liste des pistes enregistrée est incomplète. Relancez la recherche sur ce morceau pour obtenir le titre du disque. |
| 1807 | Disc titles are not supported for this file format or tag version. | Les titres de disque ne sont pas pris en charge pour ce format de fichier ou cette version de tags. |
| 1808 | The title of disc {disc} isn't known, so it stays empty. | Le titre du disque {disc} est inconnu. Le champ reste vide. |
| 1810 | No disc title added. The song or its position could not be matched to the approved release. | Aucun titre de disque ajouté. Impossible de faire correspondre le morceau ou sa position à l’édition approuvée. |
| 1811 | Full Auto can fill missing disc titles from approved MusicBrainz releases only when writing other tag changes. When the album or disc changes, the old disc title is cleared even if no new title is known. | Le mode automatique ne complète les titres de disque manquants à partir des éditions MusicBrainz approuvées que lors de l’enregistrement d’autres modifications des tags. Si l’album ou le disque change, l’ancien titre du disque est retiré même si le nouveau titre est inconnu. |
| 1812 | An older tag or several possible disc titles are kept. | Un ancien tag ou plusieurs titres de disque possibles sont conservés. |
| 1853 | Artist sort | Nom de tri de l’artiste |
| 1854 | Album artist sort | Nom de tri de l’artiste de l’album |
| 1855 | Sort names come from the approved MusicBrainz release. | Les noms de tri proviennent de la parution approuvée dans MusicBrainz. |
| 1856 | No sort names added. {reason} | Aucun nom de tri ajouté. {reason} |
| 1857 | Both names are already filled. | Les deux noms sont déjà renseignés. |
| 1858 | Sort names are not supported for this file. | Les noms de tri ne sont pas pris en charge pour ce fichier. |
| 1859 | Research this song first. | Effectuez d’abord une recherche pour ce morceau. |
| 1860 | The saved credits do not match a single artist for this song. | Les crédits enregistrés ne permettent pas d’identifier un artiste unique pour ce morceau. |
| 1861 | Songs with a skipped sort name · {count}. See the steps for details. | Morceaux avec au moins un nom de tri ignoré · {count}. Consultez les étapes pour plus de détails. |
| 1862 | Full Auto fills empty artist and album artist sort names from the approved MusicBrainz release only when the artist ID matches. If an artist changes, the old sort name is cleared even if no new one is known. | Le mode automatique ajoute les noms de tri manquants de l’artiste et de l’artiste de l’album à partir de la parution MusicBrainz approuvée, uniquement si l’identifiant de l’artiste correspond. Si l’artiste change, l’ancien nom de tri est retiré même si le nouveau est inconnu. |
| 1863 | No release was approved. | Aucune édition n’a été approuvée. |
| 1864 | Already filled. | Déjà renseigné. |
| 1865 | A joint credit has no single sort name. | Les artistes crédités ensemble n’ont pas de nom de tri unique. |
| 1866 | The name differs from the saved artist credit. | Le nom diffère de celui de l’artiste enregistré dans les crédits. |
| 1867 | This artist is credited under another name. | Cet artiste est crédité sous un autre nom. |
| 1868 | The artist IDs do not match one artist. | Les identifiants ne correspondent pas à un seul artiste. |
| 1869 | Needs research first. No saved artist ID. | Relancez la recherche. Aucun identifiant d’artiste enregistré. |
| 1870 | Needs research first. No matching artist ID. | Relancez la recherche. Aucun identifiant d’artiste ne correspond. |
| 1871 | Needs research first. No saved main name. | Relancez la recherche. Aucun nom principal enregistré. |
| 1872 | Needs research first. No usable sort name. | Relancez la recherche. Aucun nom de tri utilisable. |
| 1873 | The old Various Artists sort name is cleared. | L’ancien nom de tri « Various Artists » est effacé. |
| 1874 | MusicBrainz couldn't be reached. | Impossible de joindre MusicBrainz. |
| 1875 | An older tag or several possible sort names are kept. | Un ancien tag ou plusieurs noms de tri possibles sont conservés. |
| 1950 | Find and fix garbled letters in Review | Rechercher et corriger les caractères illisibles dans Vérification |
| 1951 | Fix garbled letters… | Corriger les caractères illisibles… |
| 1952 | Check up to 256 songs against saved research. Untick any change you want to leave out. | Comparer jusqu’à 256 morceaux avec les résultats enregistrés. Décochez les modifications à écarter. |
| 1953 | Fix garbled letters | Corriger les caractères illisibles |
| 1954 | The saved research for this song writes the name this way. | Les résultats de recherche enregistrés pour ce morceau donnent cette orthographe. |
| 1956 | Checking saved research… | Vérification des résultats de recherche enregistrés… |
| 1959 | Letters fixed. You can undo this change in Activity. | Caractères corrigés. Vous pouvez annuler cette modification dans Activité. |
| 1960 | No letters changed. | Aucun caractère modifié. |
| 1961 | Choose 1 to 256 current proposals and check the letters again. | Sélectionnez de 1 à 256 propositions actuelles et vérifiez de nouveau les caractères. |
| 1962 | The saved research proves no change to the letters in the unlocked fields. | Les résultats enregistrés ne confirment aucune erreur de caractères dans les champs déverrouillés. |
| 1964 | The saved research for each song spells the names this way. | Les résultats enregistrés pour chaque morceau confirment ces orthographes. |
| 1966 | Tick at least one change. | Cochez au moins une modification. |
| 1970 | Garbled letters | Caractères illisibles |
| 1971 | Saved research proves how to repair the letters in at least one unlocked field. | Les recherches enregistrées confirment la bonne orthographe dans au moins un champ déverrouillé. |
| 1972 | Checking saved research for garbled letters… | Vérification des caractères illisibles à partir des recherches enregistrées… |
| 1973 | Could not check for garbled letters. Reload Review to try again. | Impossible de vérifier les caractères illisibles. Rechargez la page Vérification pour réessayer. |
| 1974 | Garbled letters repaired | Caractères illisibles corrigés |
| 1975 | Garbled letter repair undone | Correction des caractères illisibles annulée |
| 1976 | Wait for Fix garbled letters to finish. | Attendez la fin de la correction des caractères illisibles. |
| 2122 | Separate artists | Artistes séparés |
| 2123 | From the approved MusicBrainz recording. | D’après l’enregistrement MusicBrainz approuvé. |
| 2124 | The separate artists belong to the previous credit. | Les artistes séparés correspondent au crédit précédent. |
| 2125 | The existing list of artists is kept. | La liste d’artistes existante est conservée. |
| 2126 | Already filled. | Déjà renseigné. |
| 2127 | Needs research first. The complete recording credit is missing. | Une recherche est nécessaire. Le crédit complet de l’enregistrement est absent. |
| 2128 | Separate artists are not supported for this file. | Ce fichier ne permet pas d’enregistrer les artistes séparément. |
| 2129 | The artist credit or IDs do not match the approved recording. | Le crédit ou les identifiants des artistes ne correspondent pas à l’enregistrement approuvé. |
| 2130 | Only collaborations need a separate list. | Seules les collaborations nécessitent une liste distincte. |
| 2131 | This file's tag version can't hold a list that servers read. Nothing was added. | La version des tags de ce fichier ne permet pas de stocker une liste que les serveurs peuvent lire. Rien n’a été ajouté. |
| 2132 | An older tag or several possible credits are kept. | Un ancien tag ou plusieurs crédits possibles sont conservés. |
| 2133 | Replace the previous credit's separate artists. | Les artistes séparés du crédit précédent sont remplacés. |
| 2134 | {main} is credited as {name}. | {main} figure au générique sous le nom de {name}. |
| 2135 | MusicBrainz artist IDs | Identifiants d’artiste MusicBrainz |
| 2136 | Separate artists · Lists changed {changed} · Left as they are {kept} | Artistes séparés · Listes modifiées {changed} · Inchangées {kept} |
| 2137 | When writing other tags, Full Auto can add the separate artists of an approved song credit. If the credit changes, a list matching the previous names and IDs can be replaced or removed. The original file is kept in either case. Other existing artist lists stay as they are. | Quand le mode automatique écrit d’autres tags, il peut ajouter séparément les artistes d’un crédit approuvé. Si le crédit change, il peut remplacer ou retirer une liste correspondant aux noms et identifiants précédents. Dans les deux cas, le fichier d’origine est conservé. Les autres listes d’artistes restent inchangées. |
| 2138 | With database history only, additions cannot be undone unless the original is kept for another change. | Avec le seul historique en base de données, les ajouts ne peuvent pas être annulés sauf si le fichier d’origine est conservé pour une autre modification. |
| 2139 | Separate artists stay as they are: {names} | Les artistes séparés restent inchangés : {names} |
| 2143 | The credit changed since your approval. | Le crédit a changé depuis votre approbation. |
| 2144 | The guest is in the title, by your setting. | Selon vos réglages, le nom de l’artiste invité figure dans le titre. |
| 2145 | The artist credit cannot be stored as a separate list. | Impossible d’enregistrer ces artistes dans une liste séparée. |
| 2146 | You kept the artist, so the list stays as it is. | Vous avez conservé l’artiste. La liste reste inchangée. |
| 2147 | MusicBrainz has no ID for one of the artists. | Il manque l’identifiant MusicBrainz de l’un des artistes. |
| 2148 | Another tag in the file also holds the artist. | Un autre tag du fichier contient aussi le nom de l’artiste. |
| 2149 | The old list was removed. This file's tag version can't hold a new one. | L’ancienne liste a été retirée. La version des tags de ce fichier ne permet pas d’en enregistrer une nouvelle. |
| 2160 | Conductor | Chef d’orchestre |
| 2161 | One conductor on the approved MusicBrainz recording. | MusicBrainz indique un seul chef d’orchestre pour l’enregistrement approuvé. |
| 2162 | Needs research first. No current performance credits for this recording. | Une recherche est nécessaire. Les crédits de cet enregistrement sont absents ou périmés. |
| 2163 | MusicBrainz lists no conductor for this recording. | MusicBrainz ne mentionne aucun chef d’orchestre pour cet enregistrement. |
| 2164 | The file already has a conductor. | Le fichier indique déjà le nom du chef d’orchestre. |
| 2165 | Check the recording and conductor credits in Review. | Vérifiez l’enregistrement et les crédits de direction dans Vérification. |
| 2166 | This file does not support a conductor tag. | Ce fichier ne prend pas en charge le tag du chef d’orchestre. |
| 2167 | Left out by Only songs I approved myself. | Exclu par le filtre « Uniquement les morceaux que j’ai approuvés moi-même ». |
| 2168 | Full Auto found the work, but not exactly this recording. | Le mode automatique a trouvé l’œuvre sans pouvoir confirmer qu’il s’agissait précisément de cet enregistrement. |
| 2169 | The audio fingerprint confirms the recording chosen by Full Auto. | L’empreinte audio confirme l’enregistrement choisi par le mode automatique. |
| 2170 | The position on the release confirms the recording chosen by Full Auto. | La position sur l’édition confirme l’enregistrement choisi par le mode automatique. |
| 2171 | No linked work. | Aucune œuvre associée. |
| 2172 | MusicBrainz recording | Enregistrement MusicBrainz |
| 2173 | Conductor · Added {changed} · Left as they are {kept} | Chef d’orchestre · Ajouts {changed} · Inchangés {kept} |
| 2180 | At least two conductors are credited on this recording. Check it in Review. | Au moins deux chefs d’orchestre sont crédités sur cet enregistrement. Consultez-le dans Vérification. |
| 2181 | The file already has a conductor in another field ({field}). | Le fichier indique déjà le chef d’orchestre dans un autre champ ({field}). |
| 2182 | This recording is a medley. Check the conductor in Review. | Cet enregistrement est un pot-pourri. Vérifiez le chef d’orchestre dans Vérification. |
| 2183 | The credit may cover only part of the recording. Check it in Review. | Le crédit ne concerne peut-être qu’une partie de l’enregistrement. Consultez-le dans Vérification. |
| 2184 | The conductor has a special role, such as guest or assistant. Check it in Review. | Le chef d’orchestre a un rôle particulier, par exemple de chef invité ou d’assistant. Consultez les crédits dans Vérification. |
| 2185 | At least two spellings in your library match this conductor. Choose one in Artist name spellings. | Votre bibliothèque contient au moins deux orthographes du nom de ce chef d’orchestre. Choisissez-en une dans « Orthographe des artistes ». |
| 2186 | This recording has at least two linked works. Check the conductor in Review. | Au moins deux œuvres sont liées à cet enregistrement. Vérifiez le chef d’orchestre dans Vérification. |
| 2200 | After this Undo, {songs} will stay in {folder} without {picture}. | Après l’annulation, le dossier {folder} se retrouvera sans {picture}. Cela concerne {songs}. |
| 2201 | The picture is still in {folder}. | L’image est toujours dans {folder}. |
| 2202 | MusicBrainz no longer has this recording. Check the song's identification in Review. | MusicBrainz ne répertorie plus cet enregistrement. Vérifiez l’identification du morceau dans Vérification. |
| 2203 | Songs whose recording is no longer at MusicBrainz: {n} | Morceaux dont l’enregistrement ne figure plus dans MusicBrainz : {n} |
| 2210 | MusicBrainz credits the same conductor more than once. Check the recording in Review. | MusicBrainz mentionne plusieurs fois le même chef d’orchestre. Contrôlez l’enregistrement dans Vérification. |
| 2211 | This approval specifies exact tag values. It cannot supply a conductor. | Cette approbation fixe les valeurs exactes des tags. Elle ne permet pas de déterminer qui a dirigé l’enregistrement. |
| 2233 | The picture goes back to {folder}. | L’image retourne dans {folder}. |
| 3532 | its original, at {path} | son original, à l’emplacement {path} |
| 3533 | made by Apply | créé lors de l’application |
| 3534 | 1 · {n} skipped proposal waits again<br>2 · {n} skipped proposals wait again<br>1 000 000 · {n} skipped proposals wait again | 1 · {n} proposition passée est de nouveau en attente<br>2 · {n} propositions passées sont de nouveau en attente<br>1 000 000 · {n} propositions passées sont de nouveau en attente |
| 4140 | Choose a song | Choisissez un morceau |
| 4141 | Here you see what would change, old beside new, and decide. | Comparez les anciennes et les nouvelles valeurs et décidez. |
| 4142 | Start with the first | Commencer par le premier |
| 4143 | Up and Down walk through the list | Parcourez la liste avec ↑ et ↓ |
| 4152 | Match confidence {score} | Confiance {score} |
| 4153 | becomes {title} | devient {title} |
| 4155 | Show all tags | Voir tous les tags |
| 4156 | Hide unchanged tags | Masquer les tags inchangés |
| 4157 | {n} unchanged | {n} sans changement |
| 4158 | Cover now | Pochette actuelle |
| 4159 | Compare large | Agrandir pour comparer |
| 4163 | in the file | dans le fichier |
| 4164 | Chosen file | Fichier choisi |
| 4166 | Chosen link | Lien choisi |
| 4250 | Which song has which cover | Quelle pochette pour quel titre ? |
| 4251 | See the covers | Voir les pochettes |
| 4252 | 1 · This album has {n} cover<br>2 · This album has {n} different covers<br>1 000 000 · This album has {n} different covers | 1 · Cet album a {n} pochette<br>2 · Cet album a {n} pochettes différentes<br>1 000 000 · {n} pochettes différentes |
| 4253 | 1 · {n} song<br>2 · {n} songs<br>1 000 000 · {n} songs | 1 · {n} titre<br>2 · {n} titres<br>1 000 000 · {n} titres |
| 4254 | Back to the list | Retour à la liste |
| 4255 | Album {index} of {total} | Album {index} sur {total} |
| 4256 | Previous album | Album précédent |
| 4257 | Next album | Album suivant |
| 4258 | No cover | Sans pochette |
| 4259 | Not checked | Non vérifié |
| 4264 | Saving your cover choices… | Enregistrement de vos choix… |
| 4265 | Cover choice saved. No files changed. | Choix enregistré. Aucun fichier modifié. |
| 4266 | Could not save this choice. Check the album and try again. | Impossible d’enregistrer ce choix. Vérifiez l’album et réessayez. |
| 4268 | Turn on saving reviewed covers in Settings first. | Activez d’abord l’enregistrement des pochettes vérifiées dans les réglages. |
| 4269 | Chosen in Review for this album. | Choisie pour cet album lors de la vérification. |
| 4270 | Keep the current covers on this album. | Garder les pochettes actuelles de cet album. |
| 4271 | Check all covers in Albums first. | Vérifiez d’abord toutes les pochettes dans Albums. |
| 4272 | Could not check this album. Go back to the list and try again. | Impossible de vérifier cet album. Revenez à la liste et réessayez. |
| 4273 | The selection changed. Choose again. | La sélection a changé. Choisissez à nouveau. |
| 4274 | Choose an album with up to 256 songs. | Choisissez un album de 256 titres au maximum. |

#### Bibliothèque

| Nº | Anglais | Traduction proposée |
| ---: | --- | --- |
| 599 | Its main cover is small: search for a larger one with Write a cover. Nothing is written until you confirm. | La pochette principale est petite. Cherchez-en une plus grande avec « Écrire une pochette ». Rien n’est écrit avant votre confirmation. |
| 600 | Write the album's main cover (the picture most of its tracks carry) to its odd tracks, after you look at it in the write confirmation. | Écrit la pochette principale de l’album, celle de la majorité des morceaux, dans les autres morceaux après vérification dans la fenêtre de confirmation. |
| 601 | Select at most {max} Mixed covers albums at a time. | Sélectionnez au maximum {max} albums avec des pochettes différentes à la fois. |
| 602 | None of the selected albums is Mixed covers. | Aucun album sélectionné ne contient de pochettes différentes. |
| 603 | Write a cover reviews up to {max} tracks at a time. Show the tracks in Library and choose a smaller selection. | « Écrire une pochette » vérifie jusqu’à {max} morceaux à la fois. Affichez les morceaux dans la bibliothèque et sélectionnez-en moins. |
| 604 | At most {max} files move to the Recycle Bin at a time; these albums hold {count}. | Vous pouvez déplacer jusqu’à {max} fichiers à la fois vers la corbeille. Ces albums en contiennent {count}. |
| 605 | Its most common pictures tie: the write confirmation shows them side by side and writes the one you pick to the tracks that do not carry it. | Plusieurs images sont à égalité. La fenêtre de confirmation les affiche côte à côte et écrit celle que vous choisissez dans les morceaux qui ne l’ont pas. |
| 606 | Wait for the album covers being written. | Attendez la fin de l’écriture des pochettes. |
| 607 | A cover chosen in Review waits to be written ({tracks}); the files keep their previous cover | Une pochette choisie dans Vérification reste à écrire ({tracks}). Les fichiers conservent leur ancienne pochette. |
| 608 | Write each selected Mixed covers album's main cover to its odd tracks, after you look at every cover and track in one write confirmation. | Pour chaque album sélectionné avec des pochettes différentes, écrit la pochette principale dans les morceaux qui ne l’ont pas. Vous vérifiez toutes les pochettes et tous les morceaux dans une seule fenêtre de confirmation. |
| 609 | Choose a Recovery folder in Settings &gt; Backups and recovery &gt; Backups and Undo before Full Auto Process. | Choisissez un dossier de récupération dans Paramètres &gt; Sauvegardes et récupération &gt; Sauvegardes et annulation avant le traitement automatique complet. |
| 610 | A Full Auto Process batch is already active. | Un lot est déjà en cours en mode automatique. |
| 611 | Enable artwork embedding in Settings &gt; Covers and art &gt; Writing covers before Full Auto Process. | Avant d’utiliser le mode automatique, activez l’intégration des pochettes dans Paramètres &gt; Pochettes et images &gt; Écriture des pochettes. |
| 612 | For the selected tracks, BeatNeat chooses the best cover, approves the best proposals and writes the changes, with a backup of each file and Undo in Activity. Process to approval can run beside it with other songs. | Pour les morceaux sélectionnés, BeatNeat choisit la meilleure pochette, approuve les meilleures propositions et écrit les modifications. Chaque fichier est sauvegardé et l’annulation est possible dans Activité. Pendant ce temps, « Traiter jusqu’à approbation » peut s’exécuter sur d’autres morceaux. |
| 614 | Full Auto is disabled. Click to see which settings it needs. | Le traitement automatique complet est désactivé. Cliquez pour voir les paramètres nécessaires. |
| 615 | Enable Online Lookup in Settings &gt; Identification and research &gt; Online sources before Full Auto Process. | Avant d’utiliser le mode automatique, activez la recherche en ligne dans Paramètres &gt; Identification et recherche &gt; Sources en ligne. |
| 616 | Full Auto Process is unavailable in Safe Mode because it changes files. | Le mode automatique modifie des fichiers. Il est indisponible en mode sans échec. |
| 617 | Select one or more tracks in Library to run Full Auto Process. | Sélectionnez au moins un morceau dans Bibliothèque pour lancer le mode automatique. |
| 618 | Disabled by default. Enable Full Auto Process in Settings &gt; Automation &gt; Full Auto to let BeatNeat select artwork, approve proposals, and apply verified file changes. | Désactivé par défaut. Activez le mode automatique dans Paramètres &gt; Automatisation &gt; Mode automatique pour que BeatNeat choisisse les pochettes, approuve les propositions et applique les modifications vérifiées aux fichiers. |
| 619 | Cancel the paused job on the background server: its progress is discarded. It asks first. | Annuler la tâche en pause sur le serveur en arrière-plan. Sa progression sera perdue. Une confirmation vous sera demandée. |
| 620 | Open Write a cover for this album's files: search, an image file or address, a stored cover or a stand-in. Nothing is written until you confirm. | Ouvre « Écrire une pochette » pour les fichiers de l’album. Utilisez la recherche, un fichier image, une adresse, une pochette enregistrée ou une image de substitution. Rien n’est écrit avant votre confirmation. |
| 621 | Find files BeatNeat wrote that hold a copied ID3v1 comment, and preview and confirm removing exactly those frames. | Repérer les fichiers écrits par BeatNeat qui contiennent un commentaire ID3v1 copié. Prévisualiser et confirmer le retrait de ces seules trames. |
| 622 | Paused on the background server. Continue goes on from where it paused, or Start over cancels it and starts again. | En pause sur le serveur en arrière-plan. Reprendre continue au même point. Recommencer annule la tâche et la relance. |
| 623 | Convert the selected tracks, a folder or the filtered Library to another audio format, with a preview first (WAV and SHN to FLAC is one of its presets). A FLAC from a lossless source is kept only after its decoded audio is proven identical to the original's; originals move to the recovery folder when Settings &gt; Audio and formats &gt; Formats and conversion &gt; Converted originals says so. Pause, Continue and Cancel work as for every long job, and Undo is available. | Convertir la sélection, un dossier ou la bibliothèque filtrée après aperçu, par exemple de WAV ou SHN en FLAC. Pour une source sans perte, le FLAC n’est conservé que si le son décodé est identique. Le déplacement des originaux vers le dossier de récupération dépend de Paramètres &gt; Audio et formats &gt; Formats et conversion &gt; Originaux convertis. Pause, reprise, arrêt et annulation des modifications sont disponibles. |
| 624 | Replace or restore the file from a known-good source before fingerprinting. | Remplacez ou restaurez le fichier depuis une source fiable avant de calculer l’empreinte. |
| 625 | Find files BeatNeat wrote whose credits an earlier write dropped or joined, and preview and confirm writing them back exactly. | Repérer les fichiers écrits par BeatNeat dont les crédits ont été omis ou fusionnés. Prévisualiser puis confirmer leur restauration exacte. |
| 626 | A saved integrity check found damage in the current source. | Un contrôle d’intégrité enregistré a révélé des dommages dans le fichier source actuel. |
| 627 | Give each selected MP3 whose header shows players a wrong playing time a correct header. The sound stays the same, and BeatNeat checks that. The original goes to the recovery folder, and Undo is in Activity. | Donne un en-tête correct à chaque MP3 sélectionné dont l’en-tête indique une durée erronée aux lecteurs. Le son reste le même, et BeatNeat le vérifie. L’original va dans le dossier de récupération et l’annulation est dans Activité. |
| 628 | 1 · Narrow the selection to {n} track or fewer, or raise Maximum tracks per tag edit in Settings.<br>2 · Narrow the selection to {n} tracks or fewer, or raise Maximum tracks per tag edit in Settings.<br>1 000 000 · Narrow the selection to {n} tracks or fewer, or raise Maximum tracks per tag edit in Settings. | 1 · Limitez la sélection à {n} morceau ou augmentez le nombre maximal de morceaux par modification de tags dans Paramètres.<br>2 · Limitez la sélection à {n} morceaux ou augmentez le nombre maximal de morceaux par modification de tags dans Paramètres.<br>1 000 000 · Limitez la sélection à {n} morceaux ou augmentez le nombre maximal de morceaux par modification de tags dans Paramètres. |
| 629 | Could not turn on the tag editor. Check Settings. | Impossible d’activer l’éditeur de tags. Vérifiez les paramètres. |
| 630 | Select the tracks whose tags you want to edit. | Sélectionnez les morceaux dont vous voulez modifier les tags. |
| 631 | Export stopped. Choose a file format or a filename ending in .csv, .json or .m3u8. Nothing was written. | Exportation arrêtée. Choisissez un format ou un nom de fichier se terminant par .csv, .json ou .m3u8. Rien n’a été écrit. |
| 632 | Export failed: Plex's plays couldn't be read just now. | Échec de l’exportation. Impossible de lire les écoutes Plex pour le moment. |
| 633 | Export stopped. The path privacy choice is unclear. Nothing was written. | Exportation arrêtée. Le choix de confidentialité des chemins est ambigu. Rien n’a été écrit. |
| 634 | Files whose damage a tag write can't fix: an MP4 that was cut off, no MPEG audio, or an unreadable bit rate or length. BeatNeat never writes them automatically. | Fichiers dont les dommages ne peuvent pas être réparés par une écriture de tags : MP4 tronqué, absence d’audio MPEG, débit ou durée illisible. BeatNeat ne les écrit jamais automatiquement. |
| 635 | Files with a video track (a music video saved as an MP4, M4A or WMA file). Duplicates leaves them out: they are never grouped, kept or removed as copies of a song. | Fichiers avec une piste vidéo, comme un clip MP4, M4A ou WMA. La recherche de doublons les ignore. Ils ne sont jamais regroupés, conservés ou retirés comme copies d’un morceau. |
| 636 | {label} · Repair duration header (or Full Auto, as set in Backups and recovery) rewrites the header; the audio does not change. | {label} · « Réparer l’en-tête de durée » (ou le mode automatique, selon le réglage dans Sauvegarde et récupération) réécrit l’en-tête. L’audio ne change pas. |
| 637 | {label} · Repair Frames (or Full Auto, as set in Backups and recovery) trims the cut-short last frame. | {label} · « Réparer les trames tronquées » (ou le mode automatique, selon le réglage dans Sauvegarde et récupération) retire la dernière trame tronquée. |
| 638 | Find Folder.jpg and Windows Media Player AlbumArt images that Plex shows as the poster of every album in a mixed-album folder; preview their move to the recovery folder (Undo available) and repair the Plex posters. | Trouver les images Folder.jpg et AlbumArt de Windows Media Player que Plex affiche pour tous les albums d’un dossier mixte. Prévisualiser leur déplacement vers le dossier de récupération et corriger les affiches Plex. Annulation possible. |
| 639 | Safe Mode does not permit media-file changes. | Le mode sans échec interdit les modifications des fichiers multimédias. |
| 640 | Compare these tracks with Plex and update the fields that differ; files are not changed. | Comparer ces morceaux à Plex et mettre à jour les champs différents. Aucun fichier ne change. |
| 641 | Select at most {max} tracks to sync at a time. | Sélectionnez au plus {max} morceaux par synchronisation. |
| 642 | Find files whose content is another format than their extension, and preview and confirm renaming each to its content's extension in the same folder (Undo available). | Repérer les fichiers dont l’extension ne correspond pas au contenu. Prévisualiser et confirmer le renommage dans le même dossier avec la bonne extension. Annulation possible. |
| 643 | Open Repair MP4 containers in Tools for the selected files: an M4A whose container size still counts a video track a downloader removed gets the right size. Every audio sample, tag and cover stays; preview first, Undo in Activity. | Ouvrir la réparation des conteneurs MP4 dans Outils. Corriger la taille des M4A qui inclut encore une piste vidéo retirée au téléchargement. Audio, tags et pochettes restent intacts. Aperçu préalable et annulation dans Activité. |
| 644 | Find artists spelled more than one way, choose each one's canonical spelling, and preview and confirm writing it to the tags, renaming the files and syncing Plex. | Repérer les variantes et choisir une orthographe de référence. Prévisualiser puis confirmer l’écriture des tags, le renommage et la synchronisation avec Plex. |
| 645 | A later scan found a change that BeatNeat didn't make. | Une analyse ultérieure a trouvé une modification que BeatNeat n’a pas faite. |
| 646 | Some songs are already being checked for approval. Choose other songs to run both jobs at once. | Certains titres sont déjà en cours de vérification pour approbation. Choisissez d’autres titres pour lancer les deux tâches en même temps. |
| 647 | Select up to 500 scanned tracks. | Sélectionnez jusqu’à 500 morceaux analysés. |
| 648 | Find Plex artists that list the same album more than once, review each group's cause and proposal, and preview and confirm merging the duplicates into one album in Plex. | Trouver les artistes dont Plex affiche plusieurs fois le même album. Examiner chaque cause et proposition, prévisualiser puis confirmer la fusion des doublons dans Plex. |
| 649 | Find Plex artist items whose title is another spelling of their artist, that hold another act's tracks or several acts, and preview and confirm the repair in Plex. Undo puts titles and matches back. | Trouver les fiches d’artistes Plex dont le titre est une autre orthographe de leur artiste, ou qui contiennent les morceaux d’un autre artiste ou de plusieurs. Prévisualiser et confirmer la réparation dans Plex. L’annulation rétablit les titres et les correspondances. |
| 650 | A Plex synchronization is already active. | Une synchronisation Plex est déjà en cours. |
| 651 | Select tracks in Library to sync with Plex. | Sélectionnez des morceaux dans Bibliothèque pour les synchroniser avec Plex. |
| 652 | Compare the selected tracks with Plex, update what differs there and check it. No music file changes. | Compare les morceaux sélectionnés avec Plex, met à jour ce qui y diffère et le vérifie. Aucun fichier musical n’est modifié. |
| 653 | Startup recovery is running: changes wait until it has finished. Try again in a moment. | La récupération au démarrage est en cours. Les modifications sont suspendues. Réessayez dans un instant. |
| 654 | Read-only: startup recovery failed, so this window changes nothing. Close BeatNeat and start it again. | Lecture seule. La récupération au démarrage a échoué. Cette fenêtre ne change rien. Fermez et relancez BeatNeat. |
| 655 | Find files BeatNeat wrote whose MusicBrainz release identifiers still name another album, and preview and confirm writing the chosen release's identifiers. | Repérer les fichiers écrits par BeatNeat dont les identifiants MusicBrainz désignent encore un autre album. Prévisualiser et confirmer l’écriture des identifiants de la parution choisie. |
| 656 | Preview the selected files and their recovery destinations before confirming. | Vérifier les fichiers sélectionnés et leurs destinations de récupération avant de confirmer. |
| 657 | Take the selected folder or file off this list. No file is changed or moved. | Retirer le dossier ou le fichier sélectionné de cette liste. Aucun fichier ne sera modifié ni déplacé. |
| 658 | The files selected in Apply are renamed, not those selected in Library. | Les fichiers sélectionnés dans Appliquer sont renommés, pas ceux sélectionnés dans Bibliothèque. |
| 659 | Choose a backup directory in Settings &gt; Backups and recovery before renaming files. | Choisissez un dossier de sauvegarde dans Paramètres &gt; Sauvegarde et récupération avant le renommage. |
| 660 | Select files in Apply. If none is selected there, the tracks selected in Library are used. | Sélectionnez des fichiers dans Appliquer. Si aucun n’y est sélectionné, les morceaux sélectionnés dans Bibliothèque sont utilisés. |
| 661 | Choose a filename or folder naming format in Settings &gt; Tags and names first. | Choisissez d’abord un format de nom de fichier ou de dossier dans Paramètres &gt; Tags et noms. |
| 662 | One rename takes up to 256 files. | Un renommage porte sur 256 fichiers au maximum. |
| 663 | {precedence} Preview the new names from the saved naming format, then confirm. Only the names change, and Undo puts them back. | {precedence} Prévisualisez les nouveaux noms selon le format enregistré, puis confirmez. Seuls les noms changent, et l’annulation les rétablit. |
| 664 | Filename updates are disabled in Safe Mode. | Le renommage est désactivé en mode sans échec. |
| 665 | Nothing is selected in Apply, so the tracks selected in Library are renamed. | Rien n’est sélectionné dans Appliquer. Les morceaux sélectionnés dans Bibliothèque sont donc renommés. |
| 666 | Preview the new names from the saved naming format, then confirm. Only the names change, and Undo puts them back. | Prévisualisez les nouveaux noms selon le format enregistré, puis confirmez. Seuls les noms changent, et l’annulation les rétablit. |
| 667 | Safe Mode: files are not changed. | Mode sans échec. Les fichiers ne sont pas modifiés. |
| 668 | Confirm Approval, then review and confirm Apply. | Confirmez l’approbation, puis vérifiez et confirmez l’application des modifications. |
| 669 | Preview and confirm recovery with the background server. | Prévisualiser et confirmer la récupération via le serveur en arrière-plan. |
| 670 | Preview and confirm repair with the background server. | Prévisualiser et confirmer la réparation via le serveur en arrière-plan. |
| 671 | The Library selection changed. Select the tracks again. | La sélection de la bibliothèque a changé. Sélectionnez à nouveau les morceaux. |
| 672 | Wait for the conflicting active task to finish. | Attendez la fin de la tâche en conflit. |
| 673 | 1 · A cover chosen in Review could not be fetched when {n} track was written, so it keeps the previous cover.<br>2 · A cover chosen in Review could not be fetched when {n} tracks were written, so they keep the previous cover.<br>1 000 000 · A cover chosen in Review could not be fetched when {n} tracks were written, so they keep the previous cover. | 1 · La pochette choisie dans Vérification n’a pas pu être récupérée lors de l’écriture de {n} morceau. Il conserve son ancienne pochette.<br>2 · La pochette choisie dans Vérification n’a pas pu être récupérée lors de l’écriture de {n} morceaux. Ils conservent leur ancienne pochette.<br>1 000 000 · La pochette choisie dans Vérification n’a pas pu être récupérée lors de l’écriture de {n} de morceaux. Ils conservent leur ancienne pochette. |
| 674 | Review and write front covers for selected tracks that have no proposal in Review. Use an image file, a link to an image, a saved cover or one BeatNeat found. Preview, confirm, write; Undo is available. | Vérifiez et écrivez la pochette avant des morceaux sélectionnés sans proposition dans Vérification. Utilisez un fichier image, le lien vers une image, une pochette enregistrée ou une image trouvée par BeatNeat. Prévisualisez, confirmez, écrivez. L’annulation est possible. |
| 1900 | Fill missing disc titles, sort names, artist lists and conductors | Compléter les titres de disque, les noms de tri, les listes d’artistes et les chefs d’orchestre manquants |
| 1902 | In Settings, turn on Fill missing disc titles, Fill missing sort names, Save each song artist separately or Fill missing conductor first. | Dans les paramètres, activez d’abord « Titres des disques », « Compléter les noms de tri manquants », « Enregistrer séparément chaque artiste du morceau » ou « Compléter le chef d’orchestre manquant ». |
| 1903 | Selected in Library ({n}) | Sélection dans la bibliothèque ({n}) |
| 1904 | The whole library | Toute la bibliothèque |
| 1905 | Songs to check | Morceaux à vérifier |
| 1908 | Changes ({n}) | Modifications ({n}) |
| 1909 | Left out ({n}) | Ignorés ({n}) |
| 1910 | Unchanged ({n}) | Sans modification ({n}) |
| 1911 | Results | Résultats |
| 1912 | Notes | Remarques |
| 1913 | Reason | Motif |
| 1917 | Elapsed {time} | Temps écoulé {time} |
| 1918 | Stopped. Choose Continue to pick up where you left off. | Arrêté. Choisissez « Reprendre » pour continuer au même endroit. |
| 1919 | Stopping after this portion… | Arrêt après cette partie… |
| 1921 | Filled missing release fields ({n}) | Champs de parution manquants complétés ({n}) |
| 1922 | Needs research first. | Une recherche est nécessaire au préalable. |
| 1923 | Not supported for this file format. | Ce format de fichier n’est pas pris en charge. |
| 1924 | Checking saved research… | Vérification des recherches enregistrées… |
| 1925 | Filling empty fields… | Remplissage des champs vides… |
| 1926 | New preview for these songs | Nouvel aperçu pour ces morceaux |
| 1927 | Fill did not finish. Choose Preview to see which fields are still empty. | Le remplissage ne s’est pas terminé. Choisissez Aperçu pour voir quels champs sont encore vides. |
| 1928 | Recovery limits | Limites de récupération |
| 1929 | New preview for the rest | Nouvel aperçu pour le reste |
| 1930 | The recovery folder has room for {n} more originals. These songs can be filled now. | Le dossier de récupération peut accueillir {n} originaux de plus. Vous pouvez compléter ces morceaux maintenant. |
| 1931 | The recovery folder has room for one more original. This song can be filled now. | Le dossier de récupération peut accueillir un dernier original. Vous pouvez compléter ce morceau maintenant. |
| 1932 | {n} songs of your selection are left for later. | Il reste {n} morceaux de votre sélection à traiter plus tard. |
| 1933 | One song of your selection is left for later. | Il reste un morceau de votre sélection à traiter plus tard. |
| 1934 | The album has changed since approval. | L’album a changé depuis la validation. |
| 1935 | The disc number has changed since approval. | Le numéro de disque a changé depuis la validation. |
| 1936 | The track number has changed since approval. | Le numéro de piste a changé depuis la validation. |
| 1937 | Continue checking the original selection of {n} songs. | Poursuivez la vérification des {n} morceaux de la sélection initiale. |
| 1938 | Continue filling the songs you already confirmed. | Continuez à compléter les morceaux déjà confirmés. |
| 2000 | Local lyrics | Paroles locales |
| 2002 | Compare lyrics in a song and a file without going online. | Comparer hors ligne les paroles du morceau et du fichier. |
| 2003 | Select one song to compare lyrics. | Sélectionnez un morceau pour comparer les paroles. |
| 2005 | Turn on Local lyrics in Settings to copy lyrics. You can still undo an export. | Activez les paroles locales dans les paramètres pour les copier. Vous pouvez toujours annuler un export. |
| 2006 | From the song to a file | Du morceau vers un fichier |
| 2007 | From a file into the song… | D’un fichier vers le morceau… |
| 2008 | Choose a version to copy | Choisir une version à copier |
| 2009 | Lyrics files (&#42;.lrc &#42;.txt) | Fichiers de paroles (&#42;.lrc &#42;.txt) |
| 2010 | Lyrics in the song | Paroles du morceau |
| 2011 | Lyrics file | Fichier de paroles |
| 2012 | The lyrics tag is empty. | Le champ des paroles est vide. |
| 2013 | A new file will contain the words shown here. | Un nouveau fichier contiendra les paroles affichées ici. |
| 2014 | The existing file stays as it is. | Le fichier existant reste intact. |
| 2015 | Checking the song and file… | Vérification du morceau et du fichier… |
| 2016 | Verifying the backup and the copy… | Vérification de la sauvegarde et de la copie… |
| 2017 | Check the words and the file name before you copy. | Vérifiez les paroles et le nom du fichier avant la copie. |
| 2018 | Copy lyrics… | Copier les paroles… |
| 2019 | Create lyrics file | Créer le fichier de paroles |
| 2026 | Lyrics copied and verified. | Paroles copiées et vérifiées. |
| 2027 | Undo copy… | Annuler la copie… |
| 2028 | Copy to undo | Copie à annuler |
| 2032 | Copy undone. | Copie annulée. |
| 2033 | Could not verify this copy. Check the song and try again. | Impossible de vérifier cette copie. Vérifiez le morceau et réessayez. |
| 2038 | Lyrics of {title} | Paroles de {title} |
| 2039 | Earlier lyrics file: {path} | Ancien fichier de paroles : {path} |
| 2040 | Turn this on to save the lyrics in a song as an .lrc or .txt file, or to fill an empty lyrics tag from such a file. | Activez cette option pour enregistrer les paroles d’un morceau dans un fichier .lrc ou .txt, ou pour remplir un champ de paroles vide à partir d’un tel fichier. |
| 2174 | Only songs I approved myself | Uniquement les morceaux que j’ai approuvés moi-même |
| 2175 | This choice affects conductors only. | Ce choix concerne uniquement les chefs d’orchestre. |
| 2176 | Conductors to add {ready} · Need research {research} · No known conductor {unknown} · Already present {present} · Check in Review {conflict} · Unsupported {unsupported} · Filtered out {excluded} | Chefs d’orchestre à ajouter {ready} · Recherche nécessaire {research} · Aucun chef connu {unknown} · Déjà présents {present} · À voir dans Vérification {conflict} · Non pris en charge {unsupported} · Exclus par le filtre {excluded} |
| 2177 | Approved by you {manual} · Full Auto with proof {automatic} · Full Auto without proof {unproven} | Approuvés par vous {manual} · Mode automatique avec preuve {automatic} · mode automatique sans preuve {unproven} |
| 2178 | No linked work {n} of {ready}. Some may be songs with an orchestra. | Aucune œuvre associée pour {n} enregistrements sur {ready}. Il peut s’agir de chansons avec orchestre. |
| 2187 | Research conductors | Rechercher les chefs |
| 2188 | No approved recordings need new performance credits. | Aucun enregistrement approuvé ne nécessite de nouveaux crédits d’interprétation. |
| 2189 | Look up these recordings at MusicBrainz now? Only recording IDs are sent. | Rechercher ces enregistrements sur MusicBrainz maintenant ? Seuls les identifiants des enregistrements sont envoyés. |
| 2190 | Researching conductors… | Recherche des chefs en cours… |
| 2191 | Your setting keeps automatic lookups to saved answers. This lookup leaves it unchanged. | Les recherches automatiques utilisent seulement les réponses enregistrées. Ce réglage reste inchangé. |
| 2192 | Recordings needing research: {n} | Enregistrements à rechercher : {n} |
| 2193 | 1 · Refreshed {n} recording.<br>2 · Refreshed {n} recordings.<br>1 000 000 · Refreshed {n} recordings. | 1 · {n} enregistrement actualisé.<br>2 · {n} enregistrements actualisés.<br>1 000 000 · {n} d’enregistrements actualisés. |
| 2194 | The public service may answer if the mirror is unavailable. | Si le miroir est indisponible, le service public peut répondre. |
| 2195 | BeatNeat tries your MusicBrainz mirror first. | BeatNeat interroge d’abord votre miroir MusicBrainz. |
| 2196 | Turn on online lookups and MusicBrainz in Settings, then count again. | Activez les recherches en ligne et MusicBrainz dans les paramètres, puis relancez le décompte. |
| 2197 | Choose Research conductors again to count the remaining recordings. | Choisissez à nouveau Rechercher les chefs pour compter les enregistrements restants. |
| 2198 | The lookup stopped because the service is unavailable. | La recherche s’est arrêtée car le service est indisponible. |
| 2199 | Turn on MusicBrainz work lookups in Settings, then count again. | Activez la recherche d’œuvres sur MusicBrainz dans les paramètres, puis relancez le décompte. |
| 2204 | {n} recordings are no longer at MusicBrainz. | {n} enregistrements ne figurent plus dans MusicBrainz. |
| 2205 | One recording is no longer at MusicBrainz. | Un enregistrement ne figure plus dans MusicBrainz. |
| 2212 | 1 · {n} still needs research.<br>2 · {n} still need research.<br>1 000 000 · {n} still need research. | 1 · Il reste {n} enregistrement à rechercher.<br>2 · Il reste {n} enregistrements à rechercher.<br>1 000 000 · Il reste {n} d’enregistrements à rechercher. |
| 2213 | Choose Preview to check the songs. | Choisissez Aperçu pour vérifier les morceaux. |
| 2218 | Albums that require copies anyway: {n} | Albums nécessitant toujours des copies : {n} |
| 2219 | Recovery folder · Files: {files} · {size} | Dossier de récupération · Fichiers : {files} · {size} |
| 2221 | This preview is incomplete. Preview again before renaming. | Cet aperçu est incomplet. Actualisez-le avant de renommer. |
| 2222 | Wait for the active task to finish. | Attendez la fin de la tâche en cours. |
| 2223 | Rename stopped. Check Activity for completed albums and Undo. | Renommage arrêté. Consultez Activité pour voir les albums terminés et annuler les changements. |
| 2227 | Verify the files and refuse any occupied return path. | Vérifier les fichiers et refuser tout emplacement de retour occupé. |
| 2228 | Activity keeps the record of this Undo. | Activité conserve une trace de cette annulation. |
| 2229 | 1 · {n} approved song goes back to Review.<br>2 · {n} approved songs go back to Review.<br>1 000 000 · {n} approved songs go back to Review. | 1 · {n} morceau approuvé revient dans Vérification.<br>2 · {n} morceaux approuvés reviennent dans Vérification.<br>1 000 000 · {n} morceaux approuvés reviennent dans Vérification. |
| 2230 | Preview skips full song reads. During Rename, one full read of the songs to move covers {size}. The first albums give the read speed for estimating time left. | L’aperçu évite de lire les morceaux en entier. Lors du renommage, une lecture complète des morceaux à déplacer représente {size}. La vitesse de lecture des premiers albums permet d’estimer le temps restant. |
| 2231 | At the last measured speed, that read takes {duration}. | À la dernière vitesse mesurée, cette lecture prend {duration}. |
| 2232 | Keeping copies of every song is unavailable in this preview. | Cet aperçu ne permet pas de conserver une copie de chaque morceau. |
| 2241 | 1 · Write tags to {n} song<br>2 · Write tags to {n} songs<br>1 000 000 · Write tags to {n} songs | 1 · Écrire les tags de {n} morceau<br>2 · Écrire les tags de {n} morceaux<br>1 000 000 · Écrire les tags de {n} de morceaux |
| 2242 | Each song is backed up and checked before its tags change. | Chaque morceau est sauvegardé et vérifié avant que ses tags changent. |
| 2243 | One Undo in Activity restores the tags. | Une seule annulation dans Activité rétablit les tags. |
| 2244 | {file} · list {listed} · differs | {file} · liste {listed} · diffère |
| 2245 | 1 · Copy album details to {n} song<br>2 · Copy album details to {n} songs<br>1 000 000 · Copy album details to {n} songs | 1 · Copier les détails de l’album vers {n} morceau<br>2 · Copier les détails de l’album vers {n} morceaux<br>1 000 000 · Copier les détails de l’album vers {n} de morceaux |
| 2246 | Skipped, empty on the song to copy from: {fields} | Ignorés, vides sur le morceau source : {fields} |
| 2247 | To undo, undo the cover writes in Activity first, then the tags. | Pour annuler, annulez d’abord les pochettes dans Activité, puis les tags. |
| 2248 | Covers written: {covers} of {planned}. {reason} | Pochettes écrites : {covers} sur {planned}. {reason} |
| 3713 | Export progress requires the active database writer. | La progression de l’export exige l’accès en écriture à la base. |
| 3714 | Saving view preferences requires the active database writer. | L’enregistrement des préférences exige l’accès en écriture à la base. |
| 3715 | A saved view can include up to 40 columns. | Une vue peut contenir 40 colonnes au maximum. |
| 3716 | That custom text column is already in the view. | Cette colonne personnalisée figure déjà dans la vue. |
| 3717 | The saved view returned an unreadable result. | La vue a renvoyé un résultat illisible. |
| 3718 | 1 · . {count} track on this page needs a custom tag index. Choose Index custom tags from the Tracks column menu.<br>2 · . {count} tracks on this page need a custom tag index. Choose Index custom tags from the Tracks column menu.<br>1 000 000 · . {count} tracks on this page need a custom tag index. Choose Index custom tags from the Tracks column menu. | 1 · . {count} morceau nécessite un index des balises personnalisées. Choisissez Indexer les tags personnalisés dans le menu des colonnes de Morceaux.<br>2 · . {count} morceaux nécessitent un index des balises personnalisées. Choisissez Indexer les tags personnalisés dans le menu des colonnes de Morceaux.<br>1 000 000 · . {count} morceaux nécessitent un index des balises personnalisées. Choisissez Indexer les tags personnalisés dans le menu des colonnes de Morceaux. |
| 3830 | The list could not be read | Lecture de la liste impossible |
| 3831 | The check ended safely · nothing changed | Contrôle terminé en sécurité · aucune modification |
| 3832 | The comparison ended safely · nothing changed | Comparaison terminée en toute sécurité · aucune modification |
| 3833 | 1 ·  · {count} more file can't be decoded (Tools &gt; Full decode check lists them)<br>2 ·  · {count} more files can't be decoded (Tools &gt; Full decode check lists them)<br>1 000 000 ·  · {count} more files can't be decoded (Tools &gt; Full decode check lists them) | 1 ·  · {count} autre fichier indécodable (Outils &gt; Décodage complet)<br>2 ·  · {count} autres fichiers indécodables (Outils &gt; Décodage complet)<br>1 000 000 ·  · {count} autres fichiers indécodables (Outils &gt; Décodage complet) |
| 3834 |  · {files} could not be read during measurement |  · Illisibles pendant la mesure : {files} |
| 3835 | {files} can't be read · {copies} | Lecture impossible : {files} · {copies} |
| 3836 | 1 ·  · {count} more file failed on an older version: Retry on Home first<br>2 ·  · {count} more files failed on an older version: Retry on Home first<br>1 000 000 ·  · {count} more files failed on an older version: Retry on Home first | 1 ·  · {count} autre échec sur une ancienne version : réessayez depuis l’accueil<br>2 ·  · {count} autres échecs sur une ancienne version : réessayez depuis l’accueil<br>1 000 000 ·  · {count} autres échecs sur une ancienne version : réessayez depuis l’accueil |
| 3942 | its audio is not recorded as unreadable (fingerprint it first) | le son n’est pas signalé comme illisible (calculez d’abord l’empreinte) |
| 3943 | its readable copy is gone | la copie lisible a disparu |
| 3944 | the chosen copy is not one of its copies | la copie choisie ne fait pas partie de ses copies |
| 3945 | the backups could not be compared (ffmpeg is not available) | comparaison des sauvegardes impossible (ffmpeg indisponible) |
| 3946 | Plex did not answer, so its ratings and plays could not be kept | Plex n’a pas répondu. Impossible de conserver les notes et les lectures |
| 3947 | its readable copy is not in Plex yet; synchronize it first | la copie lisible n’est pas encore dans Plex. Synchronisez-la d’abord |
| 3948 | its Plex ratings and plays could not be carried; it was kept | les notes et les lectures Plex n’ont pas pu être transférées. Le fichier a été conservé |
| 3949 | Some companion files could not enter recovery. | Certains fichiers associés n’ont pas pu être placés en récupération. |

#### Doublons

| Nº | Anglais | Traduction proposée |
| ---: | --- | --- |
| 675 | Preview the pattern again. | Affichez à nouveau l’aperçu du modèle. |
| 676 | Every copy is kept: no copy is marked Remove. | Toutes les copies sont conservées. Aucune n’est marquée « Retirer ». |
| 677 | The byte check failed: {detail} | Échec du contrôle des octets : {detail} |
| 678 | Removal cancelled. All copies stay where they are. | Retrait annulé. Toutes les copies restent en place. |
| 679 | The selection changed. Preview the pattern again. | La sélection a changé. Affichez à nouveau l’aperçu du modèle. |
| 680 | {headline} Choose Continue to pick up this removal. | {headline} Choisissez « Reprendre » pour poursuivre le retrait. |
| 681 | Preview these groups again. | Affichez à nouveau l’aperçu de ces groupes. |
| 682 | Moved to the Recycle Bin or the recovery folder. | Fichiers déplacés vers la Corbeille ou le dossier de récupération. |
| 683 | Removal cancelled · no file changed. | Retrait annulé · aucun fichier modifié. |
| 684 | The pattern has no removable groups now. | Le modèle ne contient plus de groupe dont des copies peuvent être retirées. |
| 685 | Nothing was removed. | Rien n’a été retiré. |
| 686 | 1 · Paused after {n} removal.<br>2 · Paused after {n} removals.<br>1 000 000 · Paused after {n} removals. | 1 · En pause après {n} retrait.<br>2 · En pause après {n} retraits.<br>1 000 000 · En pause après {n} retraits. |
| 687 | The selection changed. Choose Remove to plan it again. | La sélection a changé. Choisissez « Retirer » pour relancer la planification. |
| 688 | The removal of this group could not be planned: {detail} | Impossible de planifier le retrait de ce groupe : {detail} |
| 689 | Pattern preview stopped. No copies were removed. | Aperçu du modèle arrêté. Aucune copie retirée. |
| 690 | These copies cannot be removed now. | Impossible de retirer ces copies pour le moment. |
| 691 | Review the current groups and try again. | Vérifiez les groupes actuels et réessayez. |
| 692 | 1 · {n} copy stayed in place.<br>2 · {n} copies stayed in place.<br>1 000 000 · {n} copies stayed in place. | 1 · {n} copie est restée en place.<br>2 · {n} copies sont restées en place.<br>1 000 000 · {n} copies sont restées en place. |
| 693 | Nothing more was changed. | Aucune autre modification. |
| 694 | Choose a different copy to keep and review the changes before removal. | Choisissez une autre copie à conserver et vérifiez les changements avant le retrait. |
| 695 | 1 group keeps every copy: {words} | Un groupe conserve toutes ses copies : {words} |
| 696 | Check each copy is exactly as it was in the preview. | Vérifier que chaque copie correspond exactement à l’aperçu. |
| 697 | Recovery space checked. | Espace de récupération contrôlé. |
| 698 | The copy you chose to keep stays in place. | La copie que vous avez choisi de conserver reste en place. |
| 699 | The reviewed album of {name} is a compilation, so it is not carried; the kept copy keeps its own tags. | L’album vérifié de {name} est une compilation. Il n’est donc pas transféré et la copie conservée garde ses tags. |
| 700 | Record the run. | Consigner l’opération. |
| 701 | Clear all filters before previewing removal for the whole pattern. | Effacez tous les filtres avant de prévisualiser le retrait pour tout ce type de doublons. |
| 702 | Restores from the backup copy in {path}. | Restauration depuis la copie de sauvegarde dans {path}. |
| 703 | Open Past removals to review, check the swaps left again and confirm them. Declining keeps the swaps paused. | Ouvrez « Retraits à vérifier », contrôlez à nouveau les remplacements restants et confirmez-les. Si vous refusez, ils restent en pause. |
| 704 | Pause after the current swap: each swap started is finished, and the swaps not started are kept, also when you close BeatNeat. Continue checks them again and asks you to confirm them. | Mettre en pause après le remplacement en cours. Chaque remplacement commencé est terminé et les suivants sont conservés même si vous fermez BeatNeat. « Reprendre » les contrôle à nouveau et vous demande confirmation. |
| 705 | All {copies} copies are byte-identical. | Les {copies} copies sont identiques octet par octet. |
| 706 | The byte check stopped before it finished. | Le contrôle des octets a été interrompu. |
| 707 | 1 · {n} changed since the scan.<br>2 · {n} changed since the scan.<br>1 000 000 · {n} changed since the scan. | 1 · {n} fichier a changé depuis l’analyse.<br>2 · {n} fichiers ont changé depuis l’analyse.<br>1 000 000 · {n} fichiers ont changé depuis l’analyse. |
| 708 | 1 · {n} left out: a video track, or a track list that could not be read.<br>2 · {n} left out: a video track, or a track list that could not be read.<br>1 000 000 · {n} left out: a video track, or a track list that could not be read. | 1 · {n} fichier exclu en raison d’une piste vidéo ou d’une liste de pistes illisible.<br>2 · {n} fichiers exclus en raison d’une piste vidéo ou d’une liste de pistes illisible.<br>1 000 000 · {n} fichiers exclus en raison d’une piste vidéo ou d’une liste de pistes illisible. |
| 709 | 1 · {n} could not be read.<br>2 · {n} could not be read.<br>1 000 000 · {n} could not be read. | 1 · Impossible de lire {n} fichier.<br>2 · Impossible de lire {n} fichiers.<br>1 000 000 · Impossible de lire {n} fichiers. |
| 710 | 1 · {n} file with a video track was left out of Duplicates. It stays in Library and is never grouped, kept or removed as a copy of a song.<br>2 · {n} files with a video track were left out of Duplicates. They stay in Library and are never grouped, kept or removed as copies of a song.<br>1 000 000 · {n} files with a video track were left out of Duplicates. They stay in Library and are never grouped, kept or removed as copies of a song. | 1 · {n} fichier avec une piste vidéo a été exclu des doublons. Il reste dans la bibliothèque et n’est jamais regroupé, gardé ou retiré comme copie d’un morceau.<br>2 · {n} fichiers avec une piste vidéo ont été exclus des doublons. Ils restent dans la bibliothèque et ne sont jamais regroupés, gardés ou retirés comme copies d’un morceau.<br>1 000 000 · {n} fichiers avec une piste vidéo ont été exclus des doublons. Ils restent dans la bibliothèque et ne sont jamais regroupés, gardés ou retirés comme copies d’un morceau. |
| 711 | 1 · {n} file could not be checked for a video track, so it is left out until it can be read.<br>2 · {n} files could not be checked for a video track, so they are left out until they can be read.<br>1 000 000 · {n} files could not be checked for a video track, so they are left out until they can be read. | 1 · Impossible de contrôler la présence d’une piste vidéo dans {n} fichier. Il est exclu jusqu’à ce qu’il soit lisible.<br>2 · Impossible de contrôler la présence d’une piste vidéo dans {n} fichiers. Ils sont exclus jusqu’à ce qu’ils soient lisibles.<br>1 000 000 · Impossible de contrôler la présence d’une piste vidéo dans {n} fichiers. Ils sont exclus jusqu’à ce qu’ils soient lisibles. |
| 712 | Copies changed. Compare again to refresh these results.  | Les copies ont changé. Comparez à nouveau pour actualiser ces résultats.  |
| 713 | The library changed during the comparison. Compare again to refresh these results. | La bibliothèque a changé pendant la comparaison. Comparez à nouveau pour actualiser ces résultats. |
| 714 | The library has changed. Compare again to refresh these results. | La bibliothèque a changé. Comparez à nouveau pour actualiser ces résultats. |
| 715 | Cancelled. Playlists are unchanged. | Annulé. Les listes de lecture restent inchangées. |
| 716 | Preview the playlist repair first. | Affichez d’abord l’aperçu de la réparation des listes. |
| 717 | 1 · {n} entry pointed at the retained copy. {stale} already present. {failed} left unchanged.<br>2 · {n} entries pointed at the retained copy. {stale} already present. {failed} left unchanged.<br>1 000 000 · {n} entries pointed at the retained copy. {stale} already present. {failed} left unchanged. | 1 · {n} entrée pointe maintenant vers la copie conservée. Déjà présentes : {stale}. Inchangées : {failed}.<br>2 · {n} entrées pointent maintenant vers la copie conservée. Déjà présentes : {stale}. Inchangées : {failed}.<br>1 000 000 · {n} entrées pointent maintenant vers la copie conservée. Déjà présentes : {stale}. Inchangées : {failed}. |
| 718 | Put the affected playlist entries back as they were before this repair. | Rétablir les entrées concernées telles qu’elles étaient avant cette réparation. |
| 719 | 1 · {n} entry restored. {failed} failed.<br>2 · {n} entries restored. {failed} failed.<br>1 000 000 · {n} entries restored. {failed} failed. | 1 · {n} entrée restaurée. Échecs : {failed}.<br>2 · {n} entrées restaurées. Échecs : {failed}.<br>1 000 000 · {n} entrées restaurées. Échecs : {failed}. |
| 720 | Keep the suggested copy, as Approve in Review (A or Enter). Nothing is removed until you preview and confirm the decisions. | Garder la copie suggérée, comme avec Approuver dans Vérification (A ou Entrée). Aucun retrait avant l’aperçu et la confirmation de vos décisions. |
| 721 | No approved swap. Approve swaps from Waiting for review first. | Aucun remplacement approuvé. Approuvez d’abord des remplacements dans « En attente de vérification ». |
| 722 | Read each playlist again and check the entry is still where the preview found it. | Relire chaque liste et vérifier que l’entrée est toujours à la position indiquée dans l’aperçu. |
| 723 | No playlist entry to repair · {summary}. | Aucune entrée à réparer · {summary}. |
| 724 | Record the repair in Activity, so it can be undone. | Consigner la réparation dans Activité pour pouvoir l’annuler. |
| 725 | The confirmation lists the first {count}; Results lists them all. | La confirmation indique les {count} premières entrées. Les résultats les présentent toutes. |
| 726 | 1 · {n} playlist entry point to removed copies in {lists}: {replace} to point at the retained copy, {stale} stale where the playlist holds it already, {missing} retained copies not in Plex yet, {none} without a retained copy<br>2 · {n} playlist entries point to removed copies in {lists}: {replace} to point at the retained copy, {stale} stale where the playlist holds it already, {missing} retained copies not in Plex yet, {none} without a retained copy<br>1 000 000 · {n} playlist entries point to removed copies in {lists}: {replace} to point at the retained copy, {stale} stale where the playlist holds it already, {missing} retained copies not in Plex yet, {none} without a retained copy | 1 · Dans {lists}, {n} entrée renvoie à une copie retirée. À rediriger : {replace}, déjà présentes : {stale}, absentes de Plex : {missing}, sans copie conservée : {none}<br>2 · Dans {lists}, {n} entrées renvoient à des copies retirées. À rediriger : {replace}, déjà présentes : {stale}, absentes de Plex : {missing}, sans copie conservée : {none}<br>1 000 000 · Dans {lists}, {n} entrées renvoient à des copies retirées. À rediriger : {replace}, déjà présentes : {stale}, absentes de Plex : {missing}, sans copie conservée : {none} |
| 727 | 1 · {n} play carries to the kept copy<br>2 · {n} plays carry to the kept copy<br>1 000 000 · {n} plays carry to the kept copy | 1 · {n} écoute est transférée à la copie conservée<br>2 · {n} écoutes sont transférées à la copie conservée<br>1 000 000 · {n} écoutes sont transférées à la copie conservée |
| 728 | A rating of {rating} carries to the kept copy | La note de {rating} est transférée à la copie conservée |
| 731 | The copy in a whole album and a better loose copy are both kept; nothing is left to remove. | La copie d’un album complet et une meilleure copie isolée sont toutes deux conservées. Il ne reste rien à retirer. |
| 732 | This audit page did not reach every copy of the whole albums this group links; audit the whole library (report) to decide them. | Cette page de l’analyse ne couvre pas toutes les copies des albums complets liés par ce groupe. Analysez toute la bibliothèque dans le rapport pour décider. |
| 733 | Every copy of the group belongs to a whole album that is kept whole; nothing is left to remove. | Toutes les copies du groupe font partie d’albums conservés en entier. Il ne reste rien à retirer. |
| 734 | The folded primary artists disagree. | Les noms normalisés des artistes principaux diffèrent. |
| 735 | Comparing these files failed unexpectedly; nothing is proven. | Échec inattendu de la comparaison. Rien n’est établi. |
| 736 | To carry metadata or remove a copy on a network share, choose a folder in Settings → Backups and recovery → Backups and Undo → Recovery folder. | Pour transférer des métadonnées ou retirer une copie d’un partage réseau, choisissez un dossier dans Paramètres → Sauvegarde et récupération → Sauvegardes et annulation → Dossier de récupération. |
| 737 | The removed copy's reviewed album is a compilation. Your Duplicate copies: compilation albums setting leaves the kept copy's tags as they are. | L’album vérifié de la copie à retirer est une compilation. Votre réglage pour les compilations laisse intacts les tags de la copie conservée. |
| 738 | The kept copy cannot receive the removed copy's reviewed metadata. | La copie à conserver ne peut pas recevoir les métadonnées vérifiées de la copie à retirer. |
| 739 | A file changed since the Library scan (size or modification time); rescan its folder. | La taille ou la date de modification d’un fichier a changé depuis l’analyse de la bibliothèque. Analysez à nouveau son dossier. |
| 740 | Two positions of one album (different track or disc numbers): never copies of each other, even with identical audio. | Deux positions d’un même album, avec des numéros de piste ou de disque différents, ne sont jamais des doublons, même avec un son identique. |
| 741 | The copies are on different albums. Your Duplicate copies: albums setting limits removal to copies from the same album. | Les copies figurent sur des albums différents. Votre réglage limite le retrait aux copies d’un même album. |
| 742 | The durations differ by more than the tolerance. | L’écart de durée dépasse la tolérance. |
| 743 | The files' acoustic fingerprints differ enough to indicate another recording or performance. Your Duplicate copies: matching fingerprints setting keeps them apart. | Les empreintes acoustiques indiquent des enregistrements ou interprétations différents. Votre réglage de correspondance des empreintes maintient les fichiers séparés. |
| 744 | The audit measured as many fingerprints as one audit may before these files were compared. Fingerprint the library and compare again. | Le nombre maximal d’empreintes par analyse a été atteint avant la comparaison de ces fichiers. Calculez les empreintes de la bibliothèque et comparez à nouveau. |
| 745 | No group of the named files has this id now; audit again. | Aucun groupe de ces fichiers n’a encore cet identifiant. Relancez l’analyse. |
| 746 | The comparison reached the limit in Duplicate copies: audio read per audit before checking these files. | La limite de lecture audio par analyse a été atteinte avant le contrôle de ces fichiers. |
| 747 | Proofs link the files, but two of them that are not identical audio disagree on duration, version or channels; the files are not grouped. | Des éléments relient les fichiers, mais deux fichiers dont l’audio diffère divergent aussi par la durée, la version ou les canaux. Ils ne sont pas regroupés. |
| 748 | The group's copies are kept or removed with their whole albums, so another kept copy cannot be chosen for it; every copy is kept. | Le sort de ces copies dépend de leurs albums complets. Vous ne pouvez donc pas choisir une autre copie à conserver. Toutes les copies sont conservées. |
| 749 | One file is mono and the other stereo. | Un fichier est en mono, l’autre en stéréo. |
| 750 | No identical audio, fingerprint (the same, or a matching one) or reviewed recording id links the files. | Aucun son identique, aucune empreinte identique ou concordante et aucun identifiant d’enregistrement vérifié ne relient les fichiers. |
| 751 | The named files do not form a proven duplicate group. | Les fichiers indiqués ne forment pas un groupe de doublons avérés. |
| 752 | The file is not a current Library file; scan its folder first. | Le fichier ne figure pas dans la bibliothèque actuelle. Analysez d’abord son dossier. |
| 753 | The group is not one of the named group&#95;ids. | Le groupe ne figure pas dans les group&#95;ids indiqués. |
| 754 | Your Duplicates: numbered titles setting treats numbered titles on one album or show as distinct performances unless their audio is identical. | Votre réglage traite les titres numérotés d’un même album ou spectacle comme des interprétations distinctes, sauf si leur audio est identique. |
| 755 | The fingerprints show the same take in another mix (every stretch close, few matching): another recording. Your Duplicate copies: same take, another mix setting keeps both. | Les empreintes indiquent une même prise avec un autre mixage. Tous les passages sont proches, peu concordent. Il s’agit donc d’un autre enregistrement. Votre réglage pour les mixages différents conserve les deux. |
| 756 | The group's proof falls short of your Duplicate copies: required proof setting. | Les éléments du groupe ne suffisent pas pour le niveau de preuve exigé dans les réglages des doublons. |
| 757 | The files carry the same reviewed recording id, but no agreeing fingerprints confirm it as your Duplicate copies: recording proof setting requires. Fingerprint the files and compare again. | Les fichiers ont le même identifiant d’enregistrement vérifié, sans les empreintes concordantes exigées par vos réglages. Calculez les empreintes et comparez à nouveau. |
| 758 | You marked these copies as not duplicates. | Vous avez marqué ces copies comme « Pas des doublons ». |
| 759 | The folded titles disagree. | Les titres normalisés diffèrent. |
| 760 | Too many look-alike files to compare in one group. | Trop de fichiers similaires pour les comparer dans un seul groupe. |
| 761 | A file of the group is not available. | Un fichier du groupe est indisponible. |
| 762 | A file could not be read to compare its audio. | Impossible de lire un fichier pour comparer son audio. |
| 763 | The titles (or albums) name different versions. | Les titres ou les albums indiquent des versions différentes. |
| 764 | The file has a video track. Files with a video track are left out of Duplicates (Files with a video track in Duplicates), so it is never removed or kept as a copy; it stays in Library. | Le fichier contient une piste vidéo. Vos réglages excluent ces fichiers des doublons. Il n’est ni retiré ni retenu comme copie et reste dans la bibliothèque. |
| 765 | BeatNeat could not read this file's list of tracks, so it cannot tell whether it has a video track. It is left out until it can be checked, and it stays in Library. | BeatNeat n’a pas pu lire les pistes de ce fichier pour contrôler la présence d’une piste vidéo. En attendant ce contrôle, le fichier est exclu de la comparaison et reste dans la bibliothèque. |
| 766 | Check each recovery copy is the one the removal made. | Vérifier que chaque copie de récupération est bien celle créée lors du retrait. |
| 767 | Verified the restored copies in their folders. | Copies restaurées vérifiées dans leurs dossiers. |
| 768 | Nothing was restored. | Rien n’a été restauré. |
| 769 | Record the restore. | Consigner la restauration. |
| 770 | 1 · Restored {n} duplicate copy.<br>2 · Restored {n} duplicate copies.<br>1 000 000 · Restored {n} duplicate copies. | 1 · {n} doublon restauré.<br>2 · {n} doublons restaurés.<br>1 000 000 · {n} doublons restaurés. |
| 771 | Restore from Activity to bring back the copies moved to the recovery folder.  | Utilisez la restauration dans Activité pour récupérer les copies déplacées vers le dossier de récupération.  |
| 772 | Activity shows how to bring back the copies this swap removed.  | La rubrique Activité indique comment récupérer les copies retirées par ce remplacement.  |
| 773 | {copies}: changed since you approved; not included. | {copies} : proposition modifiée depuis votre approbation et donc exclue. |
| 774 | 1 · {n} approved swap changed since you approved and is not included.<br>2 · {n} approved swaps changed since you approved and are not included.<br>1 000 000 · {n} approved swaps changed since you approved and are not included. | 1 · {n} remplacement modifié depuis votre approbation est exclu.<br>2 · {n} remplacements modifiés depuis votre approbation sont exclus.<br>1 000 000 · {n} remplacements modifiés depuis votre approbation sont exclus. |
| 775 | Approve the selected swaps (changes no file until you carry them out). | Approuver les remplacements sélectionnés. Aucun fichier ne change avant leur exécution. |
| 776 | Preview approved swaps and see which copies return or leave the Library. Activity shows how to bring back the copies that were removed. | Afficher les remplacements approuvés et les copies qui reviennent dans la bibliothèque ou la quittent. La rubrique Activité indique comment récupérer les copies retirées. |
| 777 | A swap batch can hold {limit} proposals. Start with a pilot or select rows. | Un lot accepte {limit} propositions. Commencez par un essai ou sélectionnez des lignes. |
| 778 | There are no waiting proposals in this pattern. Compare again. | Aucune proposition en attente pour ce modèle. Comparez à nouveau. |
| 779 | Nothing to carry out: no approved swap still applies (find swaps again). | Aucun remplacement approuvé ne s’applique encore. Relancez la recherche. |
| 780 | Preview the matching swaps and see which copies move to the recovery folder. | Afficher les remplacements correspondants et les copies qui rejoindraient le dossier de récupération. |
| 781 | 1 · paused with {n} swap left; Continue checks them again and asks you to confirm them<br>2 · paused with {n} swaps left; Continue checks them again and asks you to confirm them<br>1 000 000 · paused with {n} swaps left; Continue checks them again and asks you to confirm them | 1 · en pause, {n} remplacement restant. « Reprendre » le contrôle à nouveau et demande votre confirmation<br>2 · en pause, {n} remplacements restants. « Reprendre » les contrôle à nouveau et demande votre confirmation<br>1 000 000 · en pause, {n} remplacements restants. « Reprendre » les contrôle à nouveau et demande votre confirmation |
| 790 | The removal could not finish. | Impossible de terminer le retrait. |
| 791 | This window is read-only while {holder} writes. Take over writing to remove copies. | Cette fenêtre est en lecture seule pendant que {holder} écrit. Prenez la main sur l’écriture pour retirer les copies. |
| 792 | This window is read-only while {holder} writes. Take over writing to resume removing copies. | Cette fenêtre est en lecture seule pendant que {holder} écrit. Prenez la main sur l’écriture pour reprendre le retrait des copies. |
| 793 | Available when Full Auto finishes. | Disponible à la fin du mode automatique. |
| 797 | Exact-byte verification failed safely. | Échec de la vérification des octets sans dommage. |
| 801 | Available when Removing duplicate copies finishes. | Disponible à la fin du retrait des doublons. |
| 804 | Stale · file changed; refresh required | Périmé · fichier modifié, actualisation requise |
| 811 | No removal of duplicates can be undone now. | Aucun retrait de doublons ne peut être annulé pour le moment. |
| 1582 | Review eligible backups paused · {done} of {total} backup folders checked; Continue reads the records again and checks the rest | Examen des sauvegardes admissibles en pause · {done} dossiers de sauvegarde contrôlés sur {total}. « Reprendre » relit les relevés et contrôle les autres dossiers |
| 1583 | 1. Compress: in short steps you can pause or cancel; each step is checked before it is kept. | 1. Compression par petites étapes. Vous pouvez mettre le traitement en pause ou l’annuler. BeatNeat vérifie chaque étape avant de l’enregistrer. |
| 1584 | 2. Schedule: the smaller copy is made at the next start, while nothing can write. | 2. Planification : BeatNeat crée la copie réduite au prochain démarrage, pendant que toute écriture est bloquée. |
| 3385 | More irregular spots than the {format} you keep. | Plus d’irrégularités que la copie {format} conservée. |
| 3386 | Fails its built-in damage check, unlike the {format} you keep. | Son contrôle des dommages intégré échoue, contrairement à celui de la copie {format} conservée. |
| 3387 | Faults count before the bit rate in your settings. | Dans vos paramètres, les défauts comptent avant le débit. |
| 3388 | The bit rate counts before faults in your settings. | Dans vos paramètres, le débit compte avant les défauts. |
| 3389 | Its bit rate is too far below the highest one here, {rate} kbps. | Son débit est trop inférieur au plus élevé du groupe, {rate} kbps. |
| 3390 | Another copy here is better at this step: {step}. | Une autre copie du groupe est meilleure à cette étape : {step}. |
| 3391 | 1 · {n} irregular spot<br>2 · {n} irregular spots<br>1 000 000 · {n} irregular spots | 1 · {n} irrégularité<br>2 · {n} irrégularités<br>1 000 000 · {n} irrégularités |
| 3392 | Built-in check failed | Échec du contrôle intégré |

#### Activité

| Nº | Anglais | Traduction proposée |
| ---: | --- | --- |
| 816 | Restore only this chunk's files from their verified backups. The row's Undo restores every chunk of the run, newest first. | Restaurer uniquement les fichiers de cette partie depuis leurs sauvegardes vérifiées. L’annulation de la ligne restaure toutes les parties de l’opération, de la plus récente à la plus ancienne. |
| 817 | {detail} A confirmation follows. | {detail} Une confirmation suivra. |
| 818 | Undo this file with its tool's own Undo: the changed file goes to the recovery folder and the original is in its place again. A confirmation follows. | Annule pour ce fichier avec l’annulation propre à l’outil : le fichier modifié va dans le dossier de récupération et l’original reprend sa place. Une confirmation suit. |
| 819 | Move just this matching picture to the recovery folder after confirmation. | Déplace uniquement cette image correspondante vers le dossier de récupération, après confirmation. |
| 820 | Check the saved pictures and choose whether to undo the ones that still match. | Vérifiez les images enregistrées et choisissez s’il faut annuler l’enregistrement de celles qui correspondent encore. |
| 821 | Restore the original audio bytes recorded for this repair. A confirmation follows. | Restaurer les données audio d’origine enregistrées pour cette réparation. Une confirmation suivra. |
| 822 | Withdraw the approvals not applied yet; the proposals wait for a decision again. No file changes. | Retirer les approbations non encore appliquées. Les propositions sont de nouveau en attente d’une décision. Aucun fichier ne change. |
| 823 | Review the Undo for this song alone. Earlier audio repairs stay in place. | Vérifier l’annulation pour ce morceau uniquement. Les réparations audio antérieures sont conservées. |
| 824 | Preview these Review changes and put the files back newest first. | Prévisualiser ces changements de Vérification et restaurer les fichiers du plus récent au plus ancien. |
| 825 | Verify the current image and save a recovery copy. | Vérifier l’image actuelle et enregistrer une copie de récupération. |
| 826 | Restore and verify the previous image state. | Rétablir et vérifier l’état précédent de l’image. |
| 827 | Restore the artist image state from before this change. | Rétablir l’image de l’artiste dans son état antérieur à cette modification. |
| 828 | 1 · {n} change was interrupted and needs your choice.<br>2 · {n} changes were interrupted and need your choice.<br>1 000 000 · {n} changes were interrupted and need your choice. | 1 · {n} modification a été interrompue. Vous devez décider de la suite.<br>2 · {n} modifications ont été interrompues. Vous devez décider de la suite.<br>1 000 000 · {n} modifications ont été interrompues. Vous devez décider de la suite. |
| 829 | Check and resolve shows each file as it is now; Details lists each one. | « Contrôler et résoudre » affiche l’état actuel de chaque fichier. « Détails » les répertorie tous. |
| 830 | The changes of {names} were interrupted when BeatNeat stopped. | Les modifications de {names} ont été interrompues à l’arrêt de BeatNeat. |
| 831 | See each affected file as it is now and mark what BeatNeat can't prove as resolved. No file is changed. | Examinez l’état actuel des fichiers concernés et marquez comme résolus les cas que BeatNeat ne peut pas vérifier. Aucun fichier ne change. |
| 832 | Decide the affected files again in Review; a fresh decision is needed before any write. | Reprenez une décision dans Vérification pour les fichiers concernés. Une nouvelle décision est requise avant toute écriture. |
| 833 | The existing recovery: check each file and finish recording the change, or record that the original was never replaced. No media file is written. | Récupération habituelle. Vérifier chaque fichier et finir d’enregistrer la modification ou consigner que l’original n’a jamais été remplacé. Aucun fichier multimédia n’est modifié. |
| 834 | “{name}” was in the middle of {kind} when BeatNeat stopped. | À l’arrêt de BeatNeat, l’opération suivante était en cours sur « {name} » : {kind}. |
| 835 | Check each file still holds exactly what the Bulk Apply wrote. | Vérifier que chaque fichier contient encore exactement les données écrites lors de l’application par lot. |
| 836 | Check each file still holds exactly what Review wrote. | Vérifier que chaque fichier contient encore exactement les données écrites dans Vérification. |
| 837 | Record the counts and the files left on the batch's row in Activity. | Inscrire les totaux et les fichiers laissés tels quels sur la ligne du lot dans Activité. |
| 838 | Record each file's Undo in Activity. | Inscrire chaque annulation dans Activité, fichier par fichier. |
| 839 | Restore it from its verified backup through its own Undo, newest first. | Restaurer chaque fichier depuis sa sauvegarde vérifiée en annulant sa modification, du plus récent au plus ancien. |
| 840 | Each file's own Undo is recorded; approve and apply a file again in Review to write it again. | L’annulation est enregistrée pour chaque fichier. Pour le réécrire, approuvez à nouveau les modifications dans Vérification et appliquez-les. |
| 841 | Writing the covers waits for the running job to finish. | L’écriture des pochettes attend la fin de la tâche en cours. |
| 842 | Writing the covers is not available in Safe Mode. | Vous ne pouvez pas écrire de pochettes en mode sans échec. |
| 843 | Writing the covers waits for the tool's write to finish. | L’écriture des pochettes attend la fin de l’écriture de l’outil. |
| 844 | Undo waits for the running job to finish. | La restauration attend la fin de la tâche en cours. |
| 845 | Undo is not available in Safe Mode. | Vous ne pouvez pas annuler une modification en mode sans échec. |
| 846 | Undo waits for the tool's write to finish. | La restauration attend la fin de l’écriture de l’outil. |
| 847 | Undo waits for the running Undo to finish. | La restauration attend la fin de celle en cours. |
| 848 | Check the file or its absence and verify the saved copy. | Vérifier le fichier ou son absence, ainsi que la copie enregistrée. |
| 849 | Verify the folder and record the Undo in Activity. | Vérifier le dossier et inscrire l’annulation dans Activité. |
| 850 | Pause after the current file: the files put back so far stay put back, and the files left are kept, also when you close BeatNeat. Continue checks them again and asks you to confirm them. | Mettre en pause après le fichier en cours. Les fichiers restaurés le restent. BeatNeat garde la liste des fichiers restants même après fermeture. « Reprendre » les vérifie à nouveau et vous demande de confirmer. |
| 851 | Check the files the stopped Bulk Apply wrote again and confirm them. Declining keeps the Undo paused. | Vérifier à nouveau les fichiers écrits lors de l’application par lot interrompue et les confirmer. Si vous refusez, la restauration reste en pause. |
| 852 | An Undo restores one recorded change's files together (a chunked run, chunk by chunk): it can't hold part-way. | L’annulation restaure ensemble les fichiers d’une modification enregistrée, partie par partie si l’exécution est fractionnée. Elle ne peut pas être mise en pause en cours de route. |
| 853 | An Undo of one recorded change finishes in one piece so the files are never half restored, so it can't be cancelled part-way; a chunked run's Undo ends by itself at a refusal. | L’annulation d’une modification enregistrée se fait en une fois pour éviter toute restauration partielle. Vous ne pouvez pas l’interrompre en cours de route. Pour une exécution fractionnée, l’annulation s’arrête au premier refus. |
| 854 | This step writes one file with a backup and checks it. It can't pause or be cancelled part-way. Activity shows what can be undone. | Cette étape écrit un fichier avec une sauvegarde, puis le contrôle. Vous ne pouvez ni la mettre en pause ni l’annuler en cours de route. Activité indique ce qui peut être annulé. |
| 855 | Cover write cancelled. | Écriture de pochettes annulée. |
| 856 | The waiting covers changed. Open Activity again. | Les pochettes en attente ont changé. Rouvrez Activité. |
| 857 | {names}. Their tags were applied, but the cover their approval saved is not in the file yet (embedding was off, the window closed first, or a file failed). The covers stay saved. | {names}. Les tags ont été appliqués mais la pochette enregistrée lors de l’approbation n’est pas encore dans le fichier. L’intégration était désactivée, la fenêtre a été fermée avant la fin ou un fichier a échoué. Les pochettes restent enregistrées. |
| 858 | Back up each file, embed the cover and verify it, one file after the other. | Sauvegarder chaque fichier, intégrer la pochette et la vérifier, un fichier après l’autre. |
| 859 | The waiting covers or the write access changed meanwhile. Open Activity again. | Les pochettes en attente ou l’accès en écriture ont changé entre-temps. Rouvrez Activité. |
| 860 | No confirmed cover is waiting to be written. | Aucune pochette confirmée n’est en attente d’écriture. |
| 861 | Record each cover write in Activity. | Inscrire chaque écriture de pochette dans Activité. |
| 862 | Update the background server to confirm the cover backups. | Mettez à jour le serveur en arrière-plan pour confirmer les sauvegardes des pochettes. |
| 863 | Each cover write has its own Undo in Activity. | Vous pouvez annuler chaque écriture de pochette séparément dans Activité. |
| 864 | The write access changed meanwhile. Open Activity again. | L’accès en écriture a changé entre-temps. Rouvrez Activité. |
| 865 | {summary}. Undo restores the exact files and paths from verified backups. | {summary}. « Annuler la modification » rétablit exactement les fichiers et leurs chemins à partir des sauvegardes vérifiées. |
| 866 | Check the file is exactly as the conversion left it; a file changed since is refused. | Vérifier que le fichier est exactement tel qu’après la conversion. Un fichier modifié depuis est refusé. |
| 867 | Check the file is exactly as the leveling left it; a file changed since is refused. | Vérifier que le fichier est exactement tel qu’après la normalisation du volume. Un fichier modifié depuis est refusé. |
| 868 | Record the Undo in Activity and update the library. | Consigner l’annulation dans Activité et mettre à jour la bibliothèque. |
| 869 | The changed copy stays in the recovery folder. | La copie modifiée reste dans le dossier de récupération. |
| 870 | Check the file still matches the repaired file. | Vérifier que le fichier correspond toujours au fichier réparé. |
| 871 | Restore the recorded original bytes and verify the file. | Restaurer les octets d’origine enregistrés et vérifier le fichier. |
| 872 | Restore the newest eligible artwork transaction from its verified backup. | Restaurer la dernière modification de pochette réversible depuis sa sauvegarde vérifiée. |
| 873 | Restore every file in the newest eligible batch from verified backups. | Restaurer tous les fichiers du dernier lot réversible depuis les sauvegardes vérifiées. |
| 874 | Restore the newest eligible tag or path transaction from its verified backup. | Restaurer la dernière modification réversible de tags ou de chemin depuis sa sauvegarde vérifiée. |
| 875 | Restore every original path in the newest eligible rename transaction. | Restaurer tous les chemins d’origine du dernier renommage réversible. |
| 876 | Restores the exact verified pre-artwork backup after confirmation. | Après confirmation, restaure exactement la sauvegarde vérifiée antérieure au changement de pochette. |
| 877 | Restores every file in the latest committed batch after confirmation. | Restaure tous les fichiers du dernier lot enregistré après confirmation. |
| 878 | Restores the exact verified pre-Apply backup and original path after confirmation. | Après confirmation, restaure le chemin d’origine et la sauvegarde vérifiée exacte d’avant l’application. |
| 879 | Restores every original path after exact target and backup verification. | Restaure tous les chemins d’origine après vérification exacte des cibles et des sauvegardes. |
| 880 | Decisions and the steps of each change, in your local time. This list is a record: nothing here writes a file. | Décisions et étapes de chaque modification, à l’heure locale. Cette liste est un relevé : rien ici n’écrit de fichier. |
| 881 | Open the Recycle Bin from the Windows desktop. | Ouvrez la Corbeille depuis le Bureau Windows. |
| 882 | The write access changed, or another job is writing. Review Undo again. | L’accès en écriture a changé, ou une autre tâche est en train d’écrire. Vérifiez à nouveau l’annulation. |
| 883 | That change was undone already · nothing changed | Modification déjà annulée · aucun changement |
| 884 | The choice is no longer available. Check the folder again. | Ce choix n’est plus disponible. Vérifiez à nouveau le dossier. |
| 885 | That file was undone already · nothing changed | Modification déjà annulée pour ce fichier · aucun changement |
| 886 | The write access changed meanwhile. Check the folder again. | L’accès en écriture a changé entre-temps. Vérifiez à nouveau le dossier. |
| 887 | The group changed. Open Activity again. | Le groupe a changé. Rouvrez Activité. |
| 888 | Undo did not finish | Restauration inachevée |
| 889 | Nothing is left to undo. | Il ne reste aucune modification à annuler. |
| 890 | Nothing was undone. | Aucune modification n’a été annulée. |
| 891 | The changed file went to the recovery folder; the original is in its place. | Le fichier modifié est dans le dossier de récupération. L’original a repris sa place. |
| 892 | The write access changed meanwhile. Review the pictures again. | L’accès en écriture a changé entre-temps. Vérifiez à nouveau les images. |
| 893 | The Undo preview could not start. Try again. | Impossible de lancer l’aperçu de la restauration. Réessayez. |
| 894 | The original file was restored and verified. | Le fichier d’origine a été restauré et vérifié. |
| 895 | The files came back from their backups. | Les fichiers ont été restaurés depuis leurs sauvegardes. |
| 896 | The result could not be read. | Impossible de lire le résultat. |
| 897 | The written sidecar was moved to the recovery folder. | Le fichier annexe écrit a été déplacé vers le dossier de récupération. |
| 898 | That song was undone already · nothing changed | Modification déjà annulée pour ce morceau · aucun changement |
| 899 | Undo could not start. Check Activity and try again. | Impossible de démarrer la restauration. Consultez Activité et réessayez. |
| 900 | The write access changed meanwhile. Review Undo again. | L’accès en écriture a changé entre-temps. Vérifiez à nouveau l’annulation. |
| 901 | Check that the picture still matches the file that was written. | Vérifier que l’image correspond toujours au fichier écrit. |
| 902 | Verify the album folder and record the Undo in Activity. | Vérifier le dossier de l’album et inscrire l’annulation dans Activité. |
| 903 | Undo this album cover change. | Annuler cette modification de pochette d’album. |
| 904 | The picture selection changed. Review it again in Activity. | La sélection d’images a changé. Vérifiez-la à nouveau dans Activité. |
| 905 | Refresh cached covers in Tools &gt; Media servers &gt; Kodi after restoring or removing a picture. Scan the folder in Kodi to show an embedded picture again. | Après avoir restauré ou retiré une image, actualisez les pochettes en cache dans Outils &gt; Serveurs multimédias &gt; Kodi. Analysez le dossier dans Kodi pour réafficher une image intégrée. |
| 906 | No matching pictures to undo. | Aucune image correspondante à restaurer. |
| 907 | Review the remaining pictures in Activity. | Vérifiez les images restantes dans Activité. |
| 908 | 1 · Undid {done} of {n} picture.<br>2 · Undid {done} of {n} pictures.<br>1 000 000 · Undid {done} of {n} pictures. | 1 · Modification annulée : {done} sur {n} image.<br>2 · Modifications annulées : {done} sur {n} images.<br>1 000 000 · Modifications annulées : {done} sur {n} images. |
| 909 | No media write was attempted. | Aucune tentative d’écriture dans les fichiers multimédias. |
| 910 | 1 · {n} requires Review.<br>2 · {n} require Review.<br>1 000 000 · {n} require Review. | 1 · {n} nécessite une décision dans Vérification.<br>2 · {n} nécessitent une décision dans Vérification.<br>1 000 000 · {n} nécessitent une décision dans Vérification. |
| 911 | Check and resolve shows each file as it is now. No file was changed during this check. | « Contrôler et résoudre » affiche l’état actuel de chaque fichier. Aucun fichier n’a été modifié pendant ce contrôle. |
| 912 | Check the file is exactly as the repair left it; a file changed since is refused. | Vérifier que le fichier est exactement tel qu’après la réparation. Tout fichier modifié depuis est refusé. |
| 913 | Record the Undo in Activity and read the file's facts again. | Consigner l’annulation dans Activité et relire les informations du fichier. |
| 914 | The repaired file stays in the recovery folder. | Le fichier réparé reste dans le dossier de récupération. |
| 915 | See each affected file of the selected entries as it is now, and mark what BeatNeat can't prove as resolved. No file is changed. | Vérifiez l’état actuel des fichiers concernés par la sélection et marquez comme résolus les cas que BeatNeat ne peut pas vérifier. Aucun fichier ne change. |
| 916 | Check the files from older conversions, companion file changes and removals that stopped. Nothing is retried or changed. | Contrôler les fichiers des conversions, modifications de fichiers associés et retraits interrompus par le passé. Aucune opération n’est relancée, rien n’est modifié. |
| 917 | Check a file that was written already, and show its new state in Library and Review. No music file is changed. | Contrôle un fichier déjà écrit et affiche son nouvel état dans Bibliothèque et Vérification. Aucun fichier musical n’est modifié. |
| 918 | 1 · Opened {matched} of {n} affected file · nothing is written before you approve it again in Review<br>2 · Opened {matched} of {n} affected files · nothing is written before you approve them again in Review<br>1 000 000 · Opened {matched} of {n} affected files · nothing is written before you approve them again in Review | 1 · {matched} fichier ouvert sur {n} concerné · rien n’est écrit avant votre nouvelle approbation dans Vérification<br>2 · {matched} fichiers ouverts sur {n} concernés · rien n’est écrit avant votre nouvelle approbation dans Vérification<br>1 000 000 · {matched} fichiers ouverts sur {n} concernés · rien n’est écrit avant votre nouvelle approbation dans Vérification |
| 919 | Open the affected files in Review. Nothing is written before you approve it there. | Ouvre les fichiers concernés dans Vérification. Rien n’est écrit avant votre approbation. |
| 920 | 1 · For {n} selected item, BeatNeat can check the file and bring Library and Review up to date, or close a change that never wrote the file. No music file is changed.<br>2 · For {n} selected items, BeatNeat can check the files and bring Library and Review up to date, or close changes that never wrote a file. No music file is changed.<br>1 000 000 · For {n} selected items, BeatNeat can check the files and bring Library and Review up to date, or close changes that never wrote a file. No music file is changed. | 1 · Pour {n} élément sélectionné, BeatNeat peut contrôler le fichier et mettre à jour Bibliothèque et Vérification, ou clore une modification qui n’a jamais écrit le fichier. Aucun fichier musical n’est modifié.<br>2 · Pour {n} éléments sélectionnés, BeatNeat peut contrôler les fichiers et mettre à jour Bibliothèque et Vérification, ou clore des modifications qui n’ont jamais écrit de fichier. Aucun fichier musical n’est modifié.<br>1 000 000 · Pour {n} éléments sélectionnés, BeatNeat peut contrôler les fichiers et mettre à jour Bibliothèque et Vérification, ou clore des modifications qui n’ont jamais écrit de fichier. Aucun fichier musical n’est modifié. |
| 921 | Putting the file back can be undone in Activity. | Vous pouvez annuler la restauration du fichier dans Activité. |
| 922 | The verified copies stay in the recovery folder. | Les copies vérifiées restent dans le dossier de récupération. |
| 923 | Record the Undo in Activity. | Consigner l’annulation dans Activité. |
| 924 | Verify that the sidecar still matches the recorded write. | Vérifier que le fichier annexe correspond encore à l’écriture enregistrée. |
| 925 | Check the saved change and its backup. | Vérifier la modification enregistrée et sa sauvegarde. |
| 926 | Record the Undo in Activity. | Consigner l’annulation dans Activité. |
| 927 | Record both Undos in Activity. | Inscrire les deux annulations dans Activité. |
| 928 | Then undo each repair, newest first, through its own Undo: each checks the file is exactly its result before it puts the original back. | Annuler ensuite chaque réparation séparément, de la plus récente à la plus ancienne. Avant de restaurer l’original, chaque annulation vérifie que le fichier correspond exactement au résultat de la réparation. |
| 929 | Restore the file from the tag change's verified backup. | Restaurer le fichier depuis la sauvegarde vérifiée de la modification des tags. |
| 930 | Any audio repair made before this change stays in place. | Les réparations audio antérieures à cette modification sont conservées. |
| 931 | 1 · {n} queued Apply will wait in Approved when you reopen.<br>2 · {n} queued Applies will wait in Approved when you reopen.<br>1 000 000 · {n} queued Applies will wait in Approved when you reopen. | 1 · À la réouverture, {n} application en attente sera dans « Approuvés ».<br>2 · À la réouverture, {n} applications en attente seront dans « Approuvés ».<br>1 000 000 · À la réouverture, {n} applications en attente seront dans « Approuvés ». |
| 932 | 1 · {n} cover will wait in Review when you reopen.<br>2 · {n} covers will wait in Review when you reopen.<br>1 000 000 · {n} covers will wait in Review when you reopen. | 1 · À la réouverture, {n} pochette sera en attente dans Vérification.<br>2 · À la réouverture, {n} pochettes seront en attente dans Vérification.<br>1 000 000 · À la réouverture, {n} pochettes seront en attente dans Vérification. |
| 933 | Safe Mode · online lookup, automatic processing, and media writes are disabled | Mode sans échec · recherche en ligne, traitement automatique et écriture dans les fichiers multimédias désactivés |
| 934 | Check that each file is exactly as the trim left it. | Vérifier que chaque fichier est exactement tel qu’après le raccourcissement. |
| 935 | Record each Undo in Activity and read the file's facts again. | Inscrire chaque annulation dans Activité et relire les informations du fichier. |
| 936 | 1 · {n} song has its original file back.<br>2 · {n} songs have their original files back.<br>1 000 000 · {n} songs have their original files back. | 1 · {n} morceau a retrouvé son fichier d’origine.<br>2 · {n} morceaux ont retrouvé leur fichier d’origine.<br>1 000 000 · {n} morceaux ont retrouvé leur fichier d’origine. |
| 937 | The trimmed files stay in the backup folder. | Les fichiers raccourcis restent dans le dossier de sauvegarde. |
| 938 | Undo cancelled · nothing changed | Restauration annulée · rien n’a changé |
| 939 | Check each file is exactly as the change left it; a file changed since is refused. | Vérifier que chaque fichier est identique au résultat de la modification. Tout fichier modifié depuis est refusé. |
| 940 | Record the Undo in Activity, which keeps both. | Consigner l’annulation dans Activité, qui conserve les deux. |
| 941 | Put the verified copy from before the change back in place and verify it. | Remettre en place la copie vérifiée d’avant la modification et la vérifier à nouveau. |
| 942 | 1 · {n} file came back from its verified backup.<br>2 · {n} files came back from their verified backups.<br>1 000 000 · {n} files came back from their verified backups. | 1 · {n} fichier a été restauré depuis sa sauvegarde vérifiée.<br>2 · {n} fichiers ont été restaurés depuis leurs sauvegardes vérifiées.<br>1 000 000 · {n} fichiers ont été restaurés depuis leurs sauvegardes vérifiées. |
| 943 | The files came back from their verified backups. | Les fichiers ont été restaurés depuis leurs sauvegardes vérifiées. |
| 944 | The Undo stays in Activity too; the files' backups stay until backup cleanup. | L’annulation reste aussi dans Activité. Les sauvegardes des fichiers sont conservées jusqu’à leur nettoyage. |
| 3264 | 1 · Kodi forgot {n} picture<br>2 · Kodi forgot {n} pictures<br>1 000 000 · Kodi forgot {n} pictures | 1 · Kodi a oublié {n} image<br>2 · Kodi a oublié {n} images<br>1 000 000 · Kodi a oublié {n} images |
| 3265 | 1 · Gave back {n} approval<br>2 · Gave back {n} approvals<br>1 000 000 · Gave back {n} approvals | 1 · {n} approbation rétablie<br>2 · {n} approbations rétablies<br>1 000 000 · {n} approbations rétablies |
| 3649 | Nothing to clear: no interrupted-stage copy can be cleared now. | Aucune copie interrompue ne peut être retirée pour le moment. |
| 3650 | Nothing to clear: the backup folder has no interrupted-stage copies. | Le dossier de sauvegarde ne contient aucune copie interrompue. |
| 3651 | Available when the cleanup check finishes. | Disponible après la vérification. |
| 3652 | Clearing copies is off in Safe Mode. | Retrait désactivé en mode sans échec. |
| 3653 | There is no interrupted-copies cleanup to cancel. | Aucun nettoyage à annuler. |
| 3654 | The cleanup could not finish. | Le nettoyage n’a pas abouti. |
| 3655 | Could not update the cleanup. {detail} | Impossible d’actualiser le nettoyage. {detail} |
| 3656 | The preview could not be completed: {detail} | Aperçu impossible : {detail} |
| 3666 | Available after restarting outside Safe Mode. | Disponible après redémarrage hors mode sans échec. |
| 3667 | Choose a recovery entry to check. | Choisissez une entrée à vérifier. |
| 3668 | This recovery entry is already resolved. | Cette entrée est déjà résolue. |
| 3669 | There are no files to open in Review. | Aucun fichier à ouvrir dans Vérification. |
| 3707 | Available when the running recovery folder check finishes. | Disponible après vérification du dossier de récupération. |
| 3708 | Freeing recovery space is off in Safe Mode. | Libération d’espace désactivée en mode sans échec. |
| 3709 | Nothing to free with this choice. | Aucun espace à libérer avec ce choix. |
| 3710 | The preview could not be completed: {detail} | Aperçu impossible : {detail} |
| 3711 | Recovery space cleanup could not finish | Nettoyage de récupération inachevé |

## 2. Autres textes par page (16365)

| Page | Nombre |
| --- | ---: |
| [Accueil](../fr.po) | 682 |
| [Vérification](../fr.po) | 1941 |
| [Bibliothèque](../fr.po) | 1450 |
| [Doublons](../fr.po) | 1004 |
| [Activité](../fr.po) | 856 |
| [Outils](../fr.po) | 6925 |
| [Statistiques](../fr.po) | 1244 |
| [Paramètres](../fr.po) | 1079 |
| [Installation](../fr.po) | 386 |
| [Mode automatique](../fr.po) | 158 |
| [Arrivée](../fr.po) | 4 |
| [Menus, fenêtres et aide](../fr.po) | 636 |
