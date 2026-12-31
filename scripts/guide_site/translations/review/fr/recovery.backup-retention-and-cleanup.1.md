## Conservation et nettoyage des sauvegardes

Vous décidez toujours vous-même quand retirer les anciennes sauvegardes. Le nettoyage ne se
déclenche jamais à heure fixe ni lors de l’enregistrement des paramètres.

La commande **Libérer de l’espace de récupération…** se trouve dans
Paramètres > Sauvegarde et récupération, sous
**Espace occupé par les sauvegardes**. Elle retire les sauvegardes des
anciennes modifications, une page à la fois.

1. Choisissez l’ancienneté des modifications avec **Modifications datant de plus de**.
   La valeur initiale est la durée de conservation des sauvegardes. Choisissez ensuite ce que
   vous voulez retirer. Avec
   **Uniquement les sauvegardes devenues inutiles pour l’annulation · Recommandé**,
   l’option par défaut à chaque lancement, seules les sauvegardes des modifications qui ont échoué,
   ont fait l’objet d’un retour à l’état précédent ou ont déjà été annulées sont concernées.
   Toute modification que vous pouvez encore annuler garde sa sauvegarde. Avec
   **Retirer aussi les sauvegardes permettant d’annuler les anciennes modifications**,
   vous ne pourrez plus annuler ces modifications. Ce choix n’est jamais mémorisé et rien ne le
   fait à votre place.
2. **Aperçu** lit le plan en arrière-plan. Vous voyez la date limite, le nombre de
   modifications dont les sauvegardes seront retirées, le nombre de fichiers et d’octets concernés,
   l’espace récupérable, les conséquences pour l’annulation et la destination des sauvegardes.
   L’aperçu indique aussi combien d’anciennes sauvegardes il restera à traiter la prochaine fois
   (au plus 10 000 modifications par opération, les plus anciennes d’abord). Avec l’option recommandée,
   il indique combien d’anciennes modifications gardent leurs sauvegardes parce qu’elles sont
   encore nécessaires à l’annulation.
3. **Libérer N GiB…** demande une seule confirmation de type « remove », revérifie
   chaque fichier prévu et ne retire que ces fichiers. Les sauvegardes d’un dossier local vont
   dans la Corbeille de Windows. Sur un partage réseau, la Corbeille de Windows ne peut pas les
   recevoir. Elles sont donc retirées du dossier de récupération. Le NAS peut les conserver dans
   sa propre corbeille jusqu’à ce que celle-ci soit vidée. La fenêtre indique le dossier
   `@Recycle` du partage si elle le trouve. L’espace peut ne se libérer qu’une fois cette
   corbeille vidée.

Les trois outils de nettoyage refont les vérifications quand vous confirmez. Si un lot a démarré
depuis l’aperçu et nécessite encore l’une de ces sauvegardes, rien n’est retiré. Relancez l’aperçu
pour voir ce qui peut être retiré.

Deux autres outils permettent de nettoyer les sauvegardes.
**Examiner les sauvegardes admissibles…** supprime définitivement
les sauvegardes concernées.

1. **Examiner les sauvegardes admissibles…** lance une simulation en
   lecture seule. Elle exclut les transactions récentes, incomplètes, à récupérer ou encore
   annulables et indique le nombre exact d’opérations, de fichiers et d’octets.
2. Une deuxième demande de confirmation, en ambre, apparaît. Au moment de la confirmation,
   BeatNeat revérifie tout le plan, refuse les liens et les points d’analyse Windows et s’arrête
   sans rien changer si l’un des fichiers prévus a changé.
3. Le nettoyage ne supprime que les fichiers précis appartenant aux transactions concernées
   et les dossiers d’opérations qui se retrouvent alors vides.

**Vous pouvez mettre la simulation en pause et la reprendre.** Sur une grande bibliothèque,
elle prend du temps. La lecture du journal a pris de 17 à 20 s pour 241 000 transactions.
La vérification d’une page de dossiers (jusqu’à 10 000) a pris quelques secondes de plus sur
un disque local et davantage sur un partage réseau.

- **Mettre en pause** interrompt la simulation avant le lot de sauvegardes suivant, une fois
  le journal lu. La liste des dossiers vérifiés et de ceux qui restent à vérifier est conservée
  sur disque, même si vous fermez BeatNeat. La barre d’activité indique où la simulation s’est
  arrêtée (« N sur M dossiers de récupération traités »).
- **Reprendre** relit le journal pour mettre le plan à jour et ne vérifie que les dossiers
  restants. Vous pouvez aussi choisir **Examiner les sauvegardes admissibles…**,
  qui propose **Reprendre à N sur M** ou **Recommencer**. Le plan est le même que si la
  simulation n’avait pas été interrompue et la suppression exige toujours votre confirmation.
- **Annuler…** vous demande d’abord confirmation puis oublie quels dossiers ont été vérifiés.
  La simulation n’a rien modifié. Il n’y a donc rien à restaurer.
- Si le dossier de récupération ou la valeur de **Durée de conservation en jours**
  a changé depuis la mise en pause, la commande Reprendre vous le signale et la simulation reste
  en pause. **Recommencer** relance l’examen avec le nouveau paramètre.

Si aucune sauvegarde n’a dépassé la durée de conservation, le message d’état distingue ce résultat
de celui de **Tout effacer**. La règle de conservation préserve les éléments encore
nécessaires à l’annulation. Tout effacer retire délibérément la possibilité d’annuler
toutes les transactions terminées dont les sauvegardes peuvent être retirées sans risque. Le
message indique séparément le nombre de dossiers, de fichiers et d’octets qui peuvent être
retirés et ceux qui restent protégés.
