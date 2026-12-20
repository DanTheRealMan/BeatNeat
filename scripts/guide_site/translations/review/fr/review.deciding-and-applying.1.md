## Décider et appliquer

**Décidez rapidement et appliquez les modifications par lots.** Approuvez les propositions qui vous conviennent.
Les modifications attendent dans la barre ambrée au bas de Vérification jusqu’à ce que vous les appliquiez ensemble.
Par défaut, BeatNeat demande votre confirmation avant d’écrire.

**La colonne de droite** présente la proposition sélectionnée. La fiche **Proposition**
contient la rubrique **Pourquoi cette proposition ?**, repliée sous l’en-tête. La fiche des
décisions, en dessous, rassemble toutes les décisions possibles. Rien n’est écrit dans les
fichiers à ce stade. L’infobulle de chaque bouton indique sa touche (« Approuver (A) »).
La touche `?` affiche dans l’aide la liste de toutes les touches regroupées par tâche.

| Commande | Touche | Fonction |
|---|---|---|
| **Approuver** | `A` | Enregistre votre décision. Si plusieurs lignes sont sélectionnées, la commande approuve leurs propositions actuellement les mieux classées en une seule transaction, après vérification préalable. L’application de bureau qui détient l’accès en écriture enregistre la pochette sélectionnée avec l’approbation et l’intègre lors de l’application des modifications (voir [Conserver les valeurs actuelles](#keep-current-choices)). Vous pouvez approuver à nouveau une ligne approuvée lorsque des valeurs nouvellement affichées ou une pochette sélectionnée permettent une nouvelle action. Cette approbation ajoute une décision immuable et laisse la précédente dans Activité. |
| **Approuver ▾ > Approuver et appliquer maintenant…** | | Approuve la sélection et lance l’application des changements. Par défaut, BeatNeat demande confirmation avant d’écrire. |
| **Approuver ▾ > Modifier les valeurs proposées…** | `C` | Permet de modifier directement la proposition sélectionnée et d’ajouter des éléments de preuve à l’appui de vos valeurs. |
| **Garder tel quel** | `K` | Conserve les tags actuels. Les propositions candidates sont mises de côté et le morceau reste sans solution sous **Conservées**. Pour une sélection multiple, la même décision s’applique à l’ensemble des morceaux sélectionnés ou à aucun, dans les limites prévues. Dans **Paramètres > Identification et recherche > Vérification > The K key in Review (La touche K dans Vérification)**, vous pouvez aussi affecter `K` au retour à la proposition précédente, comme avant la version 0.8.58. |
| **Passer** | `S` | Laisse la proposition pour plus tard (elle attend sous **Passées** pour cette session) et sélectionne la prochaine proposition plus bas qui demande encore une décision. Une proposition approuvée mais pas encore écrite reste incluse dans la prochaine application des modifications. Passer vous demande si vous souhaitez l’en retirer avec **Annuler la décision** (`U`). Dans la barre des actions groupées, **Passer les N** passe les propositions sélectionnées qui attendent une décision, indique combien sont approuvées et garde ces dernières sélectionnées pour **Annuler la décision**. |
| **Indices (E)** | `E` | Ouvre ou ferme le volet des indices depuis l’en-tête de la proposition. |
| **Plus** | | Propose **Appliquer les modifications sélectionnées…**, **Rename only… (Renommer uniquement…)** et **Remove files… (Retirer les fichiers…)** pour la sélection, **Vérifier en tant qu’album…**, **Relancer la recherche**, l’analyse du groupe d’albums, **Revérifier les albums sélectionnés**, **Recheck all original albums (Revérifier tous les albums d’origine)**, **Recheck filename conflicts (Revérifier les conflits de noms de fichiers)**, **Mettre de côté les propositions sélectionnées (N)**, le menu des décisions de vérification, l’annulation individuelle ou par lot et **Activity & Undo (Activité et annulation)**. |

`J` passe à la proposition suivante, `P` revient à la précédente et `/` lance une recherche dans
la liste. Consultez la liste complète des [Raccourcis de Vérification](#review-keys).

**Plusieurs lignes.** Sélectionnez au moins deux propositions pour faire apparaître une barre
flottante au-dessus de la liste. Elle indique par exemple « 5 sélectionnés ·
**Approuver les 5** · **Garder les 5 tels quels** · **Passer les 5** · **Vérifier en tant qu’album…** · **✕** ». La commande Vérifier en tant qu’album…
est disponible en mode album. **✕** efface la sélection. La colonne de droite présente alors
une synthèse de la sélection à la place d’une seule proposition. Elle indique ce que toutes
modifieraient (« Shared by all 5 » (commun aux 5)), leurs différences, le nombre de propositions
fiables et celles qui demandent votre attention, avec les motifs. Si certaines concordent et
d’autres non, **Approve the 4 that agree (Approuver les 4 propositions concordantes)** sélectionne
et approuve celles qui concordent. Les autres attendent votre décision.

Dans Paramètres, le réglage **Album agreement in Review (Concordance des albums dans Vérification)**
se trouve sous **Vérification > Advanced (Avancé)**. Par défaut, plus de la moitié
des morceaux sélectionnés doivent proposer le même album. En cas d’égalité, la commande
**Approve the N that agree (Approuver les N propositions concordantes)** est indisponible et
Vérification en explique la raison. Pour relever le seuil, choisissez **Two thirds (Deux tiers)**,
**Three quarters (Trois quarts)** ou **All tracks (Tous les morceaux)**. La sélection habituelle
et les actions par morceau restent disponibles.

`U` **annule la décision**. Une approbation qui n’a pas encore donné lieu à une écriture repasse
en attente. Les propositions candidates réapparaissent (les valeurs saisies par la personne qui
vérifie restent de côté). La décision d’approbation demeure dans Activité mais n’autorise plus
l’application des modifications. Rien n’est écrit. Depuis le terminal, l’API HTTP ou MCP,
utilisez `review.unapprove`.

**La barre d’application des modifications.** Tant qu’il reste des modifications approuvées
mais pas encore écrites, une barre ambrée s’affiche au bas de Vérification. Elle indique par
exemple « 3 modifications prêtes à appliquer », les éléments concernés (« Tags de 3 fichiers ·
1 fichier à renommer · 2 fichiers à déplacer vers leurs dossiers d’album ») et propose **Vérifier
la sélection (3)** (état Approuvées, qui limite la liste aux modifications approuvées) et
**Appliquer 3 modifications…**, également accessible par `Ctrl+Enter`. C’est la seule zone
ambrée de Vérification. Avec l’option **Sauvegarde complète du fichier · Recommandé** (par défaut), vous pouvez annuler le lot terminé en entier dans Activité.
Si seuls certains fichiers ont encore leur sauvegarde, annulez ces modifications une par une dans Activité.

- Un clic permet d’appliquer jusqu’à 256 modifications approuvées. Au-delà, la barre indique
  « par lots de 256 » et reste affichée pour les modifications restantes. Si un lot s’arrête,
  Activité indique quelles modifications restent écrites.
- Une seule modification approuvée suit la procédure d’application à un morceau, qui écrit
  aussi la pochette approuvée.
- Après un lot, les pochettes enregistrées avec les approbations sont intégrées, à raison d’une
  écriture de pochette vérifiée par fichier. La ligne d’état les compte. Activité permet de les annuler
  si les sauvegardes sont conservées.
- Si une autre écriture est en cours, si le mode sans échec est actif ou si les lignes sont
  antérieures à la dernière modification, Appliquer est désactivé et son infobulle explique
  pourquoi.

Si le serveur d’automatisation détient l’accès en écriture, Approuver enregistre la pochette
choisie par son intermédiaire. La confirmation de la commande principale Appliquer pour les
propositions sélectionnées et celle d’Appliquer dans Vérification sur navigateur répertorient
les pochettes enregistrées. Le serveur écrit chaque pochette confirmée après les tags.
Vous pouvez annuler cette écriture dans Activité si la sauvegarde a été conservée. Si vous préférez une autre pochette
affichée dans Vérification, approuvez-la avant de l’appliquer. Si la case **Conserver cette
pochette** est cochée lorsque vous cliquez sur Appliquer, le serveur conserve la pochette
actuelle et retire le choix enregistré pour ce morceau. Si l’intégration des pochettes est
désactivée ou si aucun dossier de sauvegarde n’a été choisi, la confirmation explique pourquoi
l’image reste enregistrée. Depuis une fenêtre en lecture seule, la barre d’application des
modifications, l’application par lot, Tout approuver et Annuler la modification utilisent le
plan confirmé du serveur chargé de l’écriture. Le serveur indique la progression de la tâche et
en conserve le résultat à la fermeture de la fenêtre. Ouvrez Activité pour retrouver cette tâche
et son compte rendu.
