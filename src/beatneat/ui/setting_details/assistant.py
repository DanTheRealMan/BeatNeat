"""Explanations of Settings > Providers > Assistant: the AI Assistant side panel.

The Assistant answers questions about the Library with an AI model the user chose. It reads
through an allow-list of read-only operations and offers Deep Research of exact tracks, which only
the user's click starts; it never writes files, tags, Plex or settings.
"""

from __future__ import annotations

from beatneat.ui.setting_details.model import SettingDetails, choice, level, off, on

_AUTHORITY = (
    "Whatever the provider, the Assistant only reads the Library and offers Deep Research, which "
    "starts only when you click: it never writes a file, a tag, Plex or a setting, every change "
    "still goes through Review, Apply and their backups, and nothing is sent before a provider is "
    "chosen and its privacy choice confirmed once."
)

DETAILS: dict[str, SettingDetails] = {
    "assistant_enabled": SettingDetails(
        decides=(
            "Whether the window offers the Assistant: the Assistant button in the top bar next to "
            "Help, and Ctrl+Shift+A, which open the Assistant panel on the right side of the "
            "window (Help and the Assistant share that side, one at a time). Only the desktop "
            "reads it, when Settings are saved; the automation API, MCP and the terminal have "
            "no Assistant."
        ),
        options=(
            on(
                "The Assistant button and Ctrl+Shift+A open the panel. Until a provider is chosen "
                "and its privacy choice confirmed, the panel only explains what to set up and "
                "sends nothing."
            ),
            off(
                "No Assistant button and no shortcut; an open panel closes and its chat is "
                "dropped. Nothing is sent to any AI provider."
            ),
        ),
        default=(
            "On: the panel is there to be found, and it sends nothing until you choose a "
            "provider and confirm what may be sent."
        ),
        interactions=(
            "Works with Assistant provider, which must be chosen before anything is sent, and "
            "Assistant privacy. Safe Mode keeps the Assistant from sending anything, as it "
            "keeps every network request."
        ),
        when_to_change="Turn it off if you do not want an AI assistant in the window at all.",
        safety=_AUTHORITY,
        example=(
            "Turn this on to open the Assistant for the selected Library tracks with "
            "Ctrl+Shift+A. Provider setup is a separate step."
        ),
    ),
    "assistant_provider": SettingDetails(
        decides=(
            "What you type, the workspace, the selected tracks and the Assistant's read results go "
            "to the chosen service alone; switching starts a new chat and asks to confirm the "
            "privacy choice again. The provider's key is stored with Change… beside Assistant key "
            "and sent only to that provider. Choose Test beside the stored key to check it while "
            "the Assistant is offered, or an AI evidence feature uses this provider."
        ),
        options=(
            choice(
                "none",
                "Not chosen",
                "The Assistant sends nothing; its panel asks you to choose a provider.",
            ),
            choice(
                "claude",
                "Claude (Anthropic)",
                "Anthropic's Claude through its Messages API at api.anthropic.com (HTTPS), with "
                "the model chosen in Claude model and your Anthropic API key. Anthropic's terms "
                "and privacy policy apply to what is sent.",
            ),
            choice(
                "openai_compatible",
                "OpenAI-compatible endpoint",
                "Any service or local server that speaks OpenAI's chat completions (OpenAI "
                "itself, a hosted gateway, LM Studio, vLLM, llama.cpp), at Assistant endpoint "
                "with Assistant model and an optional key.",
            ),
            choice(
                "ollama",
                "Ollama (a model on this computer)",
                "A model you run with Ollama, by default at http://127.0.0.1:11434: nothing "
                "leaves this computer unless the endpoint names another one. No key.",
            ),
            choice("openai", "OpenAI", "Uses OpenAI's API and the key stored for OpenAI."),
            choice("xai", "Grok (xAI)", "Uses xAI's API and the key stored for Grok."),
            choice("gemini", "Gemini (Google)", "Uses Google's API and the key stored for Gemini."),
            choice(
                "lm_studio",
                "LM Studio (a model on this computer)",
                "Uses a local LM Studio server without a key.",
            ),
        ),
        default=(
            "Not chosen: an AI service receives your library's titles and your questions, so "
            "you choose which one, if any."
        ),
        example=(
            "With Claude, asking 'Which of my albums have no cover?' sends the question and "
            "then the album list the Assistant reads (titles, album artists, track and cover "
            "counts) to api.anthropic.com; with Ollama the same stays on this computer."
        ),
        interactions=(
            "Claude model applies to Claude; Assistant model applies to the other providers. "
            "The three named cloud services use fixed addresses. Changing the provider starts "
            "a new chat and asks to confirm the privacy choice again."
        ),
        when_to_change=(
            "Choose a provider to start using the Assistant; choose Ollama to keep everything "
            "on this computer."
        ),
        safety=_AUTHORITY,
    ),
    "assistant_claude_model": SettingDetails(
        decides=(
            "Which Claude model answers when the provider is Claude (Anthropic). The panel "
            "shows the model it uses. The models differ in capability, speed and price per "
            "token; the chat's token count is shown under the input."
        ),
        options=(
            choice(
                "claude-sonnet-5-5",
                "Claude Sonnet 5.5 · Recommended",
                "Fast and capable: answers most library questions well in a few seconds.",
            ),
            choice(
                "claude-opus-5-5",
                "Claude Opus 5.5",
                "The most capable model, for long or difficult questions; slower and about "
                "twice the price of Sonnet per token.",
            ),
            choice(
                "claude-haiku-5-5",
                "Claude Haiku 5.5",
                "The fastest and cheapest model, for simple lookups; it may need more precise "
                "questions.",
            ),
        ),
        default=(
            "Claude Sonnet 5.5: the best balance of speed, capability and price for a chat that "
            "reads the Library."
        ),
        interactions=(
            "Read only when Assistant provider is Claude. Changing the model starts a new chat."
        ),
        when_to_change=(
            "Choose Opus for difficult questions, Haiku to spend fewer tokens on simple ones."
        ),
        safety=_AUTHORITY,
        example=(
            "Choose Sonnet for routine Library questions or try Opus for a longer comparison "
            "that needs more reasoning."
        ),
    ),
    "assistant_model": SettingDetails(
        decides=(
            "Left empty, OpenAI, xAI, Gemini and LM Studio use a listed default such as GPT-5.4 "
            "mini while Ollama and custom endpoints need a name; an unknown name shows HTTP 404 "
            "in the panel. The name must be exactly the server's own, such as gpt-4.1-mini or "
            "qwen3:14b. Machine-local: settings profiles do not carry it."
        ),
        options=(
            level(
                "Empty",
                "Uses a listed default. Ollama and custom endpoints need a model name.",
            ),
            level(
                "A model name",
                "Up to 128 letters, digits and . _ : / @ + -. A name the server does not know is "
                "reported in the panel (HTTP 404) and nothing is retried.",
            ),
        ),
        default=(
            "Empty selects GPT-5.4 mini, Grok 4.7, Gemini 3.5 Flash-Lite or Gemma 4 E4B "
            "for OpenAI, xAI, Gemini or LM Studio respectively. Model documentation checked "
            "November 22, 2026."
        ),
        interactions=(
            "Read for every Assistant provider except Claude. Hosted models with a published "
            "price are listed in the provider guide. The model must support tool "
            "calls (function calling) to read the Library."
        ),
        when_to_change="Enter the model you installed or the one your service offers.",
        safety=_AUTHORITY,
        example=(
            "If your Ollama model is named llama3.1:8b, enter that full name, including the "
            "colon and tag."
        ),
    ),
    "assistant_endpoint_url": SettingDetails(
        decides=(
            "Where an OpenAI-compatible endpoint or Ollama is reached: the base address the "
            "Assistant adds /chat/completions (OpenAI-compatible, usually ending in /v1) or "
            "/api/chat (Ollama) to. Machine-local: settings profiles do not carry it."
        ),
        options=(
            level(
                "Empty",
                "Ollama at http://127.0.0.1:11434 or LM Studio at http://localhost:1234/v1. "
                "A custom OpenAI-compatible endpoint needs an address.",
            ),
            level(
                "http://localhost:… (this computer)",
                "A server on this computer: plain http:// is accepted only for localhost, "
                "127.0.0.1 and ::1, and the addresses it resolves to must all be loopback.",
            ),
            level(
                "https://… (the network or a service)",
                "A server elsewhere: https:// with a certificate this computer trusts; private "
                "addresses are allowed for this host only. No user name, password, query or "
                "fragment.",
            ),
        ),
        default=(
            "Empty: Ollama's own address on this computer, so a local model works without "
            "typing anything."
        ),
        interactions=(
            "Read when Assistant provider is OpenAI-compatible or Ollama, or LM Studio (this "
            "computer only). Change… keeps the key for a custom endpoint. The app sends it "
            "only to this address, without redirects or proxies."
        ),
        when_to_change=(
            "Set it when your model runs on another computer or port, or for a hosted "
            "OpenAI-compatible service."
        ),
        safety=_AUTHORITY,
        example=(
            "For a local LM Studio server on port 1234, the connection address is "
            "http://localhost:1234/v1."
        ),
    ),
    "assistant_privacy": SettingDetails(
        decides=(
            "What the Assistant may send to the provider about your library: with every "
            "question, the workspace you look at and up to 25 selected tracks; with each read, "
            "its results. The line under the panel's input always says which level applies. "
            "Changing it asks to confirm the privacy choice again before the next question."
        ),
        options=(
            choice(
                "tags",
                "Titles, artists and albums; folder paths hidden · Recommended",
                "Tag values (title, artist, album, album artist, year, genre, track numbers, "
                "credits), audio facts (format, length, bit rate) and states are sent; folder "
                "paths and file names are not. Tracks and albums are named by short references "
                "such as t12, which only this window can turn back into files.",
            ),
            choice(
                "tags_and_paths",
                "Titles, artists, albums, and file and folder names",
                "Includes a track's file name and its immediate folder name.",
            ),
        ),
        default=(
            "Titles, artists and albums: questions about a library are answered from its tags, "
            "and paths reveal more about you than they add."
        ),
        interactions=(
            "Applies to every provider (Assistant provider). Credentials, keyring references "
            "and fingerprints are never sent at either level, and no audio is ever sent."
        ),
        when_to_change=(
            "Allow names when asking about folders or distinguishing duplicate copies."
        ),
        safety=_AUTHORITY,
        example=(
            "With the default choice, a question about a selected track can include its title "
            "and playing time. Its file and folder names stay private."
        ),
    ),
    "assistant_send_full_folder_paths": SettingDetails(
        decides="Whether the Assistant may send the full paths of library files and folders.",
        options=(
            level(
                "On",
                "Includes the drive or network share, every parent folder and the file name.",
            ),
            level("Off", "Shares only the names allowed by Assistant privacy."),
        ),
        default="Off. Full paths can reveal your name and the location of your files.",
        interactions=(
            "First choose file and folder names in Assistant privacy. The Assistant asks for "
            "separate confirmation before sharing full paths with its provider."
        ),
        when_to_change="Turn it on to distinguish folders with the same name.",
        safety="This permission stays here. Machine settings and credentials stay private.",
        example=(
            "With this on, an allowed file name includes its drive and parent folders, as in "
            "M:/Music/Alder/Coastlines/03 Low Tide.mp3."
        ),
    ),
}
