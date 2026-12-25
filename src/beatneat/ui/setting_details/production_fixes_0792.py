"""Explanations of four settings: files whose decoded audio runs far longer than their header
(Settings > Library, beside the unreliable file header); reviewed covers their provider re-encoded
and pinned Cover Art Archive renditions that fail (Settings > Library, beside Reviewed covers:
Discogs reviewer download); and the runs a drain paused, which the restarted API server resumes
(Settings > Integrations, below Run retention).
"""

from __future__ import annotations

from beatneat.ui.setting_details.model import SettingDetails, choice

DETAILS: dict[str, SettingDetails] = {
    "duration_mismatch_hold": SettingDetails(
        decides=(
            "What happens to a file whose decoded audio runs materially longer than the "
            "length its MPEG header gives (a Xing or Info frame count, or the frames the "
            "reader counted): more than 15 % and more than ten seconds longer. Such a file is "
            "damaged or several recordings joined into one, and neither length is the song's. "
            "Research (Process To Approval, Deep Research) marks every proposal "
            "`duration_mismatch` (damaged or concatenated) and compares the header's length, "
            "the first recording's; Full Auto holds the whole track for a listen "
            "(`duration_mismatch`); Review shows the reason; the audio-integrity audit (the "
            "audio-integrity check, whose findings Review and Activity show) reports the "
            "finding `duration_mismatch`. A header that claims more than the decoded audio is "
            "the unreliable file header, not this."
        ),
        options=(
            choice(
                "hold_for_listen",
                "Hold it for a listen · Recommended",
                "The file is marked duration_mismatch, research compares the header's length, and "
                "Full Auto writes nothing for the track until someone has listened (Review).",
            ),
            choice(
                "decoded_length",
                "Compare the decoded length",
                "Research compares the decoded length and the unreliable-header rule "
                "(Unreliable file header) decides the Full Auto hold; Review and the audit "
                "still name the mismatch.",
            ),
        ),
        default=(
            "Hold it for a listen: such a file typically holds several recordings' worth of "
            "audio behind one song's header, so neither length identifies the song and only a "
            "listen tells what the file is."
        ),
        example=(
            "A file whose header says 4:19 while its audio decodes to 17:15 (or 5:06 against "
            "20:27, 3:16 against 13:08). With Hold it for a listen research marks it "
            "duration_mismatch, Full Auto holds the track and Review says damaged or concatenated; "
            "with Compare the decoded length research compares 17:15 against the song's "
            "recordings."
        ),
        interactions=(
            "Unreliable file header holds a file whose header claims more than its audio. "
            "Source recovery and the duplicate-quality model read the audio-integrity "
            "findings whatever the value."
        ),
        when_to_change=(
            "Choose Compare the decoded length only if the library holds deliberate continuous "
            "mixes whose header lengths are wrong."
        ),
        safety=(
            "The setting holds or allows writes; it never deletes, trims or splits a file. A "
            "reviewer's own approval of the track is written as it stands, through the preview, "
            "a verified backup and Undo."
        ),
    ),
    # Runs a drain paused, resumed by the next API server so a deploy need not wait for them.
    "operation_runs_resume_after_restart": SettingDetails(
        decides=(
            "What the restarted background server does with the operation runs a drain "
            "paused. A deploy drains the server with `automation drain --stop-runs` (the "
            "writer handover with `stop_runs`): every run stops at its next safe boundary as "
            "`paused` with `stop_reason` `drain` (a tranche job between two tracks of a Full "
            "Auto batch, between two recorded decisions or two checked files; Deep Research "
            "between tracks) and the server exits once nothing is in flight. When the new "
            "server has taken the writer lease, finished its startup recovery and accepts "
            "writes, it looks at those runs once; Activity reports what it did under `runs` "
            "`restart_resume`."
        ),
        options=(
            choice(
                "automatic",
                "Continue them when the server is back · Recommended",
                "Each run a previous server's drain paused is resumed as Continue without "
                "arguments would resume it (the same arguments, the items it had not "
                "finished, admitted to its lane like a submit), when its resume needs no new "
                "preview: a tranche job, Library processing, Deep Research, identification, "
                "the Full Auto plan, the Plex check, the planned batches. A run that binds "
                "its preview (Full Auto, confirmed Plex sync, the duplicate removals ...) "
                "stays paused and is listed with the reason `needs_confirmation`.",
            ),
            choice(
                "manual",
                "Leave them paused for Continue",
                "Every run the drain paused stays paused until someone resumes it "
                "(`automation runs resume <run_id>`, Continue); `restart_resume` lists them "
                "with the reason `manual`.",
            ),
        ),
        default=(
            "Continue them when the server is back: a Running a reviewed tranche job can run "
            "for many hours, and a deploy should not wait for it; with the drain's pause "
            "resumed by the next server, a deploy costs the track in flight instead of the "
            "whole job."
        ),
        example=(
            "A tranche job is writing track 380 of 1,200 when a deploy runs `automation drain "
            "--stop-runs`: track 380 finishes, the run is paused (drain), the server exits, the "
            "new version is installed and `automation api` starts. Once its recovery has "
            "finished the server resumes the run as segment 2: tracks 1-380 keep their receipts "
            "and are not written again, 381-1,200 are planned and written, then the Plex check, "
            "the finish step and the unwritten check run over all 1,200. With Leave them paused "
            "the run waits until `automation runs resume <run_id>`."
        ),
        interactions=(
            "Only the background server resumes runs on its own; the MCP server (a stdio MCP "
            "server lives only as long as its client) and a one-shot `automation call` never do. "
            "Runs an operator paused (Pause, also when requested before the drain), "
            "interrupted runs (a process that ended without a drain: resume them as new runs "
            "with Continue) and cancelled runs are never resumed on their own. Research "
            "beside writes decides as for a submitted run whether a resumed write waits for "
            "research on its files; Run retention keeps paused runs until they are resumed."
        ),
        when_to_change=(
            "Choose Leave them paused when a deploy changes how the paused work would be done and "
            "you want to look at the new version first (then resume each run yourself), or when "
            "a server is started only to read."
        ),
        safety=(
            "The server never resumes while it is read-only, recovering or draining, resumes "
            "each run once (the resume claims the paused run in the database, so an operator's "
            "resume at the same moment is refused, not doubled), and a resumed run does exactly "
            "what the run did: every write still goes through its preview binding, a verified "
            "backup, the journal and Undo, and a tranche job never writes an item twice."
        ),
    ),
    # Reviewed covers whose provider re-encodes the image or fails one rendition.
    "reviewed_cover_reencoded_pin": SettingDetails(
        decides=(
            "What a reviewed cover pin (an image URL with the SHA-256 of the bytes the "
            "reviewer viewed) accepts when its provider later serves the same picture in "
            "other bytes, as Deezer's and Apple's image servers do when they re-encode an "
            "image. The download is accepted when it is the pinned picture, shown either by a "
            "reference of the pinned picture (a discovery preview still held with exactly the "
            "pinned bytes, the reviewed-cover store's copy of them, the pin's own "
            "`perceptual_hash`; difference hashes within 8 bits; `reviewed_cover_match` "
            "`held_preview`, `reviewed_cover_store`, `viewed_perceptual_hash`) or by the "
            "tool's own record of the pinned bytes: the fingerprint of every preview the "
            "cover search and Find a Representative Image showed (kept 12 hours by its "
            "SHA-256), the fingerprint a reviewer decision recorded with its cover "
            "(`cover_reference`, from the bytes the tool knew by the pinned SHA-256 when the "
            "decision was recorded) and the one a cover retry kept. Such a download must keep "
            "the pinned image's size, be within 4 bits of its 64-bit difference hash and "
            "within 6 grey levels of it in every cell of a 32 x 32 sample: "
            "`reviewed_cover_match` `perceptual_reencoded`, with the reference, the distances "
            "and the tolerances in `reviewed_cover_evidence` (the preview, the Full Auto "
            "item's `artwork_reviewed_cover_evidence`, a tranche item, the artwork journal). "
            "Read by Full Auto's `artwork_choices` (a tranche job's cover pins), a held "
            "track's cover, the cover retries (`artwork.cover_retries.*`), the cover-only "
            "write, the cover write with a reviewer URL and the preview's reviewed-cover "
            "prefetch."
        ),
        options=(
            choice(
                "perceptual_match",
                "Accept the same picture · Recommended",
                "A download in other bytes is embedded when one of the references above shows "
                "it is the pinned picture (`perceptual_reencoded` for the tool's own record); "
                "another picture, a caption added to the same cover or another size of it is "
                "refused (the image differs from the preview) and left for a cover retry.",
            ),
            choice(
                "exact_bytes",
                "Only the reviewed bytes",
                "Only the pinned bytes themselves are embedded: the download or its embedded "
                "rendition must have the pinned SHA-256, else the reviewed-cover store's exact "
                "copy is used; nothing is accepted by its picture (no held preview, no viewed "
                "perceptual hash, no Discogs reviewer download, no other Cover Art Archive "
                "rendition). A re-encoded cover is refused and left for a cover retry.",
            ),
        ),
        default=(
            "Accept the same picture: providers such as Deezer and Apple re-encode their images, "
            "so a reviewed cover often has other bytes on a later fetch, and refusing it would "
            "refuse the very picture the reviewer chose."
        ),
        example=(
            "A reviewer pins a Deezer cover "
            "(`https://cdn-images.dzcdn.net/images/cover/<id>/1000x1000-000000-80-0-0.jpg`) "
            "by the SHA-256 of the preview the cover search showed. Hours later Deezer serves "
            "the same 1000 x 1000 picture re-encoded: other bytes, a difference hash 1 bit "
            "away, no grey cell more than 2 levels off. With Accept the same picture it is "
            "embedded as `perceptual_reencoded`; with Only the reviewed bytes it is refused "
            "and a cover retry is left."
        ),
        interactions=(
            "Reviewed covers: Cover Art Archive rendition compares another rendition with the "
            "same references; under Only the reviewed bytes no other rendition can answer a "
            "pin. Discogs reviewer download (Reviewed covers: Discogs reviewer download) is "
            "accepted only under Accept the same picture. The reviewed-cover store (Reviewed "
            "covers: keep the bytes) keeps the accepted bytes, which answer the pin later; "
            "the cover retries (Reviewed covers: retry alone) keep the pinned picture's "
            "fingerprint for after a restart. Not bound into a Full Auto preview, like the "
            "other reviewed-cover checks."
        ),
        when_to_change=(
            "Choose Only the reviewed bytes when every embedded cover must be byte for byte the "
            "file the reviewer looked at, and re-pinning the covers whose provider re-encodes "
            "them is acceptable."
        ),
        safety=(
            "A cover is never accepted by its URL alone: the pinned SHA-256, or a fingerprint "
            "of the pinned bytes the tool itself recorded, decides. The size, the minimum-size "
            "rule, the allowed image hosts, the backup, the verification, the journal and Undo "
            "apply to every write."
        ),
    ),
    "reviewed_cover_caa_rendition_fallback": SettingDetails(
        decides=(
            "When a pinned 1200 px rendition answers HTTP 500, Full Auto and the cover retries can "
            "still embed the same image's original once it proves to be the pinned picture, rather "
            "than a provider error. A pinned rendition, a thumbnail or the original, counts as "
            "failed when its address answers HTTP 404 or 410 or a 5xx error, or fails in "
            "transport. The Cover Art Archive serves every image at its original and its 1200, 500 "
            "and 250 px sizes and fails single renditions now and then. With other renditions the "
            "same image's original is fetched first, then its other sizes (1200, 500, 250; never "
            "the failed address), and the first that is the pinned picture is embedded: its "
            "SHA-256 is the pin, or its difference hash is within 8 bits of a hash known to be the "
            "pinned picture's (the pin's `perceptual_hash`, a preview of the pinned bytes, the "
            "reviewed-cover store, the tool's own records of the pinned bytes). "
            "`reviewed_cover_match` is `caa_rendition_fallback`; `reviewed_cover_evidence` names "
            "the pinned URL, its failure, the URL used, how it was verified and every rendition "
            "tried (the preview, the Full Auto item, a tranche item, the artwork journal). A "
            "failed pinned rendition is tried after its siblings for six hours, and a cover retry "
            "(the cover retry preview shows `failed_renditions` and `rendition_order`) tries the "
            "other renditions before the failing address. Read wherever a reviewed pin is fetched: "
            "Full Auto's `artwork_choices`, a held track's cover, the cover retries, the "
            "cover-only write, the cover write with a reviewer URL and the preview's prefetch."
        ),
        options=(
            choice(
                "other_renditions",
                "Try the image's other renditions · Recommended",
                "The original first, then the other sizes; the first that is the pinned "
                "picture is embedded (`caa_rendition_fallback`). Without any reference of the "
                "pinned picture nothing is embedded (the image differs from the preview) and "
                "the cover is left for a cover retry.",
            ),
            choice(
                "pinned_url_only",
                "Only the pinned address",
                "Only the pinned URL is fetched (or the reviewed-cover store's exact copy is "
                "used); when it fails the cover is left for a cover retry (`provider_error`), "
                "and the retry asks the same address again.",
            ),
        ),
        default=(
            "Try the image's other renditions: a pinned 1200 px rendition can answer HTTP 500 "
            "while the same image's 500 px rendition and its original answer, and with the "
            "pinned address alone the cover is reported `reviewed_cover_not_applied: "
            "provider_error`."
        ),
        example=(
            "A reviewer pinned `https://coverartarchive.org/release/b8b5e3f5-f78b-45f3-a465-"
            "361470e1028d/46365507838-1200.jpg`, which answers HTTP 500 while "
            "`46365507838.jpg` and `46365507838-500.jpg` answer 200. With other renditions the "
            "original is fetched, its difference hash is the pin's, and it is embedded as "
            "`caa_rendition_fallback` (failure HTTP 500, url the original); with Only the "
            "pinned address the cover is left for a retry."
        ),
        interactions=(
            "Reviewed covers: re-encoded image: under Only the reviewed bytes another "
            "rendition answers a pin only by its exact SHA-256, which a rendition of another "
            "size never has. The cover retries (Reviewed covers: retry alone) record the "
            "failed rendition with the retry. The larger-rendition step still embeds the "
            "largest rendition of the same picture. A Cover Art Archive cover without a pin "
            "(a discovered cover) falls back to its largest thumbnail whatever the value. Not "
            "bound into a Full Auto preview, like the other reviewed-cover checks."
        ),
        when_to_change=(
            "Choose Only the pinned address to embed a Cover Art Archive pin only from the "
            "address the reviewer named, accepting that a failing rendition waits for a retry."
        ),
        safety=(
            "Only renditions of the same Cover Art Archive release and image id are fetched, "
            "on the archive's own hosts; a rendition is embedded only when it is the pinned "
            "picture. Every write keeps the backup, the verification, the journal and Undo."
        ),
    ),
}

__all__ = ["DETAILS"]
