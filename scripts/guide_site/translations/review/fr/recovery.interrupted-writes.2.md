- **Fichier impossible à restaurer** (0.8.65). Le message du lot et sa ligne dans Activité
  indiquent le fichier et la raison de l’échec. La ligne consacrée à l’annulation pour ce
  fichier garde la trace de l’étape qui a échoué.
- **Écritures interrompues avant le remplacement.** Si le fichier contient toujours exactement
  ses octets d’origine et que sa sauvegarde contient les mêmes octets (ou n’existe pas), Activité indique
  **Interrompu avant le remplacement**. Au prochain démarrage ou avec **Rapprocher l’inventaire**,
  BeatNeat consigne que le remplacement n’a pas eu lieu. Vous pouvez de nouveau appliquer la
  modification approuvée. Il en va de même pour les écritures de pochettes, pour une écriture
  interrompue pendant la copie de sauvegarde et pour une annulation interrompue avant la fin de
  la copie. BeatNeat met la copie inachevée de côté et vous pouvez relancer l’écriture ou
  l’annulation. Si l’annulation d’une modification de pochette s’est arrêtée en cours de copie,
  BeatNeat procède ainsi quand le fichier correspond toujours exactement à la pochette écrite.
- **Écritures remplacées.** Si le fichier a changé depuis et qu’une écriture ultérieure sur le
  même fichier a abouti, Activité indique **Remplacé par une écriture ultérieure**.
  La commande **Rapprocher l’inventaire** clôt l’ancienne entrée. La sauvegarde reste à sa place.
- **Écriture remplacée après la préparation d’une copie.** Une écriture peut s’interrompre après la préparation
  de sa copie, juste avant sa mise en place ou, dans le cas d’une pochette, pendant la remise
  en place de l’original. Si, après la détection de l’interruption au démarrage suivant,
  une autre écriture sur le même fichier est partie exactement des octets d’origine, c’est que
  la modification interrompue n’a pas persisté. Activité indique **Remplacé par une écriture ultérieure**.
  Le prochain démarrage ou la commande **Rapprocher l’inventaire** clôt l’écriture interrompue.
  Dans le cas d’un renommage, le nouveau nom doit être libre ou correspondre au fichier que
  l’écriture ultérieure y a déplacé. Si la copie achevée de l’écriture interrompue est encore
  présente, BeatNeat la déplace dans le sous-dossier `interrupted-stage` du dossier de récupération.
  Un fichier désigné à la fois par son lecteur réseau mappé (`M:\Music\...`) et par son chemin
  réseau (`\\nas\music\Music\...`) compte pour un seul fichier.
- **Copies restantes.** BeatNeat ne supprime une copie masquée `.<file name>.rollback` placée
  à côté du fichier que si elle contient exactement les octets d’origine, qui restent dans la
  sauvegarde. Il laisse toute autre copie en place. Une copie masquée inachevée n’est jamais
  supprimée. BeatNeat la déplace dans le sous-dossier `interrupted-stage\<operation id>` du
  dossier de récupération, avec un fichier `receipt.json` qui en explique la provenance.
  Retirez ce sous-dossier quand vous n’en avez plus besoin.
- Sous Linux et macOS, BeatNeat revérifie toute copie restante dans un dossier privé avant de
  la retirer. Si un autre fichier prend l’ancien nom, BeatNeat n’y touche pas. Si BeatNeat
  s’arrête entre-temps, le démarrage suivant rend à la copie son ancien nom ou termine le
  retrait. Si le lecteur ne permet pas de créer un dossier privé, examinez la modification
  interrompue dans **Activité**.
  Dans un dossier Windows partagé avec un conteneur Linux, BeatNeat doit parfois fermer le
  fichier et le rouvrir après l’avoir déplacé. BeatNeat vérifie qu’il s’agit du même fichier
  et que son contenu est identique. Si le disque ne permet pas d’identifier le fichier,
  BeatNeat le laisse en place.
- **Fichiers dans un dossier masqué.** Quand rien ne prouve à qui sont les fichiers d’un dossier
  `.beatneat-recovery-…` ou `.convert-…`, BeatNeat les y laisse. Le démarrage suivant nomme ce
  dossier une fois. **Activité** indique tous les emplacements, y compris les dossiers non
  vérifiés et les fichiers remis en place ou mis de côté. Si une copie doit rester sur place,
  BeatNeat la laisse dans le même dossier au prochain démarrage. Rebranchez les disques et vérifiez
  l’espace du dossier de récupération. L’analyse retrouve aussi les anciens dossiers.
  Comparez les fichiers à vos morceaux avant tout déplacement ou suppression.
  Un fichier à son ancien emplacement peut être incomplet.
- Si les octets d’un fichier ne correspondent ni à l’écriture approuvée ni à l’original,
  ce fichier reste à l’état **Récupération requise**.

BeatNeat revérifie les anciennes entrées **Récupération requise** à partir du point de contrôle
initial de chaque transaction. Un changement limité à l’horodatage sous Windows ou sur un partage
SMB n’est accepté que si la taille exacte du fichier et son empreinte SHA-256 correspondent
toujours. En cas de doute sur le contenu, l’opération reste bloquée et aucun fichier n’est
modifié. Pour les entrées restantes, **Appliquer** ou **Approuver et appliquer maintenant…**
enregistre une nouvelle autorisation immuable pour la proposition actuelle et lance une
transaction distincte. Les éléments de preuve de la récupération précédente restent disponibles
dans Activité.
