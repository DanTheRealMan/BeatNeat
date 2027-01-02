"""Informationals for the Sound workshop."""

from __future__ import annotations

from beatneat.ui.setting_details.model import SettingDetails, choice, level, off, on

_NEW_SONGS_SAFETY = (
    "A recipe never starts on songs that were there before, and never puts a song with added "
    "sound in the place of its original. What it changes in the Library has a backup and Undo."
)

DETAILS = {
    "sound_lossy_source_bits": SettingDetails(
        decides=(
            "An MP3 or AAC song has no bit depth of its own. When it is saved as FLAC, ALAC, WAV "
            "or AIFF, this decides how finely the samples are stored. It adds no quality: the "
            "new file holds what the lossy song held."
        ),
        options=(
            choice(
                "16",
                "16 bit (default)",
                "As on a CD. The rounding is spread as very quiet noise, far below the music.",
            ),
            choice(
                "24",
                "24 bit",
                "Stores the decoded samples more finely. The file is about twice as big.",
            ),
        ),
        default="16 bit, which every player reads and nobody can tell from 24 bit here.",
        example=(
            "A 4-minute MP3 of 9 MB becomes a FLAC of about 20 MB at 16 bit, and of about 45 MB "
            "at 24 bit. Both sound like the MP3."
        ),
        interactions=(
            "A conversion can choose its own bit depth. Lossless songs keep theirs. In "
            "Duplicates, such a file counts as the lossy song it was made from."
        ),
        when_to_change="Choose 24 bit when you will work on the files in an audio editor.",
        safety="The original stays, or goes to the backup when you choose to replace it.",
    ),
    "sound_new_songs": SettingDetails(
        decides=(
            "BeatNeat waits until it finishes tagging each song. You can leave the recipe off, "
            "send copies to another folder or allow changes in your Library."
        ),
        options=(
            choice("no", "No (default)", "Recipes run only when you start them."),
            choice(
                "copies",
                "Only copies in another folder",
                "Each new song gets a copy in the chosen folder. Your Library stays as it is.",
            ),
            choice(
                "library",
                "Also in the Library",
                "The recipe may also write in your Library: beside the song or in its place.",
            ),
        ),
        default="No. BeatNeat makes no copies and changes no song by itself.",
        example=(
            "With Only copies in another folder and a recipe that saves MP3, every album you add "
            "also lands on the stick for the car, already in the right format."
        ),
        interactions=(
            "It needs a recipe, and copies need a folder. Until both are chosen, nothing runs. "
            "This choice belongs to this computer and does not travel with a settings profile."
        ),
        when_to_change="Turn it on when you always make the same copies of new music.",
        safety=_NEW_SONGS_SAFETY,
    ),
    "sound_new_songs_recipe": SettingDetails(
        decides=(
            "Save the steps you want in Tools > Files and sound > Sound workshop, then choose "
            "that recipe here. "
            "Leave this blank to skip those steps."
        ),
        options=(
            level("No recipe chosen (default)", "Nothing runs on new songs."),
            level("One of your recipes", "New songs get the steps of this recipe, in its order."),
        ),
        default="No recipe. Pick one after you have heard what it does to a few songs.",
        example="Pick For the car, which levels the songs and saves them as MP3.",
        interactions=(
            "It counts only while Recipe on new songs is not No. If you delete the recipe, "
            "nothing runs until you choose another one."
        ),
        when_to_change="Change it when your player or your taste changes.",
        safety=_NEW_SONGS_SAFETY,
    ),
    "sound_new_songs_folder": SettingDetails(
        decides=(
            "The folder in which copies of new songs are made, on this computer or on a drive "
            "it can reach."
        ),
        options=(
            level("Empty (default)", "No copies of new songs are made."),
            level("A folder", "Copies go there. Your Library is not changed."),
        ),
        default="Empty. Choose a folder outside your Library, so that copies don't turn up in it.",
        example="D:\\Phone, a folder that your phone's program keeps in step.",
        interactions=(
            "It counts only with Only copies in another folder. While the drive is away, the "
            "copies wait."
        ),
        when_to_change="Change it when the copies should go to another drive.",
        safety=_NEW_SONGS_SAFETY,
    ),
    "sound_enhanced_may_replace": SettingDetails(
        decides=(
            "Whether a song with sound added to it, such as rebuilt highs, may take the place of "
            "its original. The Sound workshop has no such step yet, so Settings doesn't show "
            "this choice."
        ),
        options=(
            on("It may, but you are asked each time."),
            off("Enhanced songs are always copies (default)."),
        ),
        default="Off. Added sound is a guess, and the original is the only real one.",
        example="With Off, an enhanced MP3 is saved as a copy with (enhanced) in its name.",
        interactions=(
            "A recipe on new songs never does this, whatever is chosen here. The choice belongs "
            "to this computer and does not travel with a settings profile."
        ),
        when_to_change="Leave it off. It matters only once the workshop can add sound.",
        safety="Replacing always keeps the original in the backup, with Undo.",
    ),
}
