# MPEG Layer II files

**[Album choice rules](../album-choice-rules.md) > [Rules by topic](../album-choice-rules.md#rules-by-topic)** · Previous: [Approved copies, twins and contradictions](approved-copies-twins-and-contradictions.md) · Next: [The accuracy engine](the-accuracy-engine.md)

| Rule | What it does | Setting (default) | Alternatives |
|---|---|---|---|
| MPEG Layer II under .mp3 | MPEG Layer II audio under an .mp3 name is converted to MP3. | `mp2_in_mp3_container` (`convert_to_mp3`) | `rename_to_mp2`: the file is renamed to .mp2. `report`: the file is only reported. |

This rule concerns a file's container, not an album choice, so no precedence tier names it. The
conversion produces a verified MP3 at `mp2_conversion_bitrate` (`cbr_320` by default; `match_source`
or `vbr_v0`), keeps the tags and the cover, keeps the original in managed recovery and can be
undone; a file that cannot be converted is renamed to .mp2. The setting is in Settings > Audio and formats > Formats and conversion;
[Settings in detail](../business-logic.md#settings-in-detail) explains it. Example: an MPEG-1 Layer II
file named .mp3 becomes a 320 kbps MP3 with its tags and cover, and can then take the tags a review
decided for it.

**[Album choice rules](../album-choice-rules.md) > [Rules by topic](../album-choice-rules.md#rules-by-topic)** · Previous: [Approved copies, twins and contradictions](approved-copies-twins-and-contradictions.md) · Next: [The accuracy engine](the-accuracy-engine.md)
