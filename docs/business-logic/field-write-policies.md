# Field write policies

**[How BeatNeat works](../business-logic.md) > [Naming, artwork, duplicates and Plex](../business-logic.md#naming-artwork-duplicates-and-plex)** · Field write policies

A collector who curates some fields by hand can set a standing policy per field once, instead of
choosing **Keep current** on every proposal. The rules are in `domain/field_policies.py`.

## The policies

Each managed field (title, artist, album, date, genre, composer, producer, publisher) has one
setting, `field_policy_<field>`:

| Policy | What a proposal may do | Example |
|---|---|---|
| Propose changes (default) | Change the field as research proposes; today's behaviour | Chicago "If You Leave Me Now": "Greatest Hits" becomes "Chicago X" |
| Fill only if empty | Write a value only where the file has none; a junk genre counts as none | An empty composer gets "David Paich; Jeff Porcaro"; "Paich" is kept |
| Strong evidence only | Change it only with a certain recording match and, for the release fields, a certain release match | A genre from a likely (reissue) release match is kept |
| Never change | Keep the file's value, whatever is proposed | "Soft Rock" stays "Soft Rock" |

- The identity fields are title, artist and composer: strong evidence is a certain recording match.
- The release fields are album, date, genre, producer and publisher: they also need a certain
  release match.
- The same value in another letter case, with other spacing or with look-alike punctuation counts
  as unchanged, as Keep current does.
- `field_policy_reviewer_values` says whether a value you type yourself is written (`exempt`, the
  default) or covered too (`apply`).

## Where they apply

- **Review**: a kept field shows the file's value, its Keep current checked and disabled, saying
  "kept by your field policy" and which policy. `review.queue.list` items carry
  `field_policy_kept`.
- **Approvals**: every approval keeps the field, whatever the route: one row, Approve All, bulk
  approvals, reviewer decisions, Full Auto and tranche jobs.
- **Apply**: the Apply preview refuses a write that would change a kept field (`write_refusal`
  reason `field_policy`, with each field). An approval made before the policy changed is approved
  again to keep the field. A bulk Apply leaves such a file out.
- **The automatic rewrites** (genre repair, artist-name unification, credits and release-ID
  repairs) leave out a file whose write would change a field under Never change, or change a value
  the file has under Fill only if empty (`field_policy`). They apply rules you chose, so Strong
  evidence only does not hold them back.

## Albums stay whole

- An album a policy keeps keeps its date too: the proposed date belongs to the album research
  chose.
- An album change whose date a policy keeps is **held**: the track waits for Review instead of a
  half-written album. Full Auto's hold reason is `field_policy_hold`; Approve All leaves it
  (`skipped_field_policy_holds`); a one-row approval asks to keep the album.
- With Keep current on the album, the other fields are written.

The rule-conflict check (`settings.conflicts`) names the rules a policy overrides: the album
write's original-date frames, the junk-genre rule and the artist spelling rules.
