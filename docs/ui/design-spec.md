# BeatNeat UI design specification

This is the written design specification of the BeatNeat desktop interface. It covers tokens and
colour roles, state vocabulary, type scale, shape, elevation and focus, the workspace map, the
screens, table behaviour and the rules the interface commits to. It is for contributors and AI
agents who change the UI. It is self-contained: every value a contributor needs is in this
document or in the code it names. The [UI folder's README](README.md) explains how to check
a change, and the [documentation index](../README.md) lists every other guide.

Status: **implemented UI contract**. Every colour, type size and state badge is on the design system
described here, and the workspaces are built on it (section 8.2,
[what the refresh covers](#82-what-the-interface-refresh-covers)). The PySide6 implementation
(`src/beatneat/ui/`) and its tests are authoritative for behaviour; this document states the
intent and the rules.

---

## Contents

1. [The organising idea](#1-the-organising-idea)
2. [Tokens and roles](#2-tokens-and-roles)
3. [State vocabulary](#3-state-vocabulary)
4. [Type](#4-type)
5. [Space, shape, elevation, focus and motion](#5-space-shape-elevation-focus-and-motion)
6. [Controls](#6-controls)
7. [Charts](#7-charts)
8. [Shell, workspace map and the refresh](#8-shell-workspace-map-and-the-refresh)
9. [Screens](#9-screens)
10. [Table behaviour](#10-table-behaviour)
11. [Rules this design commits to](#11-rules-this-design-commits-to)
12. [Building it in Qt Widgets](#12-building-it-in-qt-widgets)
13. [Changes from the earlier contract](#13-changes-from-the-earlier-contract)

---

## 1. The organising idea

MP3 Cleaner cleans and files a music library. It proposes changes, you review them, and nothing on
disk changes until you confirm. The interface exists to make that boundary visible: you should
always know what the app found, what it proposes, and which control will change your files.

Three consequences drive every decision below:

1. **Amber means "this changes something outside BeatNeat's own records" and nothing else.** That
   is a music file, Plex or another media server. Write buttons, Undo, the apply bar and write
   summaries are amber; warnings, charts, highlights and states never are. A screen with no
   amber on it cannot change anything on disk. This makes the safety contract in
   [`docs/data-safety.md`](../data-safety.md) visible without a permanent banner.
   Reading, and changes to BeatNeat's own records (a saved choice, a decision), are **indigo**.
   A change that cannot be undone, or that removes something, is red.
   The redesigned tool pages follow this from 0.9.9 on. A tool that still has the older page
   draws a change to Plex in indigo until it moves.
2. **Guided by default, depth on demand.** Each screen's default view covers the essential job.
   Evidence, advanced settings, tools and journal detail are one consistent click away, with
   sticky "always show" preferences.
3. **Honest states.** Every state shows its word. "Read" is not "Identified"; "Approved" is not
   "Applied"; "No match" is not "Blocked".

---

## 2. Tokens and roles

Two themes, **Midnight** (dark) and **Daylight** (light), share one token set. **No widget names a
raw colour**: `THEME_TOKENS` in `src/beatneat/ui/theme.py` holds both palettes, and both
application style sheets are generated from that one dict with one template, so they style exactly
the same selectors. Every colour is a solid hex value, soft fills included, so a badge looks the
same on every surface.

### 2.1 Colour roles

The interface is neutral first. Colour appears only when it means something, and each hue has one
meaning:

| Hue | Tokens | Means | Never |
|---|---|---|---|
| Neutral | `bg`, `sunk`, `surface`, `raised`, `raised-2`, `line`, `line-strong`, `text`, `text-2`, `muted` | Everything at rest: rows, panels, facts, read-only states. | — |
| Indigo | `accent`, `accent-hover`, `accent-soft`, `on-accent`, `focus` | The next action, the current place, the selection, keyboard focus, a decision waiting for you, a change to BeatNeat's own records. | A change to files, Plex or a server. |
| Amber | `write`, `write-hover`, `on-write`, `write-text`, `write-soft` | A control or summary that changes something outside BeatNeat: music files, Plex, another server. | Warnings, charts, states, decoration. |
| Green | `ok`, `ok-soft` | Written and verified; good health. | A plain fact such as "Read". |
| Red | `danger`, `danger-soft` | Stopped (Blocked, Failed), errors, refusals and moves to the Recycle Bin. | Emphasis. |

Put `text` on `surface`, `raised` and `raised-2`; `text-2` for labels and secondary text on the
same grounds; `muted` for captions and column headers. `line` is a hairline for separators only,
never the only edge of a control; controls take `line-strong`.

The tone a status label or chip takes follows the same roles:

| Tone (`tone` property) | Use |
|---|---|
| `neutral` | Information, paused or not configured, the read-only window. |
| `accent` | A decision or an action waiting for you (a stale reviewer decision, a rescan to run). |
| `ok` | Verified, saved, completed. |
| `danger` | Refused, failed, blocked; a prerequisite that must be set up first. |
| `write` | A write summary ("Writes 3 files"). |

`info` and `idle` are older names the style sheets still accept for `accent` and `neutral`; new
code uses the names above. The `warn` tone is retired.

### 2.2 The tokens

The token names are the design system's; the Qt key is the `THEME_TOKENS` key. Hyphens become
underscores in Qt keys, and a few keep older names (`raised-2` is `raised2`, `on-accent` is
`accent_ink`, `write` is `write_danger`).

| Token | Qt key | Midnight | Daylight | Use |
|---|---|---|---|---|
| `bg` | `bg` | `#0A0C11` | `#E7EAF0` | Application field behind panels; the window background. |
| `sunk` | `sunk` | `#070910` | `#DDE1E8` | Recessed wells: input interiors, table bodies, progress tracks. |
| `surface` | `surface` | `#111621` | `#FFFFFF` | Panels, top bar, main menu, side panels and dialogs. |
| `raised` | `raised` | `#182031` | `#F4F6F9` | Table headers, secondary button fill, hovered rows. |
| `raised-2` | `raised2` | `#1E2739` | `#E9ECF5` | Neutral badge fill, active segment, hover of a button or a page in the main menu. |
| `line` | `line` | `#242D3F` | `#D2D7E0` | Hairlines: row separators, panel borders, chart gridlines. Never the only edge of a control. |
| `line-strong` | `line_strong` | `#6A7691` | `#7A8396` | Control boundaries: inputs, secondary buttons, checkboxes, combo boxes (at least 3:1). |
| `text` | `text` | `#E8ECF4` | `#171A22` | Primary text on every surface (at least 12:1). |
| `text-2` | `text2` | `#A5AFC2` | `#4C5567` | Secondary text, control labels and neutral badge words (at least 6.3:1). |
| `muted` | `muted` | `#8C97AC` | `#5F697C` | Captions, column headers, helper lines and absent values (at least 4.6:1). The edge of the boxes in tables and lists (at least 3:1 in every row). |
| `accent` | `accent` | `#7C8CF8` | `#4555D8` | The next action: primary buttons, the current place, selection, links (at least 4.9:1). |
| `accent-hover` | `accent2` | `#9AA6FF` | `#3644C4` | Hover and pressed fill of a primary button. |
| `on-accent` | `accent_ink` | `#080A10` | `#FFFFFF` | Label and icon on an accent fill (at least 5.9:1). |
| `accent-soft` | `accent_bg` | `#222943` | `#ECEEFB` | Selected rows, the Ready and Approved badge fill, Help and tour highlights. |
| `focus` | `focus` | `#7C8CF8` | `#4555D8` | The keyboard focus ring; an alias of accent. |
| `ok` | `ok` | `#43C79B` | `#0E7A5A` | Written and verified: the Applied badge, completed steps, good health. |
| `ok-soft` | `ok_bg` | `#193235` | `#E7F2EE` | Fill behind ok text in badges and completion banners. |
| `danger` | `danger` | `#EE7B73` | `#B8352B` | Stopped: the Failed and Blocked badges, errors, moves to the Recycle Bin. |
| `danger-soft` | `danger_bg` | `#34262E` | `#F8EBEA` | Fill behind danger text in badges and error banners. |
| `write` | `write_danger` | `#8F4D12` | `#A4510E` | Fill of a button that changes files: Apply, Undo, Restore. |
| `write-hover` | `write_danger_hover` | `#9B5514` | `#8C4208` | Hover and pressed fill of a write button. |
| `on-write` | `write_danger_text` | `#FFF3E1` | `#FFFFFF` | Label and icon on a write fill (at least 5.2:1). |
| `write-text` | `write_text` | `#E9A94C` | `#93490C` | Amber as text, icon or outline next to a write: "Writes 3 files", the pending-changes count. |
| `write-soft` | `write_soft` | `#2D221E` | `#F4EAE2` | Fill of the apply bar and of the write summary in a confirmation. |
| `toast` | `toast` | `#252F45` | `#1F2430` | Completion message background (dark in both themes). |
| `on-toast` | `on_toast` | `#E8ECF4` | `#FFFFFF` | Title text in a completion message. |
| `toast-muted` | `toast_muted` | `#B3BCCC` | `#C9CEDA` | Detail line in a completion message. |
| `toast-write` | `toast_write` | `#E9A94C` | `#F1BC70` | The Undo action in a completion message (Undo writes files). |
| `chart-1` | `chart_1` | `#6F7FF0` | `#4555D8` | First chart series and every single-series bar. |
| `chart-2` | `chart_2` | `#D8609C` | `#C83E86` | Second chart series. |
| `chart-3` | `chart_3` | `#7FA02E` | `#6A8F1A` | Third chart series. |
| `chart-other` | `chart_other` | `#8C97AC` | `#5F697C` | The Other series and missing data; an alias of muted. |
| `chart-seq-1` | `chart_seq_1` | `#3D48A8` | `#9AA3EE` | Sequential ramp, lowest value. |
| `chart-seq-2` | `chart_seq_2` | `#5463D8` | `#6E7AE4` | Sequential ramp, step 2. |
| `chart-seq-3` | `chart_seq_3` | `#7C8CF8` | `#4555D8` | Sequential ramp, step 3. |
| `chart-seq-4` | `chart_seq_4` | `#AAB4FF` | `#2F3BA8` | Sequential ramp, highest value. |

The scroll bars keep three implementation keys of their own (`scroll_track`, `scroll_thumb`,
`scroll_thumb_hover`). `tests/unit/test_theme.py` keeps this table equal to `THEME_TOKENS`.

### 2.3 Contrast

Every text pair passes WCAG 2.2 AA (4.5:1) in both themes and every control boundary passes 3:1.
`tests/unit/test_theme_contrast.py` computes the ratios and fails when a token change breaks one:

- `text`, `text-2` and `muted` on `surface`, `raised` and `raised-2`: at least 4.5:1;
- `accent`, `ok` and `danger` on `surface`, and each on its soft fill: at least 4.5:1;
- `on-accent` on `accent` and `accent-hover`, `on-write` on `write` and `write-hover`: at least
  4.5:1;
- `write-text` on `surface` and `write-soft`, the toast pairs: at least 4.5:1;
- `line-strong` on `surface`: at least 3:1.

### 2.4 Themes and Follow Windows

The `theme` setting stores `midnight`, `light` (shown as Daylight) or `system`, shown as **Follow
Windows**. Follow Windows uses Midnight while Windows uses dark mode and Daylight in light mode.
It is the default on a new installation. An existing installation keeps its saved theme.

Before building the window and at each theme change, `ui/appearance.py` requests the matching
Qt colour scheme for the controls Windows draws. Follow Windows releases
the override and reads Windows' app preference (`AppsUseLightTheme`) independently of that request.
It switches live on `colorSchemeChanged`. An unknown scheme shows Midnight.

Older releases offered **System**, the native Windows palette without MP3 Cleaner's colours. It is
retired: the native palette has no amber write controls, state tones or focus ring, so it
could not keep the rule that only writes are amber. The stored value `system` now means Follow
Windows, which is what a person who chose System asked for: to match Windows.

### 2.5 Accent rationale

The interface accent is indigo, like the pulse in the application icon. Green must mean *written
and verified* everywhere and cannot also be the brand and button colour.

### 2.6 Application icon

The icon (`src/beatneat/assets/beatneat-icon.svg`) is a pulse line that draws an N and ends on a
beat dot, on a dark rounded tile. `scripts/build_brand_assets.py` draws every file.

- **The tile** fills the whole square. The outline and the glow stay inside it.
- **The N** takes at least 58% of the height and 80% of the width.
- **Small sizes** (16, 20, 24, 30, 32, 36, 40 and 48 px) have their own drawings on whole pixels.
- **The status icon** (`ui/tray_icon.py`) uses the same drawings under its state marks.
- **Phones and tablets** cut their own shape, so the guide gives them full squares. One has a
  smaller N that a round mask can't cut.
- **macOS** has no app bundle to show `beatneat.icns`. The Claude extension takes its picture
  from that file, so the tile fills it too.

---

## 3. State vocabulary

The state badge shows one word from the vocabulary, so every row tells the truth about how far a
file has got. The word always appears, after a glyph; tone and emphasis add meaning but never
replace it. **Solid means settled, outline means pending.** No state is amber.

| State | Tone | Emphasis | Glyph | Meaning |
|---|---|---|---|---|
| Not started | neutral | outline | ○ | No attempt has been made. |
| Read | neutral | solid | ● | Tags and technical facts were read. Not identified yet. |
| No match | neutral | outline | ∅ | The provider answered with nothing. |
| Retryable | neutral | outline | ↻ | A temporary failure; safe to run again. |
| Unresolved | neutral | outline | ? | Candidates existed but none was good enough. |
| Up to date | neutral | solid | ✓ | Identified; its tags already match, so nothing needs to change. |
| Ready | accent | solid | → | A proposal is waiting for your decision. |
| Approved | accent | outline | ✓ | You decided; nothing is written yet. |
| Applied | ok | solid | ✓ | Written, verified and reversible. |
| Undone | neutral | solid | ↻ | A written change was undone. The file is as it was before. |
| Blocked | danger | outline | ! | Something must be set up first (a key, a tool). |
| Failed | danger | solid | ✕ | Stopped for good; needs your attention. |

- `STATE_VOCABULARY` in `src/beatneat/ui/design_system.py` is the one map; `StateBadge` and the
  Legend (Help's **What each state badge means**, `LegendView`) are generated from it, so they
  cannot drift. The badge shows the word as text and paints the glyph before it as a small
  vector shape (`action_icons.paint_state_glyph`) in the badge's text colour, sized from its font
  (the type scale at the Text size), so it renders the same in every font and on every platform;
  its accessible name is the word alone and its tooltip the meaning. `state_badge_text` keeps
  "glyph word" for logs and plain-text places.
- Never type a badge glyph (○ ● ∅ ↻ ? → ✓ ! ✕) into a label: the bundled fonts lack ○, ●,
  ∅ and ✕ (Barlow lacks all but ? and !), and IBM Plex Sans' ✓ reads as a √. A label that leads
  with one is a `GlyphLabel(glyph, text)` (`design_system.py`): the glyph is painted like a
  badge's, in the label's QSS text colour (so every theme colours it), the text follows it (plain
  or rich, selectable or not; on its first line when it wraps), and with no text the glyph is
  centred (a mark in a circle). The Why area's precedence chips, check lines, evidence verdicts and
  marks use it; a painter draws the same shape with `paint_state_glyph` (the Albums "No cover"
  placeholder's ∅).
- The style sheets style a badge by its `tone` (`neutral`, `accent`, `ok`, `danger`) and
  `emphasis` (`solid`, `outline`) properties: solid is the soft fill with the tone's text, outline
  a transparent fill with a tone-coloured border (`line-strong` for neutral).
- Badges use `label` type, 22 px tall with pill corners. In tables a badge sits in its own column,
  left-aligned; row backgrounds are never the state's only signal.
- Glyphs are text characters from the text face, so they scale and recolour with the badge. No
  emoji anywhere.
- **Up to date** is the eleventh word: a track that was identified and whose tags already match,
  so nothing waits in Review and nothing was written. It is neutral and solid with the check glyph,
  never green: green solid means a write happened (Applied). The word itself may still be renamed.
- In a table the badge is painted by `StateBadgeDelegate` (`design_system.py`): the model gives
  the state key in `STATE_KEY_ROLE` and the cell's words in the display role; the pill has the
  same tone and emphasis colours as `StateBadge`, from the theme tokens (`badge_colours`).
- **Album covers** (the Albums view, section 9.2a): a second, small vocabulary built the same way
  (`COVER_STATE_VOCABULARY`; `StateBadge` and the delegate read both through `ALL_STATES_BY_KEY`;
  the Legend lists it under Album covers). All neutral and outline, none amber:

  | State | Glyph | Meaning |
  |---|---|---|
  | No cover | ∅ | No track of the album embeds a cover. |
  | Some missing | ◐ | Some tracks embed a cover, some do not. |
  | Check cover | ? | A stand-in cover written when no original was found, or a cover chosen in Review still waiting to be written. |
  | Mixed covers | ⧉ | The album's tracks embed different pictures. |
  | Small cover | ◳ | The album's cover is under the size set in Settings. |

  An album reuses Approved, Ready and Applied with their meanings.

---

## 4. Type

### 4.1 Faces

| Face | Family | Weights | Fallbacks |
|---|---|---|---|
| Display | Barlow SemiBold | 600 | Bahnschrift SemiBold, Bahnschrift, Segoe UI Semibold, Segoe UI |
| Text | IBM Plex Sans | 400, 600 | Segoe UI Variable, Segoe UI |
| Mono | IBM Plex Mono | 400, 600 | Cascadia Mono, Consolas |

The three families are open-licensed (SIL Open Font License 1.1) and ship with the application
under `src/beatneat/assets/fonts/`, whose README lists the files and their licences; the
repository's `THIRD_PARTY_NOTICES.md` names them too. At start, before the first window is built,
`ui/fonts.py` registers every font file in that folder with `QFontDatabase.addApplicationFont`.
Each style sheet names the bundled family first and the Windows face that carried the role before
as its fallback, so a missing or unreadable file falls back silently to the next family; the
diagnostic log records the fallback once per run (`bundled_fonts_fallback`).

### 4.2 The eight styles

Sizes in points at the Medium text size; today's sizes are the default.

| Style | Face | Size | Weight | Use |
|---|---|---|---|---|
| `title` | Display | 22 pt | 600 | Workspace titles, dialog titles and Home figures. |
| `group_title` | Display | 19.5 pt | 600 | A Settings group's title, above its sections (0.8.60). |
| `heading` | Display | 13 pt | 600 | Panel and section headings, Help topics and tour steps. |
| `body` | Text | 10 pt | 400 | All interface text: table cells, settings, help, messages. |
| `body-strong` | Text | 10 pt | 600 | Setting names, button labels, emphasised values. |
| `label` | Text | 9 pt | 600 | Badge and chip words, column headers, small section labels. |
| `caption` | Text | 8.5 pt | 400 | Descriptions under a setting, helper lines, timestamps, axis labels. |
| `mono` | Mono | 8.5 pt | 400 | Paths, file names, fingerprints, IDs and setting keys. |
| `key` | Mono | 8.5 pt | 600 | Keyboard key names inside a key hint. |

Every font size in the style sheets is one of these styles; the older sizes (7.5, 8, 9.5, 10.5,
11, 12, 14, 16, 18 and 20 pt) are collapsed onto them. Numbers in tables use the text face with
tabular figures, right-aligned. Keep running text in Help and dialogs near 65 characters wide.

### 4.3 The two size settings

Two settings on **Settings > Appearance > Appearance** resize the interface:

- **Text size** (`font_size`: Small, Medium small, Medium, Medium large, Large) multiplies **every**
  type style by 0.9, 0.95, 1.0, 1.1 or 1.2 (`TEXT_SIZE_FACTORS`): body text, headings, badges and
  captions all scale with it.
- **Row height** (`table_row_height_mode`: Compact, Standard, Comfortable, Spacious) sets every
  table and list row to 24, 28, 32 or 36 px at Medium text (`ROW_HEIGHT_MODES`). Standard is the
  default and today's 28 px.

`table_row_height(font_size, row_height_mode)` returns the row height: the Row height times the Text
size factor, rounded up so text never clips, and never below the 24 px pointer target. Medium text
with Standard rows is 28 px; Large text with Spacious rows is 44 px; Small text with Compact rows
stays 24 px. Both settings apply to the running window when Settings are saved.

---

## 5. Space, shape, elevation, focus and motion

### 5.1 Space

A 4 px grid: `space-1` 4, `space-2` 8, `space-3` 12, `space-4` 16, `space-5` 24 and `space-6`
32 px. Panels use `space-4` padding and a `space-4` gap (the `panel_padding` and `panel_gap`
geometry keys). Controls are 32 px tall (`size-control`); the smallest pointer target is 24 × 24 px
(`pointer_min`).

### 5.2 Shape

| Radius | Value | Applies to |
|---|---|---|
| `radius-sm` | 4 px | Key hints, progress bars, chart bar ends (`key_radius`). |
| `radius-md` | 8 px | Buttons, inputs, menus, rows in a list (`control_radius`). |
| `radius-lg` | 10 px | Panels, cards, dialogs, side panels and messages (`panel_radius`). |
| `radius-pill` | 999 px | Badges, chips and counts (`badge_radius`: half the badge's height in QSS). |

The panel's fill shows through the rounded corners of its buttons. An action row's layout
wrappers and slots stay transparent, including when a selection changes the panel's fill.
Layout wrappers for tables and job controls also let the enclosing surface show through.
The Album Details panel's vertical padding keeps its transparent viewport and scrollbar rail
inside the panel's top and bottom curves.

### 5.3 Elevation

Panels are flat: `surface` with a `line` border. Only things that float above the window cast a
shadow:

| Shadow | Midnight | Daylight | Applies to |
|---|---|---|---|
| `shadow-float` | `0 8px 24px rgba(0, 0, 0, 0.45)` | `0 8px 24px rgba(23, 26, 34, 0.16)` | Menus, tooltips, completion messages and tour steps. |
| `shadow-dialog` | `0 18px 48px rgba(0, 0, 0, 0.55)` | `0 18px 48px rgba(23, 26, 34, 0.22)` | Modal dialogs only. |

A dialog that casts a shadow is asking you to decide something. QSS cannot draw shadows: one
`QGraphicsDropShadowEffect` helper serves the few floating widgets (messages, tour steps, the
write confirmation), and menus and tooltips keep the native Windows 11 shadow.

### 5.4 Focus

Every focusable control shows the `focus` ring: 2 px solid. QSS has no outline offset, so the ring
is a 2 px `focus` border and the control drops 1 px of padding while focused, so its label does
not move. `tests/unit/test_theme.py` checks that every `:focus` rule draws the ring.

### 5.5 States of a control

Hover lifts a neutral control from `raised` to `raised-2`; pressed uses a recessed fill and shifts
the label 1 px. Disabled controls keep their label, in `muted`, on `surface`, and explain in a
tooltip what is missing. A disabled write button is not amber.

### 5.6 Motion

Motion confirms, it never decorates: 150 ms fades for panels and messages, no movement over 8 px,
and none at all when the Windows "Animation effects" setting or the app's **Reduce non-essential
motion** setting is on. The activity pulse is the only looping animation.

---

## 6. Controls

### 6.1 Buttons

Set the dynamic property `kind`; no property means secondary. Each variant is a property selector
in the style sheet (`QPushButton[kind="write"]`).

| Variant | `kind` | Use | Look |
|---|---|---|---|
| Primary | `primary` | The one next action in a region; at most one per panel, dialog or bar. | `accent` fill, `on-accent` label. |
| Secondary | none | Every other action. | `raised` fill, `line-strong` border. |
| Quiet | `quiet` | Low-emphasis navigation inside content. | `accent` text, no border. |
| Write | `write` | Any action that changes files: Apply, Undo, Restore. Never indigo, even as the main action. | `write` fill, `on-write` label. |
| Remove | `remove` | Moves files to the Recycle Bin. | Transparent, `danger` outline and label. |

Older properties stay as aliases: `writeAction="true"` is a write button and `dangerAction="true"`
a remove button. A split button puts the common action on its face and the variants in its menu
(Review's Approve: "Approve and apply now…", whose write waits for the one confirmation, and
"Approve with my values…"). A menu action that writes is drawn in `write-text` (a move to the
Recycle Bin in `danger`): `action_icons.mark_write_action` marks it and the menu's painter
(`install_menu_painting`) draws the style's own item in that colour. Both halves of a split
button wear one variant: while Approve is disabled its menu half takes the secondary look
(`design_system.link_split_button`).

**Every control that changes files is a write or a removal** (0.8.36): Undo, Restore, Write a
cover, the repairs and conversions, the journal's Undo buttons and the tools' Undo are `write`;
Clear all backups and Apply on fingerprint look-alikes use `remove`. A UI test covers them.

**Icon colour** (design system v6). An action icon is drawn in one colour, its
control's text colour: `text-2` on a secondary button, `on-accent` on a primary one, `on-write`
on a write, `danger` on a removal, `accent` on a quiet button; in a menu `text`, `on-accent` on
the highlighted item, `muted` when disabled, `write-text` for a write. `action_icons` draws the
icons once per (key, size, colours) and again when the control's colours change (a theme switch, a
new `kind`). **No icon where none fits**: a name that matches no keyword shows its words only.

Labels are verbs that name the result, with the count when known ("Apply 3 changes…"); an ellipsis
only when a confirmation follows; "Move to the Recycle Bin", never "Delete".

**Menu buttons.** A button that opens a menu beside other buttons (every workspace's **More**,
Duplicates' **Keep a different copy**) is a push button with a menu and
`menuButton="true"`: it has exactly the height, padding, font and width rule of the push buttons
beside it, and its menu arrow is hidden (the More icon says it opens a menu). A tool button with
`menuButton="true"` (Analytics' filters and Export, Record a decision) gets the same box from the
theme. The split half of Approve (`approveMenuButton`) is as tall as Approve.

### 6.2 Chips

A chip is a small rounded label for a count or a fact about its neighbour, in `label` type with pill
corners: a count (`raised-2`, `text-2`), a profile change (`accent-soft`, `accent`), a pending write
(`write-soft`, `write-text`), the version (`raised-2`, `text-2`), and the **read-only window** chip
(transparent with a `line-strong` outline, `text-2`, and a padlock glyph), whose menu offers "Take
over writing…". Read-only is a fact, not a warning, so it is neutral.

### 6.3 Setting rows

A setting row pairs one plain-language name (`body-strong`) and an info button with a description
(`caption`) and its control. The info button opens the setting's explanation: what it decides,
every choice, the default and why, an example, the settings it works with, when to change it, what
never changes, and the setting key in `mono` for people who script the app. **Every setting is
selectable and has an explanation**, rules included; F1 on a setting opens it in Help.

- **The button only where it adds something.** A row whose explanation adds nothing beyond its
  default and its scope has no info button: its default is a neutral chip ("Default: 30 s") beside
  its other chips. The flag is `SettingDetails.row_only`; a test keeps it honest.
- **No repetition.** The button's tooltip is "More about *setting*"; its accessible name is
  "About *setting*". Neither repeats the description, which the row shows and the control reads to
  screen readers. "What it decides" opens with what changes and when, never with the row's
  description.

Rules are named by what they do ("Song only on a foreign edition"), never by an internal rule
code: not in a label, a description, an explanation, a tooltip, evidence or help. The API and the
MCP tools name a rule the same way, by its name and its setting key. `ui/rule_names.py` shows the
setting label wherever the desktop shows a rule (rule-conflict evidence in Review, the Settings
rule-conflict row and its tooltip), also for evidence stored by earlier versions.

### 6.4 Messages

- **Completion messages** (`toast` tokens, `shadow-float`) confirm a finished job with its counts,
  and offer Undo when the job wrote files; Undo is `toast-write`, because it writes. A long job
  that finishes while the window is in the background also raises a Windows notification.
- **Errors stay banners** in the workspace (`danger-soft`), never transient messages, so a problem
  cannot disappear before it is read.
- **A new failure's message** (0.8.62,
  `ui/needs_you_messages.py`) points at the failure without replacing it. A failure that reaches
  the Needs you list while the window runs shows a short message in the completion messages'
  stack for 6 s: `danger-bg` with a `danger` edge, a `surface` cross on a solid `danger` tile,
  the title in `text`, "It stays in Needs you until you deal with it." in `text2`, a quiet
  **Open** (the list at that failure) and Dismiss. Never amber and never the dark `toast` fill,
  which says a job finished. Failures that come while it shows join it ("3 new failures"; Open
  opens the list). Warnings and notices only change the Needs you button. None shows while the
  list is open or for what was there at start (the desktop arms it 30 s after the window is
  built). It appears in place (no slide or fade), takes no focus (`Ctrl+Shift+M` reaches it) and
  stops its clock under the pointer or the focus. A notice announced itself; the message
  announces only a failing check.
- Problems say what happened and what to do: "1 left out because it changed on disk. Review it
  again to include it."

**Shell banners** (`ui/shell_banners.py`, `ui/window_banners.py`). Nothing pops up without a
click: what needs the user without having been asked for waits in the banner area. It spans the
workspace only: below the top bar and above the workspace, beside
the navigation rail (never under it) and beside the Help or Assistant side panel when one is open
(the side panels stay full height); its width follows the workspace at every window width and
with the rail collapsed.

Home lists general notices in **Configuration and health**. Library (Tracks and Albums) and
Review keep that space for work feedback such as read-only notices, a refused write or a
finished coverage check that found missing files.

| Part | Rule |
|---|---|
| Tones | `neutral` (`surface`, `line-strong` edge), `info` (`accent-soft`, `accent` edge: a decision waits for the user), `warning` (`surface`, `danger` edge, like the Blocked badge's outline), `danger` (`danger-soft`, `danger` edge). Never amber. `radius-lg`, the 2 px `focus` ring when focused. |
| Content | A painted icon in the tone's colour (`!` triangle, `✕`, an `i` in a circle, a dot; a padlock for read-only), a bold title and one plain sentence of detail (`text-2`); a longer detail folds its rest under **Show details**. |
| Actions | At most two secondary buttons named for their result, then **Dismiss** (quiet). `Esc` dismisses the focused banner; there is no default button, so `Enter` never acts. |
| Stacking | Newest on top; at most three show, then a quiet **N more** (**Show fewer**). |
| Narrow | When the words would keep fewer than about 34 characters beside the buttons (a narrow window, Large text, a side panel open), the buttons take their own row under the words at their full width, and one under the other when even that row does not fit. The banners take at most 45 % of the window's height and scroll beyond it, so a banner is never squeezed. |
| Dismissal | A banner has a key and a state token. Dismiss holds while the token is unchanged, so a periodic refresh never brings it back; a new token (the lease lost again after it was held, free space below the next step) shows it again. A banner whose condition clears goes by itself. |
| Lifetime | The window's close or deletion removes every banner and stops the free-space check. |

The window's banners:

- **read-only** (warning, by design: the Blocked badge's red edge; padlock; **Take over writing…**
  while a route to the holder exists, **Stop waiting for the server** during a take-over; danger
  when startup recovery failed);
- **cache volume nearly full** (warning below `cache_space_warning_percent` free, 15 %; danger
  below `cache_space_danger_percent`, 5 %; both machine-local settings; **Open cache settings**,
  **Show disk space**; shown again at each step below the warning: 15, 10, 5, 2, 1 % and the two
  thresholds; checked every ten minutes);
- and the problems background work ran into (a worker's failure, a refused write, a take-over's or
  a drain cancellation's outcome with **Let the server continue (cancel the drain)**, Plex
  attention, the transactions found needing recovery with **Open in Activity**, a coverage check's
  findings with **Scan these folders** and **Show details…**).

A dialog stays only where it answers the user's own click: a confirmation, a refusal of what they
just started, a file dialog. Activity's interrupted-changes banner and the Assistant's error banner
stay in their own panels (they belong to what that panel shows and use the same `danger-soft`
look).

### 6.4a Empty states

**EmptyState** (design system v6): an empty list or table says why, centred in
its body: one sentence in `text-2` (`muted` fails on a table's `sunk` ground) at `body` size, at
most 420 px wide, and the next step as a quiet button ("Clear filters"). `table_widgets.attach_empty_state`
puts it in an item view's viewport (no event filter, nothing per paint); the sentence is read on
each change of the rows, so it can name the filter, and an empty sentence (a list still being read)
shows nothing. On Library's tracks, Review's queue, every journal table and the tool pages.

### 6.5 Menus

Every `QMenu` of the app (the **More** menus, the top bar's menus, the tools' menus, the
right-click menus) is styled by the theme, so the item under the mouse and the item reached by
keyboard are always marked, in every theme:

| Part | Look |
|---|---|
| Menu | `raised` fill, 1 px `line-strong` border, 4 px padding (square corners: a popup window has no transparent corners). |
| Item | `text` on transparent, `radius-md` (8 px) corners, 6 px 28 px 6 px 10 px padding (icons keep their column); a write in `write-text`, a removal in `danger`. |
| Item under the mouse or the keyboard (`::item:selected`) | `accent` fill, `on-accent` label: 6.6:1 on Midnight and 5.9:1 on Daylight for the words, and the fill stands out from the menu by 5.4:1 and 5.5:1 (WCAG non-text contrast asks 3:1). |
| Disabled item | `muted` words; under the mouse a `raised-2` fill with `text-2` words, so it is marked without looking runnable. Its tooltip says why it is off. |
| Separator | 1 px `line-strong`, 4 px 8 px margins. |
| Combo box list | `raised` fill; the current item `accent` with `on-accent`. |

**The right-click menu of a track list** (`ui/track_context_menu.py`, built for every list by
`ui/track_menu_controller.py`): right-click, `Shift+F10` or the Menu key on Library's tracks,
Review's queue (and the Damaged files and Your decisions lists), the Albums grid, list and details tracks, Duplicates' groups, copies and
look-alikes, a tool's results (and the tools' full windows) and Activity rows that name files.

- **Groups, in this order, with a separator between groups and no titles** (the Windows convention;
  a section title is drawn by some styles and not others): Play and show; Identify and research;
  Review and tags; Covers; Files; Plex; Audio checks; Undo. A list shows only the groups it has.
- **Selection actions only.** The menu holds the actions on the selected tracks; the
  library-wide tools (Release IDs, Credits, Artist name spellings, Copied comments, the Plex tools,
  Folder posters, Open Duplicates, Convert WAV and SHN, Plex setup), Review's rechecks
  of the whole queue and the Undo of the last change of any file stay in **More**. A tool opened
  on the selection stays and says so ("Folder posters for this album…").
- **No new operation.** Each item mirrors an existing button or menu action (`mirror`: its
  `click()` or `trigger()`, its enabled state and tooltip); a control the app hides is left out.
  The few items without a button (Play by path, Open the containing folder, Copy the path, Show in
  Library, Review or Albums) call the existing handlers.
- **Words** in sentence case, with counts when several tracks are selected ("Identify 3 tracks",
  "Rename 3 files…"), an ellipsis only where a confirmation follows, and Review's keys after a tab
  ("Approve\tA").
- **Read-only** disables every item that changes records or files, with the reason ("Read-only:
  Take over writing to change files or records here…") as its tooltip and in the status line;
  Safe Mode disables those that change files. An item for one track is off for several ("Select
  one track for this.").
- **Review in a read-only window** keeps Approve, Keep as is and
  Apply enabled (a click after the other process stopped takes the lease, as any change does) but
  says what they will do: their tooltips and the apply bar's detail ("Read-only: the background
  server is writing. Take over writing to approve here, or approve through the server.") and the
  guidance line ("Read-only: the background server is writing. Decisions are refused here."). While
  the window is connected to the background server, the server records the decisions: the buttons
  keep their own tooltips and the guidance ends with "The background server records your
  decision."; with several songs selected, both say that it records them one song at a time. A
  click is refused before anything starts and says so, never only in a tooltip: the window's
  status line and the write-refused banner carry the whole sentence ("Not approved · read-only:
  the background server is writing. Take over writing to approve here, or approve through the
  server."); Review's own status line, where space is short, carries its first sentence and the
  whole as its tooltip. A write job the lease refuses after it started says "Apply stopped",
  never "not applied" (a file may have been written before its record was refused).
- A right-click on a row outside the selection selects that row first; inside it, the selection
  stays.

---

### 6.6 Job controls and the progress line

Every long job has **Start**, **Pause**, **Continue** and **Cancel**, and shows its progress
against the whole scope with an estimated time left (the job-control rule, 0.8.61: no Stop, never
Restart).

- **One control set** (`ui/job_controls.py`, `JobControlBar`): a caption-style progress line and
  three quiet buttons in this order: Pause, Continue, Cancel…. The labels are exactly these words;
  never Stop, Resume or Restart. Start is the job's own start button. objectNames:
  `<prefix>Controls`, `<prefix>ProgressLine`, `<prefix>PauseButton`, `<prefix>ContinueButton`,
  `<prefix>CancelButton` (prefixes: `activityStrip`, `libraryJob`, `reviewJob`, `duplicatesJob`,
  `maintenanceJob`). Accessible names: "Pause: {name}", "Continue: {name}", "Cancel: {name}".
- **States:** Pause is on while the job runs and can pause at a safe point; Continue is on while it
  is paused or pausing with something it can pick up; Cancel is on while it runs or is paused. A
  control the job does not have is off (not hidden), and its tooltip says why ("one verified
  write…", "one database step…").
- **Pause** keeps the work. A job that can continue ends its work at the safe point and lets go of
  the database writer and its workers; another holds its worker between two items.
- **Cancel's question** (`ui/job_choices.py`, a question box): the title "Cancel: {name}", the
  text "{name} ends at its next safe point (a paused job: now) and its progress ({done} of
  {total} {unit} done) is discarded. The next Start begins from the beginning." A job that writes
  files adds "No more files are written. The files already written stay written, and Undo can
  still put them back." Buttons **Cancel the job** (destructive, `jobCancelConfirmButton`) and
  **Keep it** (the default and Escape, `jobCancelKeepButton`).
- **Start's question**, when the job is paused with its work kept: "{name} is paused at {done} of
  {total} {unit} done.", with **Continue from {done} of {total}** (the default,
  `jobStartContinueButton`), **Start over** (`jobStartOverButton`: it discards the paused
  progress first) and **Not now** (Escape, `jobStartNotNowButton`).
- **The progress line:** `{name} · {done} of {total} {unit} done · {percent}% · about {duration}
  left · done around {HH:MM}`, with a weekday before the time when it is not today; "Counting…
  {done} {unit} so far" while the scope is counted; "Estimating…" in place of the time left until
  about 3% or 20 items are done; "Pausing at the next safe point · …" and "Cancelling at the next
  safe point · …" while those wait; "Paused · … · {left} {unit} left" once paused. Durations:
  "less than a minute", "about 12 min", "about 1 h 20 min". Percent never reaches 100 before the
  last item.
- **The time left:** what is left ÷ the measured rate (active elapsed / fraction done x fraction
  left), smoothed (exponential, an estimate more than half off replaced), paused time left out;
  after Pause and Continue the rate goes on from the work done so far.
- **Where:** each job's own place and the activity strip (the first running job; the strip's line
  names its progress). The research and Full Auto panels keep their own buttons with the same
  words and the same job behind them.

## 7. Charts

Charts use `chart-1` for a single series and `chart-1`, `chart-2`, `chart-3` in that fixed order for
the parts of a whole, with `chart-other` for the rest and for missing data. The trio passes
colour-blind separation for every pair in both themes. Magnitudes use the `chart-seq-1` to
`chart-seq-4` ramp.

Charts never use amber or the state colours, label values in `text-2`, and always have a table view
and hover values. Gridlines are `line`.

One module draws every chart (`ui/charts.py`, QPainter from the tokens; no chart library). Its
contract:

- **Forms.** Ranked horizontal bars (part-to-whole and top lists, largest first, the rest and the
  unknown last in `chart-other`); columns over ordered bands or time; stacked columns and stacked
  bars (at most three series and the rest); a line, or an area for one series over time; the
  segmented bar of one whole (tall, 28 px, its shares printed inside where they fit; thin, 8 px,
  with its shares in the legend beside it on Home); stat tiles (label in `label`, value in
  `title`, a detail in `caption`); meters (`chart-1` on a `sunk` track, the value beside it).
- **Colour follows the entity.** Series take `chart-1`, `chart-2`, `chart-3` in their fixed order;
  a filter never repaints the survivors; a fourth series folds into `chart-other`. Validated with
  the data-viz palette checker: `chart-1..3` pass every pair (colour-blind and normal-vision
  separation, lightness band, chroma, 3:1 on `surface`) in both themes; `chart-other` is the
  grey of the rest and is always labelled.
- **Marks.** Bars at most 24 px thick (at Medium text), a 4 px rounded data end, square at the
  baseline; a 2 px `surface` gap between touching marks; 2 px lines with round joins and an end
  marker ringed in `surface`; area washes at 12 % of the series colour; one axis with round ticks
  (in full under 10,000, compact above) on hairline `line` gridlines.
- **Labels.** Text wears `text-2` and `muted`, never a series colour (inside a segment: near-black
  or white by the fill's luminance). A legend for two or more series; direct labels only on the
  largest and the latest column, the end of a line and the tip of a ranked bar; labels never run
  outside the chart.
- **Interaction.** The hit target is the mark's band (at least 24 px), not its painted pixels;
  the hovered mark lifts; a line chart shows a crosshair and one tooltip for every series at
  that point. Tooltips lead with the value, then the label. A chart takes keyboard focus (a 2 px
  `focus` ring on the focused mark), the arrow keys move between marks with their values, `Enter`
  opens the mark's drill-down, `Esc` hides the value. Every chart has a **Table** toggle, an
  accessible name and a summary of its values, and Export (CSV for its figures, PNG for the
  chart). While figures reload, the chart keeps its previous render at reduced opacity.
- **Sizes.** Every chart measures its text and rows from its font, so it follows the Text size
  setting; layouts hold at Small and Large text and at every row height.

---

## 8. Shell, workspace map and the refresh

### 8.1 Shell and workspace map

| Region | Contents |
|---|---|
| Top bar (`size-topbar`, 56 px) | First **Back** and **Forward** (0.8.61): two 32 px tool buttons with the platform's arrows in the button's `text` colour (`muted` while disabled), flat, `raised` on hover and the `focus` ring; disabled until there is a place to go, each tooltip naming it ("Back to Library"). Then the app icon (28 px), the name in sentence case, the neutral version chip and, when the window cannot write, the neutral read-only chip with a padlock (its menu offers **Take over writing…**); on the right the theme switch (Midnight, Daylight, Follow Windows), the **Assistant** button and the **Help** button. `Alt+Left` / `Alt+Right` (`Cmd+[` / `Cmd+]` on macOS) and the mouse's back and forward buttons do what Back and Forward do. |
| Main menu (0.9.13; 204 px wide, 76 px narrow, both scaled with the Text size) | The workspaces in the workspace map's order, one box for each group (`NAV_BOXES`): Home; Library, Review, Duplicates and Tools; Activity and Analytics; at the bottom Settings and Documentation. `Ctrl+1` onwards open them in that order. A box is `raised` with a 1 px `line` and a radius of 10; rows are 36 px high (46 narrow), 1 px apart; boxes are 10 px apart (8 narrow). The open page is filled with `accent` and written in `accent-ink`, semibold. The pointer gives `raised-2`. Only the keyboard gives the 2 px `focus` outline, one pixel away from the fill. Review and Duplicates show an exact number at the right while there is something to do (Duplicates: the groups of copies its page lists, none before its first comparison). Room for six digits is always kept, so no number changes the width or covers a name. Above **Collapse menu** a box says in words what needs you, from the same rows as the Needs you button: a `danger` line on `danger-bg` for a failure or a need, a padlock in a `raised` box while the window is only read-only. It opens Home's Configuration and health. The narrow form keeps the names below the icons, shows numbers as badges (999+ above 999), a sign or a padlock on Home and a ring on Activity while a job runs. The setting **Main menu** (`main_menu_form`) chooses Fit the window (narrow below 996 px beside the wide menu, wide again 24 px later), Always wide or Always narrow; the button makes the same choice. In a low window the gaps shrink first, then the problem box becomes one line, then the list scrolls. |
| Needs you (0.8.62) | No banners stack over the pages. Every workspace but Home has a **Needs you** button (`needsYouButton`) in its title row, after the row's stretch: "3 need you" (the count Home's Configuration and health shows), "· 2 new" for warnings and failures since the list was last opened. Its level is its icon, outline and fill: a cross on solid `danger` with `surface` words (failed), "!" on a `danger` outline over `danger-bg` (needs you), "i" on an `accent` outline over `accent-bg` ("1 notice", information only); hidden with nothing to say. It opens the list (`needsYouPanel`, a `surface` panel with a `line-strong` edge, `danger` while something needs you, at most 560 px wide) under the button, over the workspace only: the shell banners (section 6.4), the most serious first, each with its actions, Show details and Dismiss, then Configuration and health's needs with their buttons; **Open Home** and **Close**. Focus goes to the most serious item; Tab goes round the list; Esc, a click outside, the button, an action or another page closes it. |
| Workspace | The active screen: summary first, then detail; a title row with the main action on the right (and Needs you after the row's stretch). |
| Side panel (`size-side-panel`, 400 px) | Help or the Assistant, one at a time (later evidence too); it pushes the workspace rather than covering it, and keeps its width at every Text size. |
| Completion messages | Bottom-right, above the activity strip: at most three stacked messages (section 6.4). |
| Activity strip (`size-strip`, 40 px) | The running job, its progress and Cancel. A line (`activityStripJobs`, caption) names every running desktop job and what the first one does ("Writing tags · Backing up 1 file to the recovery folder… · 1 more: Syncing Plex"), then what finished last and when ("Finished 04:51 · Wrote 1 track"); a click opens Activity. |

The rail is **Home · Library · Review · Duplicates · Tools · Activity · Analytics · Settings ·
Documentation**, and `Ctrl+1` to `Ctrl+9` open them in that order:

- **Documentation** (0.8.61, directly below Settings, the `documentation` icon) opens the full
  guide where it was left; **Help** is a contextual side panel (F1 or ?) whose **Open the full
  guide** opens it at a topic.
- **Research** opens in Tools from the Library action or the Tools list. **Activity** keeps the
  transaction journal. Plex has its own section in Tools.

The rail and workspace stack share the indices in `ui/navigation_map.Workspace`. The historical
Research index forwards to the Research tool. Open Documentation from Help's **Open the full
guide**, a documentation link or its rail row. `Workspace.HISTORY` is an alias of
`Workspace.ACTIVITY`.

### 8.2 What the interface refresh covers

The refresh was built in parts, each shipped as its own tested release (the order is in
[`CHANGELOG.md`](../../CHANGELOG.md)):

| Part | Builds |
|---|---|
| Design foundation | Tokens, state badges, type scale, Text size and Row height, Follow Windows, bundled fonts, no rule codes in the interface; the shell and navigation map, Home, Help, completion messages and Windows notifications, the tour and first-run setup. |
| Review | The Review workspace (section 9.3). |
| Analytics | Analytics and the Home charts; Analytics at the size of a large library (one read of the tracks per tab). |
| Assistant | The Assistant (read and propose only). |
| Activity and Tools | The Activity and Tools workspaces. |
| Library and Duplicates | Both workspaces, and the Duplicates comparison at the size of a large library. |
| Settings | Eight task groups, essentials first, and the starting profiles. |
| Identification state and covers | The identification state kept through writes, and stand-in covers followed to their files. |
| Albums view | The Albums view and cover facts; Library's list at full width and Review's table at three quarters; the Albums view answered from memory and cover facts kept current through writes. |
| Shell | The shell's banner area instead of startup and background pop-ups (0.8.62: in the Needs you list of each workspace's title row); tables that fit narrow windows. |
| Main window split | The main window split into controllers (no visible change; [main-window map](../developer/main-window-map.md)). |

A screen that no part has rebuilt keeps the layout section 9 describes, drawn with the tokens and
roles of section 2.

---

## 9. Screens

These are the workspaces as they behave today.

### 9.1 Home

The first workspace and the one the window opens on (`homeWorkspace`). Home reads its facts off
the GUI thread. From top to bottom:

- **Header** (0.8.62, one row): the title (`font-title`), then the **status line**
  (`homeStatusLine`, `muted`): tracks, albums, artists and the last scan in local time; it wraps
  under itself beside the title. On the right (`homeHeaderControls`): the trend period, "Updated 5
  min ago" (`homeUpdatedNote`, caption in `text2`), **Refresh** and **Take the tour**. When the
  title, about 28 characters of the status line and the controls do not fit, the controls go
  under the title. Home has no Needs you button or badge: Configuration and health lists every
  need.
- **Last 7 days** or **Last 30 days** sets the period for library figure trends and the
  changes-written total. It starts at seven days.
- **A new library's first step** (0.9.11, no card above the figures any more): **Running and next**
  comes first with one card in `accent-soft` (`homeRunStepCard`: add a folder, scan, set up
  lookup or identify) and one primary button (`homeRunNextStepButton`) that opens the place to do
  it; it never writes by itself. After the first lookup the figures lead again, and **Your
  decisions** has Start review and Apply.
- **Recent activity**: the journals, newest first, one row per applied batch. Single-file
  writes of one kind within ten minutes fold into one row; an Undo is a row of its own and marks the
  change it reversed **Undone**. **View** opens the change in Activity, which has the eligible
  Undo controls. **All activity** opens the full list.
  Automation clients read the same rows with `history.recent_changes`. Home reads up to 24
  rows and fits the recent changes card to the viewport or its companion cards when stacked
  under Your decisions. It shows at least six when available.
- **Running**: the running jobs with their progress.
- **Library health** (`homeHealthPanel`): meters for Identified, With a cover and
  Fingerprinted from the latest statistics snapshot, each with its change over the selected period
  ("Up 2.1 points in 7 days" or "Not enough history yet"); Formats as a thin segmented bar with its
  shares in the legend; Changes per week as eight columns from the journals.
  - A meter or format opens its tracks in Library and the weekly chart opens Activity; **Table**
    and **Open Analytics** (quiet) sit in the panel's header. Before the first snapshot the panel
    says so in one line. Charts follow section 7.
  - The checks under the charts (0.8.59, `ui/home_quality.py`) come in two
    groups, each under a small uppercase heading with a count chip and a hairline above it.
  - **Needs you** (`homeNeedsYouHeading`; the snapshot time at its right, `homeQualitySnapshot`):
    one row per check that found something (`qualityRow`), indented 12 px. Each row has its glyph,
    a plain label and a count chip, the detail under the label in `muted`, and its quiet button
    at the right (under the detail below a 460 px card, its words in line with the label's).
    - Damaged files first, with a `danger` glyph and a solid `danger-soft` count: the full decode
      check (`homeDecodeVerifyLine`, **Show files**) and unreadable files (`homeUnreadableLine`,
      **Show files**, each kind's count as the detail).
    - Then the rest, with a `text-2` glyph and a red-outline count: the check-up
      (`homeCheckupLine`, **Open the check-up**), albums without a cover (`homeAlbumsLine`,
      **Open Albums**), paths too long to write (`homePathsLine`, **Shorten names**), older
      fingerprint failures (`homeFingerprintRetryLine`, **Preview retry…**) and albums Plex split
      after writes (`homePlexSplitsLine`, **Open Duplicate albums**).
    - None: one line, a green tick in an `ok-soft` circle, "Nothing below needs you" and the
      snapshot and check-up times (`homeNeedsYouEmpty`).
  - **All good** (`homeAllGoodHeading`, `ok` count): each check that ran and found nothing as a
    green chip (`qualityChip`: `ok-soft`, tick, focusable; Enter, Space or a click opens its place;
    the tooltip says what was checked). Check-up, Album covers, Paths, Fingerprints, Readable
    files, Full decode check, Plex albums, Recovery folder. A check without a result yet is a
    grey chip (`raised-2`, circle). **Show N** (`homeAllGoodToggle`) unfolds them into rows with
    a green tick and their details; **Hide details** folds them (kept while the window is open).
  - Shorten names is the only amber control (`write-text` on the quiet button, with the pencil):
    it previews a rename of files. Every other action is quiet indigo.
  - **Show files** opens the **Unreadable files** list (`unreadableFilesDialog`): a table
    (`unreadableFilesTable`: File, Why it can't be read, Readable copy, Backup, State; plain words,
    the whole account in each row's tooltip), a status line (`unreadableStatusLabel`), **Check
    backups** (quiet, `unreadableCheckBackupsButton`), **Cancel…** (quiet,
    `unreadableCancelButton`, only while a removal or replacement runs; it asks first), **Replace
    from backup…** (amber write, `unreadableReplaceButton`) and **Remove N files…** (the red-outline
    remove button, `unreadableRemoveButton`, its one confirmation of kind "remove").

### 9.2 Library

Library is built on the Library wireframe. Guided by default, depth on demand: the default view
covers finding, identifying and tidying tracks; the folder list, the detail columns, the track
details and every other action are one click away.

- **Header, one line:** the title; the **library folder chooser** ("D:\Music, 1 more", a menu
  listing the folders with Add a folder…, Add files…, Include subfolders of new folders and Show
  the folder list, which opens the folder list panel with Remove from the library); the
  **pipeline counts** "N scanned › N fingerprinted › N identified › N to review" as quiet pills,
  each opening Library filtered to it (scanned: every track; to review opens Review); Help;
  **Cancel scan** (only while a scan runs) and **Scan now** ("Scan N folders now" while folders
  are checked in the folder list).
- **Filters, one row:** Filter tracks (title, artist, album, file name or folder), **State** (any
  state, waiting in Review, not fingerprinted, fingerprinted, ready to identify, identified,
  unresolved, failed, the integrity and damaged-source views), **Format** (MP3, FLAC, M4A and MP4,
  Ogg Vorbis, APE, WMA, MP2), the count ("12 of 340 tracks"), Clear filters and **Details**
  (the track details panel). Analytics' drill-down chip ("From Analytics: …") sits below the row;
  the Assistant's temporary filter takes the same place when it lands.
- **The selection bar**, one row on `raised` (on `accent-soft` while tracks are selected): "N
  selected", **Identify** (the region's primary), **Research album** (the existing research flow
  for the selected tracks and their album; Research is an action of Library), **Play** (and Stop
  while playing), **Show in Review** (enabled when a selected track waits in Review), **More**
  (always there), then at the right **Move N files to the Recycle Bin…** (the `remove` kind) and
  Clear. Buttons that do not fit at the window width move to the top of More. More lists every
  other action in groups, each a real button the window keeps by name:
  - Find and identify: Fingerprint, Process to approval, Full Auto Process,
    Approve all proposals (shown only when the application shows it);
  - Check and repair files: Check audio integrity, Repair truncated frames…, Repair duration
    header…, Repair FLAC…, Take audio from a backup copy… (the lossless repairs, each a preview off
    the GUI thread, one structured confirmation and an execute with per-file progress on the
    window's job base, `lossless_repair`), Convert WAV and SHN to FLAC…, Write a cover…, About
    integrity checks;
  - Plex: Sync with Plex, Sync Plex folder, Plex setup (only while setup is due), Plex artist
    items…, Duplicate albums in Plex…, Folder posters…;
  - Tags and names: Artist name spellings…, Release IDs…, Credits…, Copied comments…, Duplicate
    copies tool…;
  - Library: Export….
  Each entry calls Tools' action for that tool: the tools of the shared page (Artist names, Release IDs,
  Credits, Copied comments, Plex artist items, Duplicate albums) open
  their page in Tools
  (`MainWindow._open_tool`),
  the others the window or action Tools' Open calls; the duplicate tools stay under Duplicates ›
  More, and Tools' own **Duplicates** row (`toolOpen_duplicates`) opens that workspace.
- **The table:** Title, Artist, Album, Year, Length, Format, State, Folder. Rows are neutral; the
  State column carries the badge (section 3; a running stage shows its words, "Fingerprinting…",
  in a neutral pill). Folder is relative to its library folder (the folder's name for a file at
  its top); the full path is the cell's tooltip and the first line of the track details. Year and
  Length are right-aligned; Format is the extension with a lossy file's bit rate
  ("MP3 · 192 kbps"). The per-stage columns of earlier releases (File, Path, Metadata, Integrity,
  Fingerprint, Provider, Identification, Confidence, Review, Candidates, Album Art) are kept,
  hidden, behind the header's right-click column menu (Title always shows: it holds the
  select-all checkbox). Sorting stays SQL-side for every column.
- **Track details** (Details, a panel beside the table): the full path, the Library columns,
  every pipeline stage with its tooltip, the size and the sample rate. One grid row per field:
  the name (`label` type) on the first line of its value (both at the top of the row, the name
  moved down to the value's baseline), each row at its own height with the space left over below
  the last row, and a path wrapping at its folders (`breakable_at_separators`).
- Every write Library starts asks once, through the structured confirmation (section 9.9): Move to
  the Recycle Bin (`remove`), Repair truncated frames, the three lossless repairs and Full Auto
  Process (`write`). Approve all
  proposals writes nothing and keeps its question.

Background Library processing does not lock the Review workspace. Decisions, artwork research and
verified Apply remain available for non-active tracks. The exact row under provider or file reading
is temporarily write-protected with explanatory text, and every completed state projects into
visible lists without a full-screen refresh. A running row stays in place: its State cell shows the
active stage; rapid completions are coalesced so selection, sort, widths and scroll position do not
jump.

### 9.2a Library › Albums

The Albums half of Library's header switch (`libraryViewSwitch`: Tracks | Albums, a two-button
segmented control; the choice is interface state). Find albums whose covers need attention and fix
them through the existing flows: the view reads only, has no amber and no write button of its own.
It is built from the approved Albums wireframe.

- **Data.** `application/album_index.py`, shared with `library.albums.list`: one read of the
  Library's tracks per refresh, off the GUI thread (only the columns stored before the
  fingerprints), grouped in memory by the cover write's album key (album artist, else artist, plus
  title; case and spacing folded; a disc-qualified title stays apart). A second read adds the
  Review and identification counts, Check cover (`marked_cover_commits` and the pending cover
  retries), Approved (an active cover decision on a track without a cover) and the cover facts
  (`cover_facts.summarize_album_covers`, once `cover_facts_coverage` reports facts). Filters,
  counts and sorts run in memory (`AlbumSelection`; each sort order computed once). While a read
  runs the previous grid stays, dimmed. Home's read hands its index over, so opening Albums after
  Home reads nothing.
- **Filter row:** Filter albums (album or album artist); the **Cover filter** chips (Needs
  attention, No cover, Some missing, All, each with its count; the Review chip look) and **More
  filters** (Check cover, Small cover, Mixed covers, Not identified). A filter whose facts do not
  exist is listed disabled with why and **Read cover facts…** (`MainWindow.open_cover_facts_dialog`);
  Check cover and Not identified say "reading…" until the second read lands.
- **Options row:** Sort (album artist, album, year, tracks, genre, cover state, tracks missing a
  cover, recently added, tracks waiting in Review) with an arrow for its direction, One-track
  albums (Show, Hide, Group as Singles), **Grid | List** and the tile **Size** slider (Small 120,
  Medium 160, Large 224 px at Medium text, times the Text size factor). The count line ("994
  albums need attention · of 22,269 · 867 tracks without an album tag are only in Tracks ·
  covers read for N of M tracks") and **Details** sit under it; then the once-only offer to read
  the cover facts (Read cover facts…, Not now), the Singles chip and the selection bar.
- **Grid** (`albumsGrid`): a `QListView` (list mode, wrapping, uniform item sizes, batched
  layout) whose `AlbumTileDelegate` paints only visible tiles: the cover (fitted, rounded; "No
  cover" dashed placeholder, or the loading surface until the thumbnail lands), the album (bold),
  the album artist, "year · N tracks" ("2 discs · 24 tracks", "1 track: Song", "· live show") and
  at most one badge. Hover takes `raised`; the selection `accent-soft` with an `accent` border and
  a checked box (a click on the box toggles); focus the 2 px focus ring. **List** (`albumsList`):
  the same model in a `QTableView`: Cover (the same thumbnail at the row height), Album, Album
  artist, Year, Tracks, Cover state (`StateBadgeDelegate`); Genre, Formats, Added, Tracks without
  a cover and Waiting in Review behind the column menu; a column title sorts globally.
- **Thumbnails** (`albums_controller.AlbumThumbnails`): requested by painted tiles only, newest
  first, two lanes off the GUI thread, each reading one track's embedded cover, scaled once to
  384 px and kept in the cache folder (`album-thumbnails`, keyed by the file's path, size and
  modification time) and in memory (600 pixmaps).
- **Badges** come from `COVER_STATE_VOCABULARY` (section 3) plus Approved, Ready and Applied; one
  per tile by precedence: Applied › Approved › No cover › Check cover › Mixed covers › Small
  cover › Some missing › Ready › none.
- **Details panel** (`albumDetailsPanel`, 400 px at every Text size, scrolling): the cover
  (double-click for the full size), title and subtitle, the badge, Cover in files, Source, Size,
  Tracks agree, Covers read, Chosen in Review, In Review, Formats, Genre, Added, Live show; **Why
  it's flagged** in one plain sentence; for a Mixed covers album the amber **Use the
  album's main cover on N tracks…** (`albumDetailsMainCoverButton`, `kind="write"`: N counts the
  odd tracks from the album's plan, read with its tracks; a small main cover makes it the primary
  **Find a better cover…**, which opens Write a cover; a tied album makes it the
  amber **Choose the album's main cover…** with the tie's words in the note; an album left out
  shows why in `albumDetailsMainCoverNote`); **Choose a cover…** (primary: opens Write a cover with
  scope "This album's files" and the album's values), Research album, Show tracks, More (Show in
  Review, Identify, Find a stand-in image…, Folder posters…, Sync with Plex, Play the first
  track); the tracks and their covers.
- **Use the album's main cover** (`ui/mixed_covers_flow.py`): the preview off the GUI
  thread, then the one structured write confirmation with **cover sections** (each album's main
  cover drawn large, 220 px for one album and 140 px for several, with its size, the tracks
  carrying it and its file; each odd track with a 48 px thumbnail of its current cover, its folder
  and why, and a checkbox; protected rows, `danger-soft`, first and unchecked) and one amber button
  that counts the checked tracks ("Write the cover to 7 tracks", disabled at none); the write is
  the existing cover write; the completion message offers Undo.
- **Cover ties**: a tied album's section (`coverTieSection`) says why it is a tie
  (`coverTieNote`) and shows its tied pictures side by side, three to a row, each in a card
  (`coverCandidateCard`, 200 px pictures for one album and 150 px for several,
  `coverCandidatePicture`) with its size, the tracks carrying it and its folders (the last two
  folder names; the whole paths on hover, `coverCandidateCaption`) and a **Use this cover** radio
  (`coverCandidateRadio`); the dialog widens to fit them side by side (up to 1,080 px and 90 % of
  the screen) and they scroll sideways on a narrower one; a tied picture under the small-cover
  size has its radio disabled and its reason on `danger-soft` (`coverCandidateNote`). Nothing is
  preselected; the picked card gets a 2 px accent border, and the section then lists that
  picture's tracks like any album (protected rows first and unchecked); picking another
  recomputes them. While a tied album is unpicked, `coverTiePending` (danger-soft, under the
  sections) says it is skipped unless one is picked. The amber button counts only the checked
  tracks, so it stays disabled until an album is writable.
- **Selection bar** (`albumsSelectionBar`): "N albums selected · M tracks"; the amber **Use the
  album's main cover…** (`albumsMainCoverButton`; enabled when a selected album is Mixed covers),
  Research album(s) (primary), Choose a cover… (one album; disabled with the reason otherwise),
  Identify, Show tracks, Show in Review, More (Deep research, Find a stand-in image…, Folder posters…, Sync with
  Plex, Play the first track); the red **Move N files to the Recycle Bin…** (`remove`; the Tracks
  button's removal preview and confirmation for the full selection) and Clear.
- **Empty states:** "No albums yet" with Scan now; "No albums match" with Show all albums.
- **Keys:** arrows, Home/End, Page Up/Down; Space toggles the focused album; Shift+arrows extend;
  Ctrl+A; Enter opens the details (or the Singles tile); Esc clears the selection, then closes
  the details. Help's **Albums** topic lists them; tour stops `library-albums`
  (`libraryViewSwitch`) and `albums-filters` (`albumsCoverFilter`).
- **Home:** Library quality's albums row (`homeAlbumsLine`: "Albums with no cover · 794", Open
  Albums on Needs attention; the Album covers chip when every album has one), and the paths row,
  shown only when some files' paths are too long to write (`homePathsLine`: "Paths too long to
  write · 2"; `homeShortenNamesButton` **Shorten names**, an amber quiet button with the pencil
  that opens the Rename preview of exactly those files).
- **Settings › Covers and art › Albums view:** `albums_small_cover_min_pixels` (essential: it decides what
  Small cover flags), `albums_live_show_detection`, `mixed_covers_main_cover`,
  `mixed_covers_compilations` (advanced; with `leave`, a compilation album is not Mixed covers)
  and `mixed_covers_ties` (advanced; `ask`, the default, offers a tied album for your pick).

### 9.3 Review

Review is built on the principle **decide fast, apply in batches** (`ui/review_workspace.py`,
`ui/review_rail.py`, `ui/review_bulk.py`, `ui/review_keys.py`, `ui/write_confirmation.py`). Since
0.8.58 it is a workbench. From left to right: the filters rail,
the proposal list, the right column with the selected proposal, and the evidence drawer. The one
amber apply bar runs along the bottom.

The pipeline band, its next best action, the queue's tabs and the key-hint block are gone. The
state segment and the rail replace the steps and the tabs; the keys are in the tooltips, in one
line of the activity strip and in Help.

- **Title row**: the title (its tooltip: "Press ? for every key of Review."), then:
  - the **state segment** (`reviewStateSegment`): **To decide**, **Approved**, **Applied**,
    **Kept** and **Skipped**, each with its count. At most one is chosen; choosing the chosen one
    again shows every state. Review opens on To decide, or on every state with
    `review_start_state`. A decided row stays where it is until the state, a filter or the search
    changes; the counts change at once;
  - the **progress line** (`reviewDecidedProgress`): "37 of 214 decided · about 20 min · 5 min
    in bulk" over a slim bar. Decided means approved or applied; the times come from the two
    approval paces Home shows (`application/review_pace.py`): one at a time, and in bulk where a
    bulk action applies (two or more left: whole bulk actions of the usual size);
  - **Identify more…** (`reviewIdentifyMoreButton`): it opens Library on the tracks ready for
    provider lookup and writes nothing;
  - the documentation link and **Hide review queue** (`toggleReviewQueueButton`, quiet), which
    hides the rail and the list to give the proposal the width.
- **Filters rail** (`reviewFiltersRail`, 220 px): **Saved queues** (Strong and ready, Needs a
  look, Albums that disagree), **Issues** (Damaged source, Checked by an older version (shown
  while a proposal has it), Another copy exists, Low confidence, Held by you), **What changes**
  (Album, Title, Artist, File name or folder, Cover, Genre, Date, and Composer, Producer and
  Publisher when a proposal changes them) and **Evidence** (the fingerprint, MusicBrainz, Discogs
  and the other kinds of evidence).
  - Each entry shows its live count, which follows the other filters, the state and the search
    (`ui/review_facets.py`: one bit set per facet, so a count costs milliseconds at 300,000 rows).
  - Filters combine: OR within a group, AND across groups. A chip above the list
    (`reviewFilterChipRow`) mirrors each choice; its ✕ removes it.
  - Each group is one box (`reviewRailMembers`: `raised`, a `line` border, a hairline between two
    entries) under a quiet heading in capitals (`label` type, `text-2`) that folds it. An entry is
    26 px high at Medium text: name left, count right in the `text` face.
  - A chosen entry has a check mark, an `accent` outline and `accent-soft` behind it. An entry with
    0 beside the other filters is `muted` and keeps its place.
  - An entry with nothing in the whole list of the chosen state (without the other filters and the
    search) is left out, and a group without entries with its heading; without any group one quiet
    line says so. A chosen entry and the entries of a saved filter always stay. An entry shown that
    falls to 0 leaves only when Review is opened again or the state changes.
  - The tick **Show all filters** (`reviewAllFiltersCheckBox`) under Evidence, without a box, its
    words in line with the entries' names, shows them all; it names how many are left out and is
    not there when none is. It is remembered.
  - Nothing moves when a count changes: the check mark, the longest count of an entry and the
    scroll bar have their own room (the boxes are 204 px wide, wider only where Large text needs
    it for a long word beside a long count). The folded groups and the entries last shown are
    remembered with the room of their counts (`ui-review-rail-v1`): the list opens as it was left,
    before the first count is known.
  - In a page under 740 px the **Filters** button opens the rail alone, 360 px wide, on the left.
  - **+ Save these filters…** in its own box after Evidence names the choices or opens saved ones.
  - **Other lists** opens **Damaged files**, **Your decisions** and the **Inbox** in the
    list's place, under a header with **← Proposals** (`reviewListHeader`).
- **Split**: the rail keeps its width; the list takes two thirds of the width it shares with the
  proposal and the proposal one third, from Review's width and on every resize, until the user
  drags the divider. The dragged share is remembered (`ui-review-split-v1`) and wins. The open
  evidence drawer keeps its own width beside them. In a narrow window, until the user drags, the
  proposal gets at least 420 px (`PROPOSAL_COMFORT_WIDTH`: its decision row on two lines, the Why
  meters side by side) and the list keeps at least 380 (`QUEUE_WIDTH`).
- **List** (`reviewQueuePanel`): the search box (`/`, "Search title, artist, album, file"), the
  count, **Clear filters**, **Mood measurements** and **Columns** above the chips and the table.
  - The columns on screen: Title, Artist, Album, Changes, Confidence and Integrity. **Columns**
    (or a right-click on the header) shows Evidence, State, File and Provider, and the choice is
    remembered.
  - The rows are neutral. Confidence paints the number, the slim Song match
    bar (4A) and its word; State paints a StateBadge with its detail in `text-2`; Evidence shows
    each kind as the same bar.
  - Every header sorts, shows its drag edge, persists its width and scrolls smoothly; refreshes
    update rows in place and keep the user's ordering.
  - **Kept** shows the kept tracks (`reviewKeptView`) in the table's place, newest first, with
    **Show in Library**: their proposals left Review.
- **Bulk bar** (`reviewBulkBar`): while several rows are selected it floats over the list: "5
  selected · Approve 5 · Keep 5 as is · Skip 5 · Review as album… · ✕". Review as album… shows
  only while Album mode is on; ✕ clears the selection. Each button presses the decision Review
  already has, with the same refusals and read-only rules. Nothing in it is amber.
- **Selection summary** (`reviewSelectionSummary`): with several rows selected, the right column
  shows what they share, how they differ, how many are confident and why they were proposed,
  instead of one proposal. When some need a look, **Approve the 4 that agree**
  (`reviewApproveAgreeingButton`) approves the others.
- **Proposal** (`reviewProposalPanel`, the right column: one third by default, at least 240 px): a header with the song in
  `title` type, the artist in `heading` type and its place ("3 of 14 · 95 % match"); the
  damaged-source banner; the folder and the Current/Proposed filename with a durable **Keep
  current**; the comparison of Title, Artist, Album, Album date, Genre, Composer, Producer and
  Publisher, each with Keep current, beside the current and proposed covers. A changed proposed
  value is indigo before approval and outlined indigo once approved; it turns green only when
  written. Genre shows the approved outline on each selected chip. The chips, comparison text
  and inline editor take turns in the same cell. Cancelling edits restores each Keep box's
  previous enabled state, including policy locks. Missing evidence preserves the existing tag.
  The proposal card scrolls as one card, with Why this proposal in it. The decisions card sits
  under it after a 12 px gap.
- **Why this proposal** (`reviewWhyPanel`; the approved design "Review: Why this proposal"):
  0.8.65: a section of the top Proposal card (`reviewMetadataProposal`), under
  its header, folded by default (`review_why_pane_start`) behind a downward caret (an upward one
  folds it again). It is inset 10 px inside the card's 16 px margins, on `raised` with a `line`
  border and `control-radius`; open, it makes the card longer and the card scrolls (no fixed or
  maximum height). Until 0.8.64 it was the proposal pane's own area behind a draggable grip. The
  fold and the folded sections are remembered (`ui-review-why-v1`). It renders the candidate's
  structured why (`domain/why.py`), in this order:
  1. the heading (`display` type, `heading` size), the state word as a pill (`reviewWhyState`:
     Needs your review on `accent-bg`, Approved outlined indigo, Applied `ok`, Kept as is
     neutral) and two meter cards (`reviewWhySongMeter`, `reviewWhyAlbumMeter`: label, value, a
     6 px `accent` bar on `sunk`, a word);
  2. the verdict (`reviewWhyVerdict`, body), the song, album and date in weight 600;
  3. **Check before approving** (`reviewWhyCheck`: `accent-bg`, a 1 px `accent` border, an "!" in
     an `accent` disc), only when the engine gives a reason; **Listen before approving** when a
     reason asks for a listen; **Needs your review** with the generic sentence when review is
     required without a reason. An approved or applied proposal gets the quiet ✓ note instead
     (`reviewWhySettled`: `surface`, `line` border, a ✓ in an outlined `accent` disc);
  4. **How it was decided** (`reviewWhyStepsToggle`, open by default; "in order of precedence"):
     numbered steps (`reviewWhyStep`: a 24 px outlined `accent` number on a 2 px `line` rail; the
     field in `label` caps, a **changes** pill when the value differs from the file; the value in
     weight 600; a caption detail, `mono` for a path, elided in the middle with the whole path in
     its tooltip; **Decided by** and the rule; **Precedence** chips, `reviewWhyChip`: ✓ kept on
     `accent-bg` in `accent`, ✕ overruled on `raised2` in `muted` and struck through, joined by
     "›"; the checks, "✓" lines in `text2`);
  5. **Evidence used** (`reviewWhyEvidenceToggle`, folded; "8 sources · 2 disagree"): one row per
     source in a `surface` list (✓ agrees or leads, "!" and the verdict in `accent` for
     disagrees, "–" informs), name, detail and the verdict word;
  6. **Rules checked** (`reviewWhyRulesToggle`, folded; "14 more · none changed this proposal"):
     the rules that ran but changed nothing, grouped, as `raised2` chips;
  7. **Other notes** (`reviewWhyNotes`), only when an older proposal's explanation held something
     unrecognised, in plain words;
  8. the footer (`reviewWhyFooter`): **Open the full evidence** (`reviewSeeEvidenceButton`, quiet)
     with the `E` key cap, and **Copy as text** (`reviewWhyCopyButton`, quiet), which copies the
     account with the engine's full technical text and versions.

  Folded sections remember whether the user opened them. Nothing in the area is amber (nothing in
  it writes a file). Meaning never rests on colour alone: ✓, ✕, "!", strike-through and the
  verdict words carry it, every chip and row has an accessible name ("File name, overruled"), the
  section toggles are checkable buttons reachable by Tab ("Section expanded"), and the area has no
  rule code, bare version or internal identifier (the guard in
  `tests/ui/test_v08xw_review_why_panel.py`). The one-line **Why:** label it replaced is gone; the
  guided tour's `review-why` stop points at the area.
- **Decision row** (`reviewDecisionBar`, anchored under the Why card; its buttons wrap onto more
  lines when the proposal is narrow): the guidance and the last action's result, then:
  - **Approve** (primary, `A`) as a split button whose menu offers **Approve and apply now…** and
    **Edit proposal values…** (`C`);
  - **Keep as is** (`K`) and **Skip** (`S`);
  - **More**, which holds the selection's writes (**Apply the selected changes…**, **Rename
    only…**, **Remove files…**), **Review as album…**, **Research again**, album-cohort analysis,
    the album rechecks, **Set aside selected proposals**, the reviewer-decision menu, Undo and
    **Activity & Undo**.

  **Evidence (E)** (`toggleReviewInspectorButton`, checkable) sits in the proposal's header. No
  amber button sits in the decision row: approving writes nothing. Each button's tooltip names its
  key.
- **Progress line** (`reviewProgressLine`; at the bottom of Review, above the apply bar, the whole
  width): while an Approve or an Apply runs it names the job and its step ("Applying 1 change ·
  Backing up 1 file to the recovery folder…"; "Approving 1 proposal · Recording the approval…";
  "Writing tags…", "Verifying the file…", "Updating the Library…"), a busy bar (`reviewProgressBar`,
  indigo; a batch's bar shows its share and "2 of 5 files"), and **Cancel…**
  (`reviewProgressCancelButton`, quiet) only while the checks before a write run: they read and
  change nothing. A write itself is never interrupted. While a job works on the selected track,
  its decisions (Approve, its menu, Keep as is, Approve and apply now) and the proposal's editing
  (`reviewProposalContent`: the candidate picker, the field locks, the covers) are disabled with
  the reason in Approve's tooltip; another row stays open for review. An approval being recorded
  holds every decision (one at a time). Nothing slow runs on the GUI thread: the approval, the
  checks, the album cohort of a cover written with the tags, the write and the journal reloads
  run on the window's job base.
- **Hover card** (`reviewHoverCard`, `ui/review_hover_card.py`; the approved hover-card design):
  after about 1 s over a queue row (0.8.65: twice the design's 0.5 s) a card floats beside the
  pointer, 16 px to its right (to its left at the window's right edge), just under the row (above
  it at the window's bottom), and follows the pointer along the row; it is at most 420 px wide,
  never taller than the window, and always inside it:
  - the state pill (`reviewHoverPill`: Needs review, Ready, Approved, Applied) and the file name
    (`reviewHoverFile`, mono, muted, elided);
  - a damaged file's damage first (`reviewHoverDamage`, red outline, the damage banner's words);
  - the verdict (`reviewHoverVerdict`, names bold);
  - the two meters (`reviewHoverSongMeter`, `reviewHoverAlbumMeter`, the Why area's 6 px bar);
  - only the values that change (`reviewHoverChanges`: label, the old value struck through, a
    painted →, the new value; "✓ already right" in `ok` for an album kept);
  - "Check before approving" (`reviewHoverCheck`, `accent_bg`, a ! mark; at most two reasons and
    "and N more in Why this proposal");
  - the footer (`reviewHoverFooter`, `raised`: a dot plus the words for the sources that agree
    (`ok`), disagree (`danger`) and were used (`line-strong`), the rules checked and "Details below
    · E evidence" with a key cap).

  Several selected rows give a summary card ("3 need review · 1 asks for a listen"). It never takes
  focus (`WA_ShowWithoutActivating`, every child `NoFocus`), closes on leaving the row and the
  card, scrolling, any key (0.9.10; `Esc` alone before) or another window, and is built off the GUI thread for the hovered row
  only. `review_row_hover` chooses it, a plain path-and-verdict tooltip or nothing. No amber.
- **Evidence drawer** (`reviewEvidenceDrawer`, `size-side-panel` 400 px): closed by default, opened
  by `E`, **Evidence** or **Open the full evidence**, and kept open by the sticky **Always show
  evidence** box (the `review_evidence_drawer` setting, also in Settings > Identification and
  research > Review). Its header names the proposal, the versions the Why area hides
  (`reviewEvidenceVersions`, caption: "Versions: Original-album verification: version 18 · Rule
  set: version 1") and offers **Research again**; then **The match** (the Candidate
  picker, Release, Edition, Provider, Source and the recording and release confidence charts with
  numeric and screen-reader values), **Statements** (supporting and conflicting evidence, each
  tagged; a `rule_conflict` statement names the rules by their setting labels), **Covers** (the
  provider links, the artwork search panel, the best-first image-only gallery and its actions with
  the amber Embed) and **Record a decision for this track** (the reviewer decisions). Opening it
  pushes the proposal; it never covers it.
- **Apply bar** (`reviewApplyBar`, the PendingBar's Apply variant): shown only while something is
  approved and not written yet: "3 approved and ready to write", what it touches ("Tags in 3 files
  · 1 rename · 2 moves to album folders"), **Review the 3** (chooses the Approved state) and the
  amber **Apply 3 changes…**, whose tooltip names `Ctrl+Enter`. It sits on `write-soft` with a
  `write` border and is the only amber surface of Review. One press applies up to 256 changes as one all-or-restored
  batch (one change goes through the one-track Apply, which also writes the approved cover); a
  larger set says "applied 256 at a time" and the bar stays for the rest. While a write runs, in
  Safe Mode or while the rows predate the last change, Apply is disabled with the reason in its
  tooltip.
- **Apply changes panel** (`reviewApplyPanel`): the progress line while a job runs, then the
  apply bar. 0.8.65: an Apply's progress shows only here and in the activity strip ("Applying 20
  changes · 12 of 20 files done · 60% · about 1 min left · done around 15:40 · Backing up and
  writing <file>…"); the status under the decisions (`reviewActionStatus`) keeps results only.
  It holds no keys line: the key-hint block under the apply bar was removed in 0.8.58.
- **Keys** (`ui/review_keys.py`): the three decisions match their buttons.
  - `A` approve, `K` keep as is, `S` skip to the next proposal that needs a decision (the skipped
    one waits under Skipped).
  - `P` the previous proposal and `J` the next.
  - `U` undo the decision (an approval not written yet waits again; `review.unapprove`), `E` the
    evidence, `C` correct the values (Edit proposal values…), `/` the search box and
    `Ctrl+Enter` the apply bar.
  - `review_k_key` (**The K key in Review**, `previous`) puts `K` back on the previous proposal,
    as before 0.8.58; Keep as is then keeps its button and the bulk bar but has no key.

  They are enabled only while Review is the current workspace and never act while a text field,
  spin box or editable combo box has the focus. 0.8.65: the activity strip's
  line of keys is gone. Each control's tooltip starts with its key ("Approve (A): …",
  `with_key`); Help's Review topic lists exactly these keys, grouped by task (Move through the
  proposals, Decide, Look closer, Write the approved changes; `helpKeyGroup` headings); and the
  first time Review opens after the update the strip says once "Press ? for keyboard shortcuts"
  (`reviewKeysHint`, remembered in `ui-review-keys-hint-v1`). A key never writes by itself:
  `Ctrl+Enter` opens the confirmation.
- **Approval is never write authority.** Every Apply binds an execution snapshot to an approved
  decision before its one confirmation. The approval the user just made is that authority while no
  Apply has used it and its values are unchanged, so Approve then Apply records one "Approved"
  decision; any earlier Apply that used it, any later decision or any changed value records a new
  one (a double "Approved" in the journal is this renewal).

### 9.3a The Inbox pages (0.9.13)

Review > Inbox, a new folder, the comparison, an album, the permission, Settings > Inbox, the runs
in Activity and Add to playlist share one set of parts: `ui/inbox_look.py` (cards, texts, answers,
the joined path), `ui/inbox_styles.py` (their rules, only from the tokens above), `ui/inbox_icons.py`
and `ui/inbox_table.py` (lists that show every row and wrap).

- **One place.** The Inbox takes the whole of Review. A new folder, a comparison and an album stand
  in its place with **← Inbox**; Escape goes back. Only a permission and Add to playlist are dialogs.
- **Nothing is cut off.** Texts wrap, rows of buttons break, and columns stand below each other when
  the room is narrow. A page scrolls only up and down. `tests/ui/tidy_layout.py` checks this for any
  page: no text is cut off and no two overlap.
- **States have words.** Every badge, step and mark has a word beside its colour. An empty list says
  in one sentence what would stand there.
- **"In plain words"** is made of the choices, in whole sentences, in the language of the window.
- **Amber** stands only on what changes files, as everywhere.

### 9.4 Duplicates

Duplicates is built on the Duplicates wireframe around the duplicate-copies rule
(`library.duplicates.audit` / `.remove` / `.restore`), whose removal carries a removed copy's
Plex rating, plays, collections, labels, playlist entries and rating frames to the kept copy.

- **Compare on request:** opening Duplicates reads nothing (neither the copies nor the fingerprint
  look-alikes; Home, Activity and the tour only open it). Before the session's first comparison
  the page is an empty state (`duplicatesEmptyState`): a heading, what comparing does and how long
  it takes on a large library, and **Compare copies** (`duplicatesCompareButton`, primary; it
  reads files and writes nothing). The last finished comparison stays until the app closes.
- **Header:** "N groups · X MB could be freed · removed copies go to the Recycle Bin or managed
  recovery, never deleted", Help, **Compare copies** / **Compare again**
  (`duplicatesCompareAgainButton`), **Cancel** while comparing (`duplicatesCancelCompareButton`:
  the audit stops at its next 25-group progress report and nothing of it is kept) and **More**
  (Fingerprint look-alikes…, Broken albums…, Repair playlists…). Fingerprint look-alikes opens its
  Tools page with Back to Duplicates and keeps the group and member tables, byte verification
  and playback. Preview recounts the recovery scope and shows the keeper and target paths. Apply
  sits in the bottom bar while a preview is open and uses the removal style with one
  confirmation. Managed restores use the write style.
  - A line under it says when and what was compared ("Compared at 14:05 · 6 groups · 200 of 1,234
    look-alike groups compared; Compare more for the rest"), in local time; an error is a red
    banner.
  - While the copies are compared (the first comparison can take minutes on a large library,
    because it checks the files: 200 groups and the whole-album context groups their albums need;
    comparing again is faster), a 6 px progress bar (`duplicatesProgress`) under that line is busy
    while the library is read, then fills with the groups compared; the comparison reads off the
    GUI thread.
  - While a selected group's removal is planned, its note says "Reading what the removal would
    carry…". A removal takes its groups off the list without comparing again.
- **Groups**, a list on the left, keyboard-selectable: one line per group at every Row height,
  the song in `body-strong`, then " · " and the artist in `text-2` (a narrow column shortens the
  artist first), then the copies, what is kept and removed, what decided it, what moves to Plex
  and what it frees. **Compare more** pages on.
- **The copies**, side by side, stacked when the comparison is too narrow for each card's 250 px:
  the kept copy first, its card outlined in `accent` with the solid pill **Keep · best copy**
  (**Keep · your choice** when the user chose it), then each other copy with a **Remove this copy**
  checkbox. Clearing it keeps that copy too. Each card shows the folder or album, File, Quality
  (format · bit rate · sample rate, or lossless), Length, Tags (complete, title and artist only… ·
  on its album or compilation album · reviewed), Cover (its size, none or unreadable, read in the
  background), Plex (rating · plays; "→ carried to the kept copy" where the carry applies; not in
  Plex; Plex not set up) and Play.
- **Why this copy is kept** (`duplicatesWhyKept`, 0.9.10; `ui/duplicate_why.py` builds the
  words from the facts of the decision, `ui/duplicate_why_panel.py` draws them):
  - The title ("Why these 2 copies are kept" for more than one), and one line under it only where
    a setting explains the plan: one lossless and one lossy copy, or whole albums.
  - **Keep**, then **Remove**. Each copy shows what it is ("FLAC, CD quality", "MP3, 128 kbps"),
    its place in `caption`, a badge when it stays and one short reason. With more than six removed
    copies the first five show, then **Show N more copies**.
  - The picture of what decided, for a removed copy: two bars from zero on one scale where more is
    better, or two values one under the other for a name or a folder. The other side is the copy it
    loses to, never simply the group's best. No fact, no picture: only the sentence.
  - `STAGES` gives every step of the ranking its sentence and its picture. A new step without an
    entry fails `tests/unit/test_v0910_why_kept.py`. A missing fact makes the panel say less.
  - **Show every step** (`duplicatesWhySteps`; closed at first, remembered) opens the steps as a
    table: step, copies, result. A copy leaves the table at the step that ruled it out. **Change
    the order in Settings** (`duplicatesOrderSettingButton`) stands beside it.
  - Under 52 letters of width the labels stand above their values and the bars take the whole
    width. Where the table's columns have no room, the steps are a list. Nothing scrolls sideways.
  - The copies are one Tab stop with Up and Down between them; each is one sentence for a screen
    reader. All words can be selected.
- **Actions:** **Keep a different copy** (a menu of the copies not already kept; the choice
  replaces the kept copy of its own format class; disabled with its reason for a group the
  whole-album rule decided), **Check the bytes match** (`duplicates.verify` of the
  group's files, read-only; the result on its own line) and **Remove N copies…** (the `remove`
  kind), which asks once through the structured confirmation: every copy that leaves and every
  carry (Plex rating, plays, collections, labels, rating frames, reviewed tags), problems first.
  The completion message's Undo restores the run (`library.duplicates.restore`) after its own
  confirmation. The actions keep their place, disabled, while no group is selected.
- The selected group's removal is planned in the background (`library.duplicates.remove.preview`,
  read-only) so the Plex row and the confirmation are ready; Remove reuses that plan when nothing
  changed, and the execute re-plans and refuses any change.

### 9.5 Activity

Activity (`ui/activity_workspace.py`, `ui/activity_wiring.py`, `application/activity_feed.py`)
replaced the History workspace and the transaction drawer as
the place to see and undo what happened (`activityPage`).

- **Title row**: **Activity**, "What happened, newest first", **Search activity**
  (`activitySearch`: titles, artists, albums, folders) and **All journal entries**. Below it the
  filter chips (`activityFilters`: Everything, File changes, Decisions, Duplicates, Plex, Tools,
  Scans, and Inbox once an Inbox folder has worked; the Review chips' look; each at its own width,
  wrapping onto a second line when the row is narrow, never squashed). The rows are
  read a page at a time (200, `DEFAULT_ACTIVITY_LIMIT`) with the filter and the search (typing
  waits 350 ms); **Show 200 more** (`activityShowMoreButton`, quiet) is the list's last row and
  reads the next page, up to 1,000.
- **Interrupted changes first** (`activityInterruptedBanner`, `danger-soft`): "1 change was
  interrupted and needs your choice.", the file and the service's explanation, and the existing
  recovery choices: **Check and settle** (the inventory reconciliation of every eligible item; no
  media write), **Open in Review** and **Details** (the journal's recovery list).
- **Rows** (`activityList`), newest first under day headings (Today, Yesterday, then dates), times
  local. Each row (`activityRow`): the local time, a kind glyph (`activityGlyph`, 32 px,
  `raised-2` with `text-2`; a write's glyph on `write-soft` with `write-text`, a stopped row's on
  `danger-soft` with `danger`) painted like a state badge's glyph
  (`action_icons.ACTIVITY_GLYPH_SHAPES`, at 56 % of the square, the action icons' stroke): a
  pencil for a write, a check for a decision, a circular arrow for a scan, two overlapping squares
  for duplicates, the Plex chevron, a wrench for a tool, a triangle for a stopped row, so each
  kind reads without colour, the sentence in
  `body-strong` and the detail in `caption`, then its action: **Undo…** (`activityUndoButton`, the
  `write` kind, through the one structured confirmation), **Revoke** (`activityRevokeButton`,
  secondary: approvals not applied yet) or **Resume scan** (`activityResumeScanButton`). A row
  expands (`activityExpandButton`, a click, `Space`) to its tracks (`activityTrack`: the title,
  what was written, the folder it moved to) and folds its journal under **Journal: N verified
  steps** (`activityJournalFold`), read off the GUI thread, with **Open all journal entries**.
- **Grouping**: by transaction, by batch, by run (one kind and one source less than ten minutes
  apart; a Full Auto run is one row) and by decision group (approvals an Apply used within two
  minutes are part of it); `history.activity` returns the same rows.
- **All journal entries** (`historyPage` inside Activity): the seven former History tabs and
  **Recent jobs** (the former drawer's table, `jobDrawerTable`, with **Resume Selected Scan**);
  anchored paging, 100 rows per page; every time local. The journal is evidence, never authority.
- The strip's **Activity** (`activityStripButton`), Home's **View** and **All activity**, and a
  completion message's **View** open Activity at the right row.

### 9.5a Tools

Tools is built from `ui/tools_workspace.py`, `ui/tools_list_page.py`, `ui/tools_list.py`,
`ui/tools_checkup.py`, `ui/tool_run.py`, `ui/tool_catalog.py` and `application/tool_states.py`
(`toolsPage`).

- **The list** (`toolsListPage`, 0.9.9): one list, what needs the person first. From the top:
  - the title and the search (`toolsFinder`) with its keys beside it (`Ctrl+K`, which goes there
    from every page);
  - while a tool runs, a line in the accent colour (`toolsRunning`): its name, how far it is, **Show
    …** and, when another tool waits for it, **Don't wait**;
  - the check-up's panel (`toolsCheckupHeader`): when it ran, what it found, **Check again** and the
    page's primary button **Review N findings**. An empty library gets **Add a music folder** here;
  - the filters with their numbers (All, Needs attention, Never run, Reads only, Recently used) and
    **Collapse all groups**;
  - the groups (`toolsGroup_plex`, `toolsGroup_servers`, `toolsGroup_tags`, `toolsGroup_audio`).
- **A group** is one panel. Its heading (`toolsGroupHeader`) is a button that folds it: a painted
  triangle, the name (`heading`), a note with the number of tools and one badge that sums up its
  tools. The first group with something to do is open; what the person folds stays folded.
- **A row** (`toolOpen_<key>`) is a button, 44 px or higher, with a line between rows:
  - the name (`body-strong`) and what the tool does (`caption`, `muted`);
  - what it changes, as on its page: *Reads only* outlined, *Changes …* in `write-text` on
    `write-soft`;
  - its badge. What needs the person, what is well and what is damaged are a `StateBadge`. The last
    run is grey and solid (`toolFactBadge`); an old result and "Select tracks first" are grey and
    outlined. A tool without a saved result has no badge.
  - *OK* is only for a check that read everything. Files that were not read ("2 not checked") or
    never checked ("2 never checked") take it away, and so does a saved result without a scope
    ("Check again").
  - A group's badge is green only when each of its tools that checks the whole library is clear.
    Before that it is a grey `toolFactBadge` ("3 of 5 tools up to date") that names the others in
    its tooltip.
  - The badges never shrink: where the words get less than 34 letters, the badges go under them
    (`WordsFirstLayout`).
- **The search** replaces the list with its results: the name, what the tool does or the word that
  matched, and the chosen row in `accent-bg`. No match offers the closest tools and Help; Enter
  opens the closest one when there is only one. A screen reader hears the number of tools found.
- **Plex not set up**: the Plex group shows a note with **Set up Plex** above the tools that work
  without it, and its heading says how many need Plex.
- **Library check-up** (`toolsCheckup`, 0.9.9) is a page of its own with **Back to Tools**:
  - the title, when it was checked and what that read; **Check again** is primary, **Deep check…**
    asks first (`deepCheckDialog`), with what it would read, where it runs and how long that takes.
    **Start** waits until that is counted;
  - **Needs you**: one table (`toolsFindingList`), the largest number first. The number is in the
    display font (`heading`), then what it counts and its tool, when it was checked, and **Review
    N**. An old result has an outlined **out of date** badge and **Check this again**, or **Open**
    where opening the tool starts no check. Eight rows show; **Show N more** adds the rest. Damaged
    files are always among the eight;
  - tracks without a cover in a panel of their own, then the quiet lines **All clear**, **Out of
    date** and **Not checked here**, then the deep check with its weekly time;
  - nothing to do: a green line, only when nothing is out of date, unread or without a cover. Failed
    reads are red and keep the last list with its time.
  - In a narrow window or with Large text the time moves under the words.
- **The five steps** (`toolRunPage`), one reusable page each converted tool fills in through a
  `ToolAdapter`: **Back to Tools**, the title, the description (at most 640 px wide), **More about
  this tool** (its Help topic) and, for a tool that still has a window, **Open the full tool**; the
  step indicator (`toolRunSteps`: Audit ›
  Review results › Preview › Apply › Undo if needed; done steps green with a painted check, the
  current read step filled in indigo, and the file-writing stage outlined in dashed amber); the
  headline with when it was audited and what it read, and
  **Continue** (`toolRunContinueButton`) while an audit is paused; a progress
  row while a step runs (with **Cancel…**, `toolRunCancelButton`, for an audit that supports it,
  and **Pause**, `toolRunPauseButton`, for one that pauses between files: Credits and Comment
  frames; on a paused audit, Audit asks Continue or Start over); the results table (`toolRunTable`:
  a check box, the tool's columns, **Why this**; a row that needs your choice starts unchecked and
  says so; an EmptyState says why it is empty); and the sticky footer with the selection count and
  current action (**Audit**, **Preview N …**, **Apply…**, **Undo…**). Apply appears after a preview
  for the current choices, filters and options, and opens one structured confirmation. **Audit
  again**, **More** and **Use another value…** remain available where applicable.
- 0.8.36: a tool may add a filter row (`toolRunFilters`) above the
  results, **Load more** beside the results count and an options row (`toolRunOptions`) above
  the results. The selected row's full detail sits beside the table in a horizontal splitter.
  The **Results** tab (`toolRunLowerTabs`) sits below the table. Artist names, Release IDs
  and Credits carry every option of their retired windows this way.
- 0.8.37: Copied comments (Comment frames until 0.9.8), Plex artist items and the duplicate copies
  tool and Duplicate albums too. The More menu may hold a tool's second kind of change, drawn in
  `write-text` after a line (Merge duplicate items…, Repair playlists…, Repair Various Artists
  splits): it plans, asks the one structured
  confirmation, then writes. A tool that moves files to the Recycle Bin has the red `remove`
  button in Apply's place (**Remove copies…**) and **Restore…** for Undo. A tool opened from
  another workspace says where Back goes (**Back to Duplicates**, **Back to Library**).
- Converted: Artist names, Release IDs, Credits, Copied comments, Plex artist items, Duplicate
  albums, Files named as another format. Read cover facts and Full decode check (0.9.9),
  Integrity check and Repair files (0.9.10) stand on
  [the redesigned tool page](#the-redesigned-tool-page-099). Plex playlists use five steps
  through Undo when a receipt supports it. Sync to Plex uses five steps ending in verified
  readback.
- **Read cover facts** (`ui/cover_facts_dialog.CoverFactsPage`; Tags and names and the Albums
  view's offer) stands on the redesigned page (`ToolShell`), with Scope, Check and Review.
  - The coverage card: the percentage (`heading`), a thin bar, three numbers (with cover facts,
    not read yet, changed since they were read), when a read last stored some (local time), what
    is read, and a quiet link to the setting for scans.
  - One button at a time: **Read N tracks** (`primary`), or **Pause**, **Continue** and
    **Cancel…** in the running line.
  - The result card: the finished read's sentence, then **Show N albums with a small cover** and
    **Show N albums with mixed covers**.
  - Back returns to Tools or the workspace the read opened from.

  Its badge in the list: Never run (Not started), N to read (Ready), OK · when (Applied).
- **Full decode check** (`ui/decode_verify_dialog.DecodeVerifyPage`; Audio files and Home's
  full-decode line) stands on the redesigned page, with Scope, Check and Review.
  - Four cards for which files; only **Every file again** has a number, the one known beforehand.
    A date or the files read at once stand under the cards for the choice that needs them.
  - A chip for each verdict above the list, and the selected file in full beside it with **Play**
    and **Show in Library**.
  - One amber action, **Replace N from backup…**, for the selected damaged MP3 and FLAC files,
    with its own preview and confirmation; **Undo N replacements…** then stands above it.
- **Genres** (`ui/genres_page.py`, `genresToolPage`; Tags and names) uses the five-step indicator.
  The audit shows the reason and source filters, genre choices and backup space. Its table shows
  each track's current genres, proposed genres, source and evidence. Preview lists the count and
  backup requirements. **Apply…** and **Undo last batch…** use the write action style and each
  opens one confirmation. Pause, Continue and Cancel use the shared controls and show progress
  against the counted scope. **Back to Tools** leaves a running repair in the activity strip.

#### The redesigned tool page (0.9.9)

Every tool moves to one page, `ToolShell` in `ui/tool_shell.py`. A page has the older look or the
new one, never a mix. From top to bottom:

| Part | Class (file in `ui/`) | What it shows |
|---|---|---|
| Header | `ToolHeader`, `TouchChips` (`tool_header.py`) | Back, the name, chips that say what the tool touches, Help, one line on what it does. |
| Steps | `StepRail` (`tool_steps.py`) | Scope · Check · Review · Apply · Done, a short fact under each. A tool that only reads ends at Review. |
| Notice | `ReadOnlyNotice` (`tool_read_only.py`) | A window that only reads says so, with the button that asks to switch. |
| Scope | `ScopeCards`, `CoverageLine` (`tool_scope.py`) | What to check and how much that is. No card is chosen for the person. |
| Result | `OutcomeCard` (`tool_status_line.py`) | How the last step ended, in green, red or neutral, always with a mark and words. |
| Summary | `CheckSummary` (`tool_status_line.py`) | What the last check found, when, and **Check** or **Check again**. |
| Running step | `RunLine` (`tool_status_line.py`) | Progress, Pause, Continue, Cancel. Amber while the step changes something. |
| Filters | `CountChips` (`tool_chips.py`) | One chip is chosen. Each has the number of results in it, for the whole result. |
| Results | `ChangeCellDelegate` (`tool_changes.py`) | Now → After in one painted cell; **Needs your choice** and **Left out** with the reason. |
| Detail pane | `WhyInspector` (`tool_inspector.py`) | Why this change, the values now and after, the file, Play and Show in Library. IDs stay folded. |
| Bar | `ToolActionBar`, `DoneBar` (`tool_action_bar.py`) | What is chosen, why Apply waits, Apply, and Undo after a write. |

Rules of the page:

- **Apply is always in view.** While it is off, the reason stands beside it, not only in a tooltip.
- Apply has no Preview button before it. It plans the ticked changes ("Planning 9 changes…", with
  Cancel), then asks once. Cancel goes back to Review and keeps the ticks.
- Leaving the tool while it plans gives the plan up. Its question never opens over another page.
- After Apply or Undo only the files it touched are checked again. The rest of the list stays
  ready, and the line under the heading says how many results changed since the check.
- Results of another scope than the page shows are **Out of date**. Apply waits for a new check,
  or for the scope that was checked.
- A tick never moves to another change. A result that comes back different is not ticked.
- A result that Apply left out, refused, failed or could not confirm comes back without its tick,
  and says why. Only one that a cancelled Apply never reached keeps it.
- The header promises only the Undo there is: for the listed changes, and with the chosen
  **Backup strategy**. **Undo for some** stands there when only a part can be taken back.
- A check that did not end says **Not finished**. It never says that nothing was found.
- "Nothing found", a green step and a green card need an answer for every item of the scope. What
  could not be checked, or can't be put right here, is counted and named instead.
- The result card keeps room for its words. Its buttons wrap beside them.
- The current cell has a thin frame along its own edge. Nothing else looks like a check box.
- With the keyboard, the focus goes from Apply to Cancel, and back when nothing is written.
- Tab goes down the page as it is read: header, scope, **Check**, chips and filter, results, Why,
  **Apply**. Shift+Tab goes back the same way. A list is one stop, and so are the scope cards and
  the chips: the arrow keys move inside them. Every stop has a name for a screen reader.
- The page says where the Undo is: here and in Activity, or only here.
- A tool that changes one item at a time has no **Tick all**.
- The question's first column is named for what it lists: Track, Artist, Album or Playlist.
- **Tick all** never ticks a result that waits for the person's decision. When a filter hides
  ticked pictures that Apply includes, the bar and the question say how many.
- Buttons name the result and the count: **Repair 9 files…**, not **Apply**.
- One primary button in each step. Escape goes back only while nothing runs.
- A tool that only reads has no Apply. Its bar holds **More**, when it offers something there.
- The steps, filters, options, chips and bar wrap at large text sizes and in long languages. No
  word is cut.
- Under about 110 letters of width the detail pane stands below the results.
- A result's state always has a word or a mark beside its color.
- A screen reader hears a change as "Now X, after Y".

Styles are in `ui/tool_page_styles.py`.

### 9.6 Settings

The workspace (`settingsPage`) is built from the Settings wireframe:

- **Header.** The title, **Search all N settings…** (`settingsSearchEdit`), the result count,
  **Always show advanced** (`settingsShowAdvancedCheckBox`, `settings_show_advanced`, saved the
  moment it is switched) and the documentation link. Under it one `caption` line in `muted`
  (`settingsInfoHint`) says once how to read a setting's details: "Click ⓘ beside a setting, or
  press Shift+F1 on it, for every choice, its effect, the default and what never changes." No info
  button's tooltip repeats it: a tooltip is the setting's one-line summary.
- **Left column.** The **profile card** (`settingsProfileCard`): **Profile** with its info button,
  the chosen starting profile (`settingsStartingProfileComboBox`; choosing one is Change profile),
  "N settings changed from it" (`settingsProfileChangeCount`) and **Reset N to the profile**
  (`quiet`). Below it the **section index** (`settingsGroupIndex`): the 15 categories in this order: Library and scanning, Inbox, Identification and research, Albums and releases, Tags and names, Covers and art, Duplicates, Audio and formats, Plex and media servers, AI providers, Automation, Plugins, Backups and recovery, Appearance, and Updates and diagnostics; the chosen one is drawn on `surface`
  with a `line-strong` edge. Up and Down move through it.
- **Narrow layout**: below `NARROW_WIDTH` (780 px of workspace: the minimum
  window width, or 1366 px with Help open), or below the width the wide layout's widest group needs
  beside the left column (`SettingsWorkspace.narrow_width()`, measured once per text size), the left
  column moves above the group: the profile
  card as two short rows (Profile beside its choice; its changes beside Reset), the search on a
  row of its own under the title, and the section index as a one-line **Group**
  choice box (`settingsGroupChoice`, in step with the index; Up and Down move between groups; the
  tour's group stop points at it), so the group has the workspace's whole width. Wide windows
  are unchanged. In the narrow layout the section forms put each control under its name
  (`WrapAllRows`), text wraps and a row of controls wider than 260 px stacks; every Settings check
  box is a `WrappingCheckBox`: drawn exactly as a check box when its line fits, its words wrapped
  under the first line beside the box when narrower.
  No group needs a horizontal scroll bar at the minimum window width with Help open.
- **One group at a time** on a `surface` card with a `line` edge and `radius-lg`: its name
  (`heading`), its description (`caption`, `muted`), then its **essential settings section by
  section** (section names in `label` type), then the fold **Advanced · N settings** (Albums and releases counts **rules**), closed unless Always show advanced is on. Search, a documentation
  link, a refused save and a change in the save bar's list open the group and its fold.
- **Setting rows** keep section 6.3: name, info button where it adds something (it opens the
  explanation beside the setting), the
  control; a setting whose value differs from the chosen profile's shows the **Changed from
  profile** chip (`accent-soft`, `accent`; a fact, never amber) and a `quiet` **Reset** between its
  name and its info button.
- **The save bar** (the PendingBar's Save variant, `settingsSaveBar`) sticks to the bottom of the
  workspace: "N unsaved changes" (`body-strong`) and the first changes as old → new in Settings'
  own words (`caption`, elided, the whole list in its tooltip); **Review changes** lists every
  change (choosing one opens its setting); the save result; **Discard** (secondary) and **Save N
  changes** (`primary`, `Ctrl+Enter`). Unlike the component's rule it stays visible when nothing is
  pending ("No unsaved changes", Discard disabled), so the save result and the tour's stop keep
  their place. Leaving Settings, or closing the window with its close button, with unsaved changes
  asks: Save, Discard or Keep editing.

**Where a setting goes is one table**: `SETTINGS_SPLIT` in `ui/settings_layout.py` gives every
setting its group, section and tier (essential or advanced), and the workspace reads nothing else.
The rows are still built by the forms of the former tabs (`SettingsTabFactories`); the workspace
moves each row into its group (`ui/settings_rehome.py`), so every control keeps its object name.
**Starting profiles** (`application/settings_presets.py`: Recommended, which is today's defaults,
Careful, Hands-off and Tags only) give a value to every setting a profile holds; machine paths,
credentials, Network privacy, the Assistant's choices and the window's personal preferences are
never part of one.

Appearance holds Theme, Text size and Row height (section 4.3), Reduce non-essential motion and Windows notifications. Updates and diagnostics holds the update checks and, under Diagnostics and maintenance, the diagnostic log, the portable profiles, database backups and the crash report. AI providers starts with the **Assistant** section (section 9.8a): Assistant, Assistant provider and
Assistant privacy first, then its key row (Store key…, Remove key); Claude model, Assistant model
and Assistant endpoint under Advanced. The panel's **Assistant settings…** opens it.

**Database size** (Backups and recovery): an essential row (`databaseSizeActions`) with the database
file's size in `body` (`databaseSizeStatus`: "21.2 GiB on disk", and the write-ahead log when it
holds data) and **Make the database smaller…** (`databaseMakeSmallerButton`, secondary: it changes
no media file, so never amber), and under Advanced the Database compression choice
(`databaseCompressionComboBox`). The row **Database copies** (`databaseCopiesActions`) follows with
the number and size of the copies BeatNeat made of its database (`databaseCopiesCount`) and
**Review copies…** (`databaseCopiesButton`). Its window (`databaseCopiesDialog`) is a list with a
tick for each copy, what the copy was made before, its date and its size. Under a copy that an open
Undo uses, a second line says so. Its one action moves the ticked copies to the Recycle Bin.

The dialog (`makeDatabaseSmallerDialog`, the Free recovery space dialog's layout: a scrolling body
and a fixed button row) shows:

- its title, one plain paragraph;
- the three steps (compress, schedule, restart: the start writes, checks and swaps the smaller
  copy);
- the backup reminder with the free-space note (`makeDatabaseSmallerBackupHint`);
- a status line;
- the preview lines (`makeDatabaseSmallerPreview`: the saving first, the time, "Nothing is lost",
  then each kind of record with its size now → after);
- a progress bar of the whole scope without text of its own and the line below it with the
  percentage and time left (`makeDatabaseSmallerProgress`, `makeDatabaseSmallerProgressText`);
- and the buttons **Pause**, **Continue** and **Cancel…** (only while they apply), **Close** and
  **Make it smaller** (`primary`: the one confirmation, enabled after the preview).

No rule codes, versions or table names appear.

### 9.7 First-run setup

A guided dialog (`firstRunDialog`) of six steps: welcome, music folders, identification (`fpcalc`,
online lookups, the AcoustID application API key, MusicBrainz), Plex (optional), the Assistant
(optional) and a summary. Each step is optional
and explained, and none needs a command line: keys and tokens go to Windows Credential Manager from
the dialog. Finishing saves through the validated settings path; a scan starts only when chosen, and
setup never writes to the music library.

The Assistant step (0.8.67, `firstRunAssistantStep`) has two option cards (`firstRunOption`, the
chosen one in `accent-bg` with an `accent` edge): **On this computer** and **A cloud service**. Below
them stand only the chosen card's fields, the box **What may be sent to …** (`firstRunSent`) for a
cloud service, the test button and its answer in `ok` or `danger`. Until the step is finished, the
way on reads **Skip this step** and is not the primary button; the test is.

The dialog waits for write access outside Safe Mode. A new library opens it automatically until
the user finishes or closes it once, including when the installer created the database. Older
libraries open it only on request. Help and **Settings > Library and scanning > Folders and scanning > Open setup guide**
offer it again. Closing the dialog or its window cancels the test and clears typed keys.

### 9.8 Help, the tour and the full guide

- **Help** (`helpPanel`, `size-side-panel`) opens with `F1` anywhere, `?` outside a text field and
  the top-bar **Help** button, which toggles it. It shows the focused control's topic (a setting's
  explanation for a Settings control), else the workspace's: a short intro, the workspace's keys as
  key caps (`key` style, `line-strong` edge), related topics, **Settings that govern this screen**,
  **What each state badge means** (the Legend, generated from `STATE_VOCABULARY`), **Take the tour
  again**, **Set up MP3 Cleaner** and **Open the full guide**. Search finds topics, then settings.
  F1 on a setting opens its explanation here. `Esc` closes it and returns the focus.
- **The tour** runs the stops of `ui/tour_steps.py` (navigation rail, Home, Your decisions,
  Library, Approve in Review, Review's apply bar, the write confirmation, the completion messages,
  Undo in Activity (an example row), Activity's filters, the Tools list and a tool's five steps,
  the Settings search, the Settings group index, the profile card's changes from the profile,
  the Settings save bar, Help). Each stop reveals its target's workspace, group or tab and
  scroll position, rings it in
  `accent` (the rest of the window stays usable, nothing is dimmed) and anchors a popover (Step n
  of N, Back, Skip tour, Next or Finish) with `shadow-float`. The completion-messages stop shows an
  example message ("Example: 3 changes applied") whose View and Undo are disabled and connected to
  nothing, removed when the stop ends; Review's apply-bar stop shows the bar with an example count
  and its confirmation stop an example confirmation (`reviewConfirmationSample`), both with their
  buttons disabled and connected to nothing (`TourStep.sample`,
  `GuidanceController.register_sample`). A missing or hidden target is skipped; the tour remembers
  where it stopped and offers to resume.
- **The full guide** (the Documentation workspace) is the user guide and function reference, opened
  from Help and the documentation links. It is built as it is read, and opens looking complete: the
  part it opens on and about a screen below it are built before the first paint, everything not
  built yet keeps a placeholder of about its height (`documentation_estimates`: lines from the text,
  pixels per line learnt from what is built), so the scroll range is close to its final size, and
  what scrolling brings within a screen of the view is built in batches before it is seen, the view
  kept where it was. A long Show/Hide group (Settings in detail) does the same with its paragraphs.
  Callouts use the roles: info is indigo, safety green, warning red and tip neutral. Diagrams are
  authored in the Midnight tokens and recoloured to Daylight from the token map; their amber marks
  only file writes.
  - **Using MP3 Cleaner with AI** (`ai-and-cli-examples`, the last
    section, after the automation material): the `ai-loop` diagram, the three promises as callouts
    (a callout may name its own packaged icon), setup, one heading per goal with the app's icons
    and a **card** per example (`DocCollapsible(style="card")`, `documentationDisclosure`: a
    chevron toggle, the title and the prompt in italics on a `raised` surface with a `line` edge;
    the body opens in place under the title and is built when first opened), then the
    command-line recipes as cards. Operation names are chips in the tones'
    colours (`<code tone="read|write|review">`: green `ok` on `ok_bg` looks only, amber
    `write_text` on `write_soft` changes files or Plex after a preview, indigo `accent2` on
    `accent_bg` goes to Review), with a legend that says it in words.
  - **Code blocks** (`DocCode`, `documentationCode`): the label (PowerShell, JSON, a file name)
    and a **Copy** button (`documentationCodeCopy`, link-styled, Copied for 1.5 s) on a
    `raised2` surface with a `line` edge, the text in IBM Plex Mono (`font_mono`), read-only and
    selectable (`documentationCodeText`), wrapping at a word boundary or anywhere inside the
    column, so it never needs a sideways scroll bar, and exactly as tall as its wrapped lines.
  - A section that holds a diagram, a code block or cards has a Preferred vertical policy: a
    section's size hint is its height at its widest child's width (a 960 px diagram), and Maximum
    held a narrower section to that, cutting its paragraphs off. The other sections keep Maximum.

### 9.8a The Assistant

The Assistant (`assistantPanel`, `size-side-panel`, built from the Assistant wireframe) opens with
the top-bar **Assistant** button (`assistantButton`, before **Help**; a speech bubble with a spark)
and `Ctrl+Shift+A`; it shares the right side with Help, so opening one closes the other, and `Esc`
closes it and returns the focus. From the top:

- the header: `ASSISTANT` (`label` style, `muted`), the provider and model as a quiet chip with a
  menu (**New chat**, **Assistant settings…**, **Store key…**) and **Close**;
- one `caption` line: "Sees: Library · 3 selected tracks. Reads and proposes; you decide what
  runs and confirm every write.";
- an error banner (`danger-bg`, `danger` edge, `control` radius) with **Dismiss**: errors are
  banners, never completion messages;
- until the Assistant is ready, one setup card (`raised`, `panel` radius; a `heading` title, a
  sentence and one primary button): **Choose a provider…**, **Store key…** or **Confirm and
  start** (with **Change what is sent…**); nothing is sent before **Confirm and start**;
- the conversation: your question right-aligned on `accent-bg`, the answer on `raised` (plain
  text), then a `caption` note when it was cut short or declined, the result links as quiet buttons
  ("Show the 38 albums in Library", "Open Review"), the activity line in `caption` ("Read: library
  search, albums · Offered Deep Research of 43 tracks (not started)") and, when it offers to prepare
  proposals, the offer card (`surface`, `line` edge): the question "Prepare proposals for 43 tracks
  with Deep Research?" (`heading`), its reason, a `caption` state ("Nothing has started…") and the
  primary **Start Deep Research** with the quiet **Not now**. Nothing starts without that click;
  the click checks again and a refusal shows in the card's state ("Not started: …") with the buttons
  kept. Once started the card says "Deep Research of 43 tracks started", follows it to "Prepared:
  12 proposals in Review" and offers the primary **Review them**; **Not now** leaves "Not started",
  and a newer offer or a new chat expires an offer that was not started. A stop is a quiet note in
  the conversation;
- the input (three lines; `Enter` sends, `Shift+Enter` breaks the line), the `caption` line that
  says what is sent and the chat's tokens ("Sends titles, artists and albums; folder paths hidden ·
  this chat: 4,210 tokens"), **Stop** while it works and the primary **Send**.

Nothing in the panel is amber: the Assistant never writes, and its proposals reach the amber Apply
only through Review. It keeps the side panel's width at Small and Large text; long words wrap.

### 9.9 Write dialogs

The only loud surface in the application. Every write that Review starts (Apply of one track, of a
selection or of the apply bar's batch, Approve and apply now, Rename only, a cover embed, a move to
the Recycle Bin and every Undo) asks **once**, through one reusable component,
`ui/write_confirmation.py` (`WriteConfirmationSpec`, `WriteConfirmationPanel`, `confirm_write`);
later workspaces call the same component. An older `WriteDialogSpec` converts with
`spec_from_legacy` ("Field: before → after" lines become table rows).

0.8.65 (summary first). The dialog takes
its width first (900 px, at least 720, within the screen) and then the height its content needs
at that width (within 85 % of the screen), so no band is left above the title. The title and the
chip ("Changes files", `write-text` on `write-soft`; `danger` for a removal, `accent` for a change
of no file) share one line, with **Writing should take** on the right (from the journal's pace of
clean file Applies, `ui/apply_summary.write_pace_seconds`; hidden without enough history). Under
the problems, the write band (`write-soft`) shows the files and the changes as figures beside the
summary. A batch whose rows name their files (`ChangeRow.file`, set by Review's rows) then shows
`ui/apply_summary_view.py`: **Changes by kind** and **Fields changed most** (ranked bars in
`chart-1` and `chart-2`), **Most changes** (albums or artists, `chart-3`) and **Needs care**; and
**Show every change** opens the list (`ChangeList`: pages of 50 with the shared `PageControls`, a
search, kind filters with counts, sorting across every change; only the page's rows are table
items). From 500 files the charts fold while the list is open. One file shows its changes at once
(no Track column). The summary of a large batch is counted off the window's thread. Any other
confirmation keeps the plain list, a page at a time.

After its review (0.8.65), nothing walks every change on the window's thread once a batch has
more than 400 rows:

- The mode is first taken from the first page of rows, then settled by the count; a summary
  that turns out to be a plain list or one file steps aside.
- Until the count is in, the write button and `Ctrl+Enter` are disabled, with "Counting the
  changes…" beside the button. A failed count opens the plain list, its rows built by the worker.
- The search, the kind filters and the sort of a list over 400 changes run in a worker over the
  immutable rows; the latest request wins.
- The panel's accessible description lists the first page and the summary's figures. The
  table's describes the shown page ("Changes 1-50 of 6,000, page 1 of 120: ...").

The other review fixes:

- A row without its file joins a file only when its track label names exactly one file;
  otherwise the plain list is kept.
- Albums group by title and album artist, and playlists by path. Copies that share a label
  show their file under it, and the search finds a path.
- The pace pairs `INTENT_RECORDED` with `COMMITTED` over the latest 200 clean operations, keyed
  by database.
- The rows refit when a column's width changes. The stretching last column never counts as
  sized by the user, and a wide Field takes its extra from Track and Now, never from After.
- The deferred scroll is a timer owned by the panel, stopped on close. The dialog releases a
  running worker before it is deleted, and `confirm_write` deletes it once answered.

In order:

1. The title naming the action and its count ("Apply 3 changes") and the chip on its line (before
   0.8.65 an eyebrow above it: "CHANGES FILES", "MOVES FILES TO THE RECYCLE BIN").
2. **Problems first** on `danger-soft`: what was left out and why (a file that changed on disk or
   whose approval is no longer current, a destination that already exists, low backup space). A
   left-out change is not in the table or the count, and stays in Review.
3. The write summary on `write-soft`: what is written ("Tags change in 3 files and 1 file moves to
   its album folder"), that each file is backed up and verified first, and that Activity can undo
   the batch.
4. **One table** of every change, tags and paths together: Track (a track's rows together), Field,
   Now (struck through) and After (`body-strong`); a rename is a File name row, a move a Location
   row. Like every table, each header sorts.
5. The transaction steps, folded under **How this is done**, with how Undo restores the files.
   **Can be undone** is a badge beside the chip; what has no Undo is said in view.
6. The footer: what stays unchanged, the `Ctrl+Enter` key cap, **Cancel** and the one button whose
   words match the title (`write`, or `remove` for the Recycle Bin).

`Enter` never presses the write button, `Ctrl+Enter` does and `Esc` cancels. There is no separate
filename or folder confirmation after the Apply preview: the rename or move is a row of the one
table. Low backup space is a problem line of the confirmation; only an Apply that skips the
confirmation (the opt-in immediate-Apply preference) still asks about it separately. Settings'
backup cleanup and the other workspaces' dialogs keep the earlier write-dialog layout until they
move to the component: an eyebrow naming the operation and its scope, a sentence of context, exactly
what changes with an explicit `UNCHANGED` entry in the `write-soft` summary, the transaction
sequence, a filename change or a move named as such, the reversibility footnote, then Cancel and the
amber write button.

### 9.10 Analytics

The workspace before Settings (`analyticsWorkspace`). Read-only: no amber anywhere.

- **Title row**: the title and one caption ("Every chart opens its tracks in Library. Nothing
  here changes files.").
- **Filter row**, one row above everything it scopes: **Folders**, **Genres** and **Years**
  (menu buttons naming their choice: "Genres: Rock", "Folders: 2 chosen"), **Clear filters**
  (quiet, only while a filter is set), the read time in `caption`, and **Export** (the tab as CSV
  or PNG). The filters scope every figure computed from the tracks; a `caption` line under the
  tabs says so on a tab that also shows unscoped figures (over time, changes, Plex, providers).
- **Tabs** (`analyticsTabBar`): Overview, Collection, Formats & quality, Lengths, Time, Genres,
  Artists & albums, Health, Changes, Plex, Providers; the selected tab is underlined in `accent`.
- **The tab**: its headline numbers as stat tiles (`statRow`, `statTile`), then its charts as
  cards (`chartCard`: title in `heading`, a `caption` subtitle, **Table** and **Export** in the
  header, the legend, a note and a quiet drill link at the foot) in as many columns as fit (one to
  three, a card at least 330 px at Medium text and never narrower than its own minimum, so the
  page never scrolls sideways; the columns follow the page's width).
- **Stat tiles are one height** (a row with tiles of different heights reads as broken): a row's
  tiles sit in as many columns as fit (two to six, a tile at least 150 px at
  Medium text), balanced so a second line is as full as the first (six tiles: 6, 3 + 3 or
  2 + 2 + 2), and every tile takes the tallest one's height at that width. A long label or
  `caption` detail wraps; a value too long for its tile ends in "…" with the full value on hover;
  the text sits at the top of a taller tile. `tests/ui/test_v0821_analytics_kpi_heights.py`
  checks every tab with tiles in Midnight and Daylight at 1366 and Large text at 1024.
- **Names and No genre**: a genre, artist or folder grouped without regard to case is labelled with
  its most common spelling; tracks with no genre or a junk genre (the `junk_genres` setting) are one
  **No genre** bar or tile, labelled the same on every tab, with its share of the Library's tracks.
- **Drill-down**: a mark, tile or the card's link opens what it counts. In Library the slice is
  named in an `accent-soft` chip above the table ("From Analytics: Files by format: FLAC · Genre:
  Rock") with **Clear**; Library lists exactly the bar's count.
- **States**: reading keeps the previous render dimmed; an empty figure says why in its place
  ("No changes were applied in the last 12 months."); a failed read is a `danger-soft` banner with
  **Try again**, never a completion message.

---

## 10. Table behaviour

Applies to every table: Library, Review, Duplicates, Activity's journal, scope and the tools.

- Every header sorts; the active column shows a filled caret in `accent`.
- **Sorting is SQL-side** so ordering stays global across pages.
- Every column resizes by dragging its right edge (minimum 56 px). Widths and sort order persist
  per workspace.
- **The columns fit the table's width** (`ui/table_fit.py`): elastic columns
  (Library's Title, Artist, Album and Folder) share the width in proportion to their default
  widths, each at least its minimum in characters of the table's font (so it grows with Text
  size), and elide their text with the whole value on hover; compact columns (Year, Length, Format,
  State) keep their content width (the widest value or badge, and the column title); other columns
  keep their width. A column the user resized keeps the user's width, remembered with the layout
  (`user_columns`), and the rest fit around it; **Fit columns to the window** (the header's menu)
  gives it back. Without an elastic column the last visible column takes the rest. Library,
  Review's queue, the Albums list, Activity's journal and recent jobs, Duplicates' look-alike tables
  and the Research results fit this way.
- Row height follows the Row height and Text size settings (section 4.3).
- Selected rows show an `accent-soft` tint and an accent bar on the leading edge.
- Horizontal overflow scrolls per pixel, and appears only when the minimums do not fit; no column
  is silently removed.
- Hovering a cell shows its complete text (a cell's own tooltip first, such as the Library
  Folder's full path) and never changes selection. Double-clicking a row opens that exact file in
  the registered player; Enter is the keyboard equivalent (in Library on the focused row).
- A table may keep detail columns hidden behind its header's column menu; one column always shows
  and holds the select-all checkbox (`CheckableHeaderView.checkbox_section`).
- Right-clicking a row of a track list (or `Shift+F10`, the Menu key) opens the list's track menu
  (section 6.5); right-clicking the header opens its column menu.

---

## 11. Rules this design commits to

1. Amber appears only on controls and summaries that change files. A screen with no amber cannot
   modify a file.
2. Every state shows its word and its glyph; colour is never the only signal.
3. Every write dialog states what changes, what stays the same and the transaction sequence before
   its buttons.
4. Every focusable control shows the focus ring; pointer targets stay at or above 24 × 24 px.
5. Every text pair passes 4.5:1 and every control boundary 3:1, in both themes.
6. Badges and Help's state-badge page (the Legend) come from one vocabulary map.
7. Every setting is selectable and has an explanation; no internal rule code appears where a user
   reads.
8. Errors are banners, never transient messages.
9. Nothing in Settings can authorize a write.
10. Plain language: sentence case, verbs that name the result with counts, an ellipsis only before
    a confirmation.

---

## 12. Building it in Qt Widgets

| Piece | How |
|---|---|
| Token themes | Token dict + regenerated QSS: `THEME_TOKENS` and one `string.Template` in `ui/theme.py`; `stylesheet_for_theme(theme, font_size)` renders it. |
| Follow Windows | `ui/appearance.py`: `appearance_stylesheet` resolves `system` with the colour scheme; `WindowsThemeFollower` re-applies it on `colorSchemeChanged`, only when the shown theme changes. |
| Type | `TYPE_SCALE` and `TEXT_SIZE_FACTORS` give every `font-size`; `DISPLAY_FAMILIES`, `TEXT_FAMILIES` and `MONO_FAMILIES` every `font-family`. A new label takes a style with the `typeStyle` property (`title`, `heading`, `body`, `bodyStrong`, `label`, `caption`, `mono`, `key`), never an inline size, so the Text size scales it. |
| Rows | `table_row_height(font_size, row_height_mode)`; the main window applies it to every table at start and on save. |
| Fonts | `ui/fonts.py`: `register_bundled_fonts()` runs after the `QApplication` exists and before the first window. |
| Badges | `StateBadge(state_key)`: a `QLabel` with `tone` and `emphasis` properties and QSS attribute selectors. |
| Buttons | The `kind` property and `QPushButton[kind="…"]` selectors (section 6.1). |
| Rule names | `ui/rule_names.py`: `plain_rule_text`, `conflict_status`, `conflict_lines`. |
| Shadows | One `QGraphicsDropShadowEffect` helper on floating widgets only. |
| Help and tour targets | Name targets by `objectName`; a UI test fails when a target is missing. |
| Reduced motion | Skip fades and stop the pulse when Qt reports no animation or the setting is on. |

---

## 13. Changes from the earlier contract

The refresh replaced an earlier interface contract. What changed, and why:

- Every Midnight and Daylight value comes from the design tokens. `line2` gave way to `line-strong`
  for control boundaries (it was 1.7:1, now at least 3:1) and to `line` elsewhere; `warn`, `warn2`,
  `warn_bg` and `warn_bd` gave way to `write-text` and `write-soft`, used only beside writes; the
  `idle` and alpha border keys are gone; soft fills are solid. `muted`, `danger` and the Daylight
  `accent` and `ok` were refined to pass contrast on every surface.
- State badges moved to four tones with solid and outline emphasis and a glyph. Read is neutral,
  not green; Approved is indigo, not green; Blocked and the no-result states are no longer amber.
  The read-only chip is neutral with a padlock.
- Undo buttons are write buttons (amber), and buttons that write tags (unify artist names, repair
  credits, repair release identifiers, Full Auto's Undo selected) moved from the remove style to the
  write style.
- The type sizes collapsed onto eight styles, and the Text size setting scales all of them. The Row
  height setting replaces the earlier "no density mode" rule: the table still shapes itself through
  sortable, resizable columns, and the row height is a personal preference.
- The fonts are bundled open-licensed families instead of whichever Windows fonts were installed.
- Follow Windows replaced the native System palette as the third theme choice and is the default
  for new installations.
- Rule codes left the interface: explanations, the Settings rule-conflict row and Review's
  rule-conflict evidence name rules by their setting labels.
- **Two bans of the earlier contract are lifted.** It excluded library statistics from the
  interface and had no notification system. Completion messages confirm finished jobs with Undo,
  with Windows notifications for long jobs that finish in the background. Library statistics are
  collected as daily snapshots, and Home shows them as charts. Both follow the rules above:
  statistics and charts never use amber or state colours, and errors stay banners. Dashboards that
  imply capabilities the application does not have, telemetry and decorative graphics remain out.
- **The shell.** The top bar has no Legend button (Help replaced it,
  and the Legend is Help's state-badge page); Home is the startup workspace; Help is a side panel;
  the guided tour and the first-run setup replaced the setup checklist.

## Related documentation

- [Documentation index](../README.md)
- [UI design target](README.md)
- [User guide: the desktop app](../user-guide/the-desktop-app.md)
- [Data safety](../data-safety.md)
