**Toute pochette que vous approuvez est enregistrée.** La commande Approuver enregistre la
pochette choisie avec l’approbation, dans l’application de bureau ou par l’intermédiaire du
serveur qui détient l’accès en écriture. L’image reste disponible après une actualisation ou un
redémarrage.

- Dans la colonne État, la ligne indique **Approuvé · Pochette** ou
  **Approuvé · Pochette uniquement** si aucun tag ne change.
- Lorsque vous sélectionnez à nouveau la ligne, la pochette enregistrée s’affiche comme approuvée,
  avec sa taille.
- Lorsque la commande Appliquer demande confirmation, elle indique la pochette enregistrée qu’elle peut écrire.
  Que vous appliquiez les modifications individuellement, par lots ou en file d’attente, cette
  pochette peut être écrite après les tags, y compris via le serveur ou le navigateur. Avec
  l’option **Sauvegarde complète du fichier · Recommandé** (par défaut), vous pouvez annuler l’écriture de la
  pochette dans Activité. Si la commande Appliquer supprime un champ, BeatNeat conserve la
  sauvegarde de la pochette enregistrée pour ce morceau, même avec l’option **Historique de la base uniquement (les modifications du fichier ne peuvent plus être annulées après validation)**.
- Les pochettes sont écrites à la fin de l’application des modifications, même pendant la mise
  à jour de Plex, une recherche ou la recherche d’autres pochettes. Si la recherche ou le
  traitement de la bibliothèque lit un morceau à ce moment précis, ce morceau attend la fin de la
  lecture. Les pochettes des autres morceaux sont écrites entre-temps. Si le contrôle au démarrage
  a lui aussi repéré la pochette en attente, il l’ignore une fois que la commande Appliquer l’a
  écrite.
- Une pochette qui ne peut pas encore être écrite reste enregistrée. La colonne État
  indique **Appliqué · Pochette en attente**. L’écriture a lieu dès que
  la tâche qui la bloque se termine, quel que soit le temps nécessaire. Si BeatNeat a été fermé
  avant la fin ou si l’écriture a échoué, les pochettes confirmées par la commande Appliquer sont
  écrites au prochain démarrage. Activité répertorie toutes les pochettes encore en attente avec
  la commande **Écrire maintenant…** (voir [Activité](activity-undo-and-recovery.md#activity)).
  Une pochette enregistrée après l’aperçu d’Appliquer attend que vous utilisiez cette commande et
  confirmiez l’écriture.
- La règle définie pour la pochette dans **Règles d’écriture des champs**,
  dans Paramètres, s’applique ici aussi. Avec **Ne jamais modifier**, ou avec
  **Remplir uniquement si vide** lorsque le fichier a déjà une pochette, la
  pochette enregistrée reste en attente et la ligne d’état en indique la raison.
- C’est l’état de la case **Conserver cette pochette** au moment où vous cliquez sur Appliquer
  qui compte. Si elle est cochée, la pochette enregistrée est retirée et le fichier garde la sienne.
- Si un fichier a disparu ou a changé depuis l’application des modifications, il ne reçoit pas la
  pochette. La ligne d’état en indique la raison et les autres pochettes sont écrites.
- Si les sauvegardes ont été conservées, BeatNeat vérifie le fichier lors de l’annulation et
  restaure la pochette, les tags et le nom de fichier précédents. Utilisez **Annuler la dernière
  modification de tags ou
  de chemin** tant que la fenêtre reste ouverte, ou **Annuler la modification…** dans Activité
  après un redémarrage. Pour un lot dont toutes les sauvegardes ont été conservées, utilisez le
  bouton d’annulation sur la ligne du lot dans Activité. S’il y a plusieurs modifications,
  le bouton **Annuler les N modifications…** en indique le nombre. Avant de retirer la première pochette
  enregistrée, BeatNeat vérifie les fichiers et les sauvegardes de tous les morceaux. Si un
  changement survient après ces contrôles et que l’annulation s’interrompt, le message indique les
  morceaux dont la pochette a déjà été restaurée.
  La pochette enregistrée reste disponible. Elle ne sera utilisée que si vous la sélectionnez
  lors d’une nouvelle approbation. La ligne indique **Annulé · pochette conservée** ou **Annulé**
  en l’absence de pochette enregistrée.
- **Annuler la décision** retire la pochette enregistrée en même temps que l’approbation. Une
  nouvelle approbation avec la case **Conserver cette pochette** cochée retire aussi cette pochette.
- Si seul l’aperçu de la pochette a été chargé, la commande Approuver enregistre les tags
  immédiatement et télécharge l’image ensuite. Vous pouvez continuer à prendre des décisions
  entre-temps. La barre d’activité affiche **Enregistrement de la pochette choisie** avec la
  commande Annuler. Une fois la pochette enregistrée, la ligne indique **Approuvé · Pochette**. Si
  le téléchargement de l’image n’aboutit pas dans les 60 secondes
  ou si vous l’annulez, la ligne d’état indique que la pochette n’est pas enregistrée.
  Sélectionnez-la à nouveau lorsque sa source répond. Si le serveur d’automatisation détient
  l’accès en écriture et que l’image lui avait déjà été envoyée, la fenêtre demande au serveur
  s’il l’a enregistrée et vous indique le résultat. Si les modifications du morceau ont été
  appliquées entre-temps, l’image attend que vous choisissiez **Écrire maintenant…**.
- Les autres morceaux en attente du même album se voient proposer cette pochette s’ils n’en ont
  pas ou si leur album change, même après un redémarrage. Chaque morceau nécessite toujours
  votre approbation.
