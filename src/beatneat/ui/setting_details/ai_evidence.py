"""Explanations of Settings > AI providers > AI evidence (0.8.37 part AI).

An AI web research report for hard tracks (Claude or a local model through Ollama) and cover
image understanding (a local or a cloud model). Both are off by default and both are evidence only.
"""

from __future__ import annotations

from beatneat.ui.setting_details.model import SettingDetails, choice, level

_EVIDENCE_ONLY = (
    "Evidence only: an answer is shown in Review's Why area and weighed as evidence; it never "
    "writes a file, a tag, a cover, a Review decision or Plex, and every change still goes "
    "through Review, Apply and their backups. Nothing is sent while the provider is Off, in "
    "Safe Mode or without the cloud provider's stored key. Each key goes only to its provider."
)
_SENT_REPORT = (
    "Exactly this text leaves the computer for each track, with fixed instructions: the "
    "artist, title, album, album artist and year tags, the length (minutes, seconds), the "
    "track number tag, research's three best proposals (artist, title, album, date and score) "
    "and up to eight evidence summaries of the lead proposal (a summary that names a path is "
    "left out). With AI report sends set to tags and names, also the file name without its "
    "folder and the names of its folder and the folder above. Never a drive letter, a share, "
    "a full path, a credential or audio. AI research report list shows the exact text sent "
    "for every track."
)
_BUDGET_RULE = (
    "Before each paid request the run checks that this month's and this run's remaining "
    "budgets each still cover the per-item cap; when either cannot, nothing more is sent and "
    "the run ends with the reason. The cost of every request is recorded from the provider's "
    "own usage report at the rates in the provider guide, and AI evidence spend shows this "
    "month's spend. Ollama and LM Studio cost nothing to use from BeatNeat."
)
_CLAUDE_MODELS = (
    choice(
        "claude-opus-5-5",
        "Claude Opus 5.5",
        "The most capable model: $4 per million input tokens and $20 per million output tokens.",
    ),
    choice(
        "claude-sonnet-5-5",
        "Claude Sonnet 5.5 · Recommended",
        "Fast and capable at half Opus's price ($2 and $10 per million tokens).",
    ),
    choice(
        "claude-haiku-5-5",
        "Claude Haiku 5.5",
        "The fastest and cheapest ($0.10 and $0.50 per million tokens); its web search has no "
        "dynamic filtering, so search results cost more tokens.",
    ),
)


DETAILS: dict[str, SettingDetails] = {
    "ai_research_report_provider": SettingDetails(
        decides=(
            "Who writes the AI research report (Asking AI for research reports): for each "
            "hard track waiting in Review with a lead under the hard-track threshold (and, "
            "with AI evidence asks about, the tracks research found nothing for), or for the "
            "tracks you name, the provider is asked for candidate recordings and releases "
            "with the sources it found. " + _SENT_REPORT
        ),
        options=(
            choice("off", "Off · Recommended", "No report is asked for and nothing is sent."),
            choice(
                "claude",
                "Claude (Anthropic, with web search)",
                "Claude searches the web (at most AI report searches per track) and cites its "
                "sources; a source counts only when its own search returned it. Uses the "
                "Assistant's stored Claude key and costs money within the budgets below.",
            ),
            choice(
                "ollama",
                "Ollama (a model on this computer)",
                "A model you run with Ollama answers from what it knows: no web access, no "
                "sources, no cost; nothing leaves this computer unless the Ollama address names "
                "another one.",
            ),
            choice(
                "openai",
                "OpenAI (with web search)",
                "Searches the web within the track's search limit using the shared OpenAI key.",
            ),
            choice(
                "xai",
                "Grok (xAI, with web search)",
                "Searches the web using the shared xAI key. BeatNeat checks its cost estimate "
                "against all three budgets before sending. Grok reports the charge after each "
                "request, so a limit can be passed by part of one request. The run then stops.",
            ),
            choice(
                "gemini",
                "Gemini (Google Search, view once in Review)",
                "Choose Ask Gemini for the selected proposal, then View Gemini result. Google "
                "requires results and its Search Suggestions to be shown together. BeatNeat "
                "shows each result once and never saves it, caches it or counts it as evidence.",
            ),
            choice(
                "lm_studio",
                "LM Studio (a model on this computer)",
                "Returns local hints without cited evidence or charges.",
            ),
            choice(
                "openai_compatible",
                "Custom OpenAI-compatible endpoint",
                "Uses the address under Assistant. Enter both token prices or mark a local "
                "endpoint free before running. Its reports are uncited hints.",
            ),
        ),
        default=(
            "Off: a report sends track facts to an AI service and may cost money, so you choose it."
        ),
        example=(
            "An untitled live track tagged 'Grateful Dead - Track 07', 9:41 long, with "
            "research's guess 'Dark Star' at 52 %: Claude searches setlists, finds the "
            "1972-08-27 show and cites archive.org and a setlist site; Review shows that "
            "report beside research's proposal."
        ),
        interactions=(
            "The tracks are the hard tracks of Hard tracks and Hard tracks are judged by "
            "(Confidence shown and acted on). Claude needs the key stored in Settings > AI "
            "providers > Assistant; Ollama needs AI report Ollama model and uses the Ollama "
            "address. The budgets are the AI report caps. Stored answers join research's "
            "evidence with AI answers in research. Deezer citations are labeled not used "
            "(Deezer) and do not count as evidence. Gemini uses the stored Gemini key and "
            "keeps only numeric usage. Its result is available in the current Review live "
            "session and is discarded when you move on."
        ),
        when_to_change=(
            "Choose Claude for tracks research cannot settle (local acts, library music, "
            "obscure versions); choose Ollama to try it free and offline."
        ),
        safety=_EVIDENCE_ONLY,
    ),
    "ai_research_report_claude_model": SettingDetails(
        decides=(
            "Which Claude model writes the report when its provider is Claude. Web search "
            "costs the same with every model ($10 per 1,000 searches); the models differ in "
            "capability and price per token."
        ),
        options=_CLAUDE_MODELS,
        default=(
            "Claude Sonnet 5.5: capable enough to identify an obscure recording from scattered "
            "web pages, with the same web search as Opus at half its price per token; the "
            "per-track cap keeps the cost bounded."
        ),
        interactions=(
            "Read only when AI report provider is Claude. A changed model asks again for "
            "tracks it has not answered."
        ),
        when_to_change=(
            "Choose Opus for the hardest tracks when the budget allows, or Haiku to spend less "
            "per track."
        ),
        safety=_EVIDENCE_ONLY,
        example=(
            "Try Sonnet for a report that needs to weigh competing release dates. The run "
            "checks its configured budget before each paid request."
        ),
    ),
    "ai_research_report_ollama_model": SettingDetails(
        decides=(
            "When AI report provider is Ollama, an empty entry makes a run ask for one and send "
            "nothing, a name Ollama does not know ends the run, and any other name receives each "
            "track's request. A name must be exactly Ollama's own, for example gemma4:26b. "
            "Machine-local: settings profiles do not carry it."
        ),
        options=(
            level("Empty", "No model: a run asks you to enter one and sends nothing."),
            level(
                "A model name",
                "Up to 128 letters, digits and . _ : / @ + -; a name Ollama does not know ends "
                "the run with Ollama's answer (HTTP 404).",
            ),
        ),
        default="Empty: the models depend on what you installed.",
        interactions=("Read only when AI report provider is Ollama, at the Ollama address."),
        when_to_change="Enter a model you installed with Ollama.",
        safety=_EVIDENCE_ONLY,
        example=(
            "If your Ollama server has a model named qwen3:30b-a3b, enter that name to use it "
            "for local research hints."
        ),
    ),
    "ai_research_report_sends": SettingDetails(
        decides=(
            "How much of a track the report sends. File and folder names often carry what the "
            "tags lack (an untitled file's show date, a folder's album), but they are your own "
            "names. " + _SENT_REPORT
        ),
        options=(
            choice(
                "tags",
                "Tags, length and research's findings · Recommended",
                "Only tag values, the length and research's proposals and evidence summaries.",
            ),
            choice(
                "tags_and_names",
                "Also the file and folder names",
                "Adds the file name without its folder and the names of its folder and the "
                "folder above (for example '07 Dark Star', '1972-08-27 Veneta' and 'Grateful "
                "Dead'); never the drive, the share or the rest of the path.",
            ),
        ),
        default="Tags only: the least that identifies most tracks, and no names of your own.",
        interactions=(
            "Read when AI report provider is on. The answers are stored per choice: changing "
            "it asks again for the next tracks."
        ),
        when_to_change=(
            "Choose names when many hard tracks are untitled and their folders name the album "
            "or the show."
        ),
        safety=_EVIDENCE_ONLY,
        example=(
            "A track with no album tag may get a useful clue from a folder called Coastlines. "
            "That folder name is shared only when you include names."
        ),
    ),
    "ai_research_report_searches_per_track": SettingDetails(
        decides=(
            "The default 5 is enough for a recording, its releases and a setlist or discography "
            "page; fewer make a cheaper report, and more help with obscure material at higher "
            "search and token charges. Claude and OpenAI charge $0.01 per search. Grok charges "
            "$0.005 per search and reports the actual total after the request."
        ),
        options=(
            level(
                "1-3",
                "Few searches: the cheapest report, often enough for a recording the web knows "
                "well.",
            ),
            level(
                "4-10",
                "More searches for obscure material, with more search and token charges.",
            ),
        ),
        default="5: enough for a recording, its releases and a setlist or discography page.",
        interactions=(
            "Used with Claude, OpenAI and Grok. The per-track cap (AI report cap per track) "
            "still applies."
        ),
        when_to_change="Lower it to spend less per track, raise it for very obscure material.",
        safety=_EVIDENCE_ONLY,
        example=(
            "With a limit of two, a Claude track report can request two web searches. More "
            "searches can increase its cost."
        ),
    ),
    "ai_research_report_track_budget_usd": SettingDetails(
        decides=(
            "The per-track cap of the report, in US dollars: a track is asked about only while "
            "this run's and this month's remaining budgets each still cover it. " + _BUDGET_RULE
        ),
        options=(
            level(
                "0.01 to 0.25 US dollars",
                "Fits Sonnet 5.5 or Haiku 5.5 with few searches; a track whose recorded cost "
                "passed the cap is counted in the run's result.",
            ),
            level(
                "0.26 to 10 US dollars",
                "Room for Opus 5.5 with several searches per track; fewer tracks fit a run's "
                "budget.",
            ),
        ),
        default=(
            "0.50 US dollars: about what Opus 5.5 with five searches costs for one track, so a "
            "run never starts a track it cannot pay for."
        ),
        interactions=(
            "With the run budget (AI report budget per run) and the monthly budget (AI report "
            "budget per month); bounded in practice by AI report searches per track. Grok "
            "reports its cost after each request, so a limit can be passed by part of one "
            "request. The run stops at the limit."
        ),
        when_to_change="Raise it with a more expensive model or more searches per track.",
        safety=_EVIDENCE_ONLY,
        example=(
            "With a ten-cent track cap, both the run and the month must still have ten cents "
            "available before the request starts."
        ),
    ),
    "ai_research_report_run_budget_usd": SettingDetails(
        decides=(
            "Each run, including a Continue, has this many US dollars of its own, so the default "
            "5 pays for about ten tracks at the full per-track cap, and 0 stops a Claude run at "
            "once. " + _BUDGET_RULE
        ),
        options=(
            level("0 to 1,000 US dollars", "A run stops before a track it cannot cover."),
            level("0", "Nothing paid is sent: a run with Claude stops at once."),
        ),
        default="5 US dollars: about ten tracks at the full per-track cap, often more.",
        interactions=(
            "With the per-track cap (AI report cap per track) and the monthly budget (AI "
            "report budget per month), whichever is reached first."
        ),
        when_to_change="Raise it for a larger batch of hard tracks.",
        safety=_EVIDENCE_ONLY,
        example=(
            "With a five-dollar run budget and a ten-cent track cap, the run stops before "
            "another paid track if only eight cents remain."
        ),
    ),
    "ai_evidence_monthly_ceiling_usd": SettingDetails(
        decides="How much reports, cover readings and AudD together can cost in a UTC month.",
        options=(
            level("No shared limit", "Each service still has its own limits."),
            level(
                "0 to 10,000 US dollars", "Zero blocks paid requests. Local answers stay available."
            ),
        ),
        default="No shared limit. Individual limits still apply.",
        interactions=(
            "A request must fit its own budget and the combined balance. The check uses the "
            "item cap for AI and the quote for AudD. Actual AI costs can exceed estimates."
        ),
        when_to_change="Set a limit to keep track of total spending on this computer.",
        safety=(
            "No budget grants permission. AudD still needs approval for each excerpt. Its "
            "own limit never resets and includes uncertain charges."
        ),
        example="With four cents left, a five-cent cover reading waits until next month.",
    ),
    "ai_research_report_monthly_budget_usd": SettingDetails(
        decides=(
            "Every paid request since the start of the UTC calendar month counts against this "
            "dollar amount, so the default 20 covers a few dozen hard tracks at the full cap and "
            "0 sends nothing paid. " + _BUDGET_RULE
        ),
        options=(
            level("0 to 5,000 US dollars", "Runs stop before a track the month cannot cover."),
            level("0", "Nothing paid is sent this month."),
        ),
        default="20 US dollars: a few dozen hard tracks a month at the full cap.",
        interactions=(
            "With the per-track cap (AI report cap per track) and the run budget (AI report "
            "budget per run). The cover reading has its own budgets."
        ),
        when_to_change="Raise it to work through the hard tracks faster.",
        safety=_EVIDENCE_ONLY,
        example=(
            "With two cents left in the month and a ten-cent track cap, a new paid report run "
            "stops before sending its first track."
        ),
    ),
    "ai_cover_reading_provider": SettingDetails(
        decides=(
            "For each hard track the report selects or track you name, the front cover goes to the "
            "provider as a JPEG of at most 1,024 pixels, with fixed instructions and nothing else "
            "about the track. The model reports the album title and the artist printed on it, "
            "other printed text, catalogue marks, disc or side labels, and whether it is a generic "
            "sleeve. Identical covers of an album are read once."
        ),
        options=(
            choice("off", "Off · Recommended", "No cover is read and nothing is sent."),
            choice(
                "ollama",
                "Ollama (a vision model on this computer)",
                "A vision model you run with Ollama (such as Gemma 4) reads the picture: no "
                "cost, and nothing leaves this computer unless the Ollama address names another "
                "one.",
            ),
            choice(
                "claude",
                "Claude (Anthropic)",
                "Claude reads the picture; uses the Assistant's stored Claude key and costs "
                "money within the budgets below (about a cent or less per cover).",
            ),
            choice(
                "openai",
                "OpenAI",
                "Reads the picture using the shared OpenAI key and cover budgets.",
            ),
            choice(
                "xai", "Grok (xAI)", "Reads the picture using the shared xAI key and cover budgets."
            ),
            choice(
                "gemini",
                "Gemini (Google)",
                "Reads the picture using the shared Gemini key and cover budgets.",
            ),
            choice(
                "lm_studio",
                "LM Studio (a vision model on this computer)",
                "Reads the picture on this computer using a loaded vision model.",
            ),
            choice(
                "openai_compatible",
                "Custom OpenAI-compatible endpoint",
                "Uses the address under Assistant. Choose an image-capable model and enter "
                "both token prices or mark a local endpoint free.",
            ),
        ),
        default=(
            "Off: covers are your files' pictures and a cloud model costs money, so you choose it."
        ),
        example=(
            "A compilation track whose cover reads 'NOW 37' with the catalogue mark 'CDNOW37': "
            "Review shows the cover reading beside a proposal of the act's own album, which "
            "the cover contradicts."
        ),
        interactions=(
            "Claude needs the key stored in Settings > AI providers > Assistant; Ollama needs "
            "Cover reading Ollama model and uses the Ollama address. Its caps are the cover "
            "reading budgets. Readings join research's evidence with AI answers in research."
        ),
        when_to_change=(
            "Choose Ollama when a vision model is installed; Claude when none is and the "
            "budget allows."
        ),
        safety=_EVIDENCE_ONLY,
    ),
    "ai_cover_reading_claude_model": SettingDetails(
        decides=(
            "Each cover reading costs about half a cent at the default, which handles small or "
            "stylized print well; Opus suits the hardest print, and Haiku costs a fraction of a "
            "cent per cover."
        ),
        options=_CLAUDE_MODELS,
        default=(
            "Claude Sonnet 5.5: reads small or stylized print well at half Opus's price; a "
            "cover costs about half a cent."
        ),
        interactions=("Read only when Cover reading provider is Claude."),
        when_to_change=(
            "Choose Opus for the hardest print, or Haiku to read many covers for a fraction of a "
            "cent each."
        ),
        safety=_EVIDENCE_ONLY,
        example=(
            "Choose Sonnet to read an album title from a worn sleeve. Use a more capable model "
            "if the lettering is particularly difficult to read."
        ),
    ),
    "ai_cover_reading_ollama_model": SettingDetails(
        decides=(
            "When Cover reading provider is Ollama and the entry is empty, a run asks for a model "
            "and sends nothing; otherwise each picture goes, at the Ollama address, to the model "
            "named here. It must accept images. Machine-local: settings profiles do not carry it."
        ),
        options=(
            level("Empty", "No model: a run asks you to enter one and sends nothing."),
            level(
                "A model name",
                "Up to 128 letters, digits and . _ : / @ + -; a model without vision answers "
                "with an error and the run records it.",
            ),
        ),
        default="Empty: the models depend on what you installed.",
        interactions=("Read only when Cover reading provider is Ollama, at the Ollama address."),
        when_to_change="Enter a vision model you installed with Ollama.",
        safety=_EVIDENCE_ONLY,
        example=(
            "Enter gemma4:26b if that is the name of an image-capable model installed on your "
            "Ollama server."
        ),
    ),
    "ai_cover_reading_image_budget_usd": SettingDetails(
        decides=(
            "The per-picture cap of the cover reading, in US dollars: a picture is sent only "
            "while this run's and this month's remaining budgets each still cover it. "
            + _BUDGET_RULE
        ),
        options=(
            level(
                "0.001 to 0.01 US dollars",
                "Fits Haiku 5.5 or Sonnet 5.5 readings; a reading whose recorded cost passed "
                "the cap is counted in the run's result.",
            ),
            level(
                "0.011 to 1 US dollar",
                "Room for Opus 5.5 readings of large or detailed covers.",
            ),
        ),
        default="0.05 US dollars: several times what one cover costs on Opus 5.5.",
        interactions=(
            "With the cover run budget (Cover reading budget per run) and the cover monthly "
            "budget (Cover reading budget per month)."
        ),
        when_to_change="Lower it with Haiku to fit more covers in a run's budget.",
        safety=_EVIDENCE_ONLY,
        example=(
            "A one-cent cap requires at least one cent left in both the current run and the "
            "month before sending a paid image request."
        ),
    ),
    "ai_cover_reading_run_budget_usd": SettingDetails(
        decides=(
            "Each run, including a Continue, has this many US dollars of its own, so the default "
            "2 pays for a few hundred covers on Opus 5.5, and 0 stops a Claude run at once. "
            + _BUDGET_RULE
        ),
        options=(
            level("0 to 500 US dollars", "A run stops before a picture it cannot cover."),
            level("0", "Nothing paid is sent: a run with Claude stops at once."),
        ),
        default="2 US dollars: a few hundred covers on Opus 5.5.",
        interactions=(
            "With the per-picture cap (Cover reading cap per picture) and the cover monthly "
            "budget (Cover reading budget per month)."
        ),
        when_to_change="Raise it to read a larger batch of covers in one run.",
        safety=_EVIDENCE_ONLY,
        example=(
            "With a one-dollar run budget and a one-cent image cap, the run stops before the "
            "next paid image when half a cent remains."
        ),
    ),
    "ai_cover_reading_monthly_budget_usd": SettingDetails(
        decides=(
            "Every paid request since the start of the UTC calendar month counts against this "
            "dollar amount, so the default 5 covers the hard tracks' covers several times over "
            "and 0 sends nothing paid. " + _BUDGET_RULE
        ),
        options=(
            level("0 to 1,000 US dollars", "Runs stop before a picture the month cannot cover."),
            level("0", "Nothing paid is sent this month."),
        ),
        default="5 US dollars: the hard tracks' covers several times over.",
        interactions=(
            "With the per-picture cap (Cover reading cap per picture) and the cover run "
            "budget (Cover reading budget per run). The report has its own budgets."
        ),
        when_to_change="Raise it to read the whole library's covers.",
        safety=_EVIDENCE_ONLY,
        example=(
            "If your calendar-month balance is below the image cap, a new paid cover-reading "
            "run stops before sending a picture."
        ),
    ),
    "ai_research_report_model": SettingDetails(
        decides=(
            "Left empty, each report request uses the selected provider's default, such as "
            "GPT-5.4 mini for OpenAI or Gemma 4 E4B for LM Studio, and a paid model entered here "
            "is checked against the price table."
        ),
        options=(
            level("Empty", "Use the selected provider's default model."),
            level("A model ID", "Use a listed cloud model or a model installed in LM Studio."),
        ),
        default=(
            "GPT-5.4 mini for OpenAI, Grok 4.7 for Grok, Gemini 3.5 Flash-Lite for Gemini "
            "and Gemma 4 E4B for LM Studio. "
            "Checked November 22, 2026."
        ),
        interactions="Used with AI report provider and the matching key or local address.",
        when_to_change="Enter the installed local model ID or a listed cloud model ID.",
        safety="The app checks paid models against the price table. Local responses provide hints.",
        example=(
            "If the selected provider is LM Studio, enter the exact ID shown for your loaded "
            "model, or leave the field empty to use the default."
        ),
    ),
    "ai_cover_reading_model": SettingDetails(
        decides=(
            "Left empty, covers go to the provider's default vision model, such as GPT-5.4 mini "
            "or Gemini 3.5 Flash-Lite; an entered ID names a listed cloud model or a loaded LM "
            "Studio vision model."
        ),
        options=(
            level("Empty", "Use the selected provider's default vision model."),
            level(
                "A vision model ID",
                "Use a listed cloud model or an installed LM Studio vision model.",
            ),
        ),
        default=(
            "GPT-5.4 mini, Grok 4.7, Gemini 3.5 Flash-Lite or Gemma 4 E4B, depending "
            "on the provider. Checked November 22, 2026."
        ),
        interactions="Used with Cover reading provider and the matching key or local address.",
        when_to_change="Enter the installed local vision model ID or a listed cloud model ID.",
        safety=_EVIDENCE_ONLY,
        example=(
            "When LM Studio is selected, choose a loaded model that accepts images before "
            "asking it to read a cover."
        ),
    ),
    "ai_evidence_lm_studio_url": SettingDetails(
        decides="Where the research report and cover reading reach LM Studio on this computer.",
        options=(
            level("Empty", "Use http://localhost:1234/v1."),
            level("A loopback address", "Use the port of the local LM Studio developer server."),
        ),
        default="An empty address uses LM Studio's developer server on this computer.",
        interactions="Used when the AI report provider or the Cover reading provider is LM Studio.",
        when_to_change="Set a different address if the server uses another port.",
        safety="Requests stay on this computer. Redirects are refused and the app sends no key.",
        example="If your local LM Studio server uses port 2345, enter http://localhost:2345/v1.",
    ),
    "ai_evidence_custom_input_price_usd": SettingDetails(
        decides=(
            "Each request's input tokens are charged at this rate against the AI evidence "
            "budgets, so at two dollars 10,000 input tokens cost two cents, and until it is set "
            "paid requests wait."
        ),
        options=(
            level("Not set", "Paid requests wait until you enter the price."),
            level("0 to 10,000", "Use the endpoint operator's price, including an explicit zero."),
        ),
        default="No input price is set. Enter the operator's rate before running AI evidence.",
        interactions="Enter the output price too. The app uses both for AI evidence budgets.",
        when_to_change="Update it when your endpoint operator changes its input price.",
        safety="The price stays on this computer. It applies to evidence runs.",
        example=(
            "At two dollars per million input tokens, 10,000 input tokens account for two cents "
            "of the request cost."
        ),
    ),
    "ai_evidence_custom_output_price_usd": SettingDetails(
        decides=(
            "Each request's output tokens are charged at this rate against the AI evidence "
            "budgets, so at ten dollars 1,000 output tokens cost one cent, and until it is set "
            "paid requests wait."
        ),
        options=(
            level("Not set", "Paid requests wait until you enter the price."),
            level("0 to 10,000", "Use the endpoint operator's price, including an explicit zero."),
        ),
        default="No output price is set. Enter the operator's rate before running AI evidence.",
        interactions="Enter the input price too. The app uses both prices for AI evidence budgets.",
        when_to_change="Update it when your endpoint operator changes its output price.",
        safety="The price stays on this computer. It applies to evidence runs.",
        example=(
            "At ten dollars per million output tokens, 1,000 output tokens account for one cent "
            "of the request cost."
        ),
    ),
    "ai_evidence_custom_free": SettingDetails(
        decides=(
            "On makes each request to a server at an address on this computer cost nothing and "
            "skip the budget check; Off requires both token prices before a run."
        ),
        options=(
            level("On", "Requests to this local endpoint cost nothing and skip the budget check."),
            level("Off", "Enter the two token prices for the endpoint before a run."),
        ),
        default="Off. Choose this only for a server that runs on this computer and costs nothing.",
        interactions="Uses the custom address from Assistant settings. This choice stays here.",
        when_to_change="Turn it on for a local server you run at no cost.",
        safety="Free mode requires an address on this computer.",
        example=(
            "If a compatible server runs on this computer and charges you nothing, turn this on "
            "to use it without paid token prices."
        ),
    ),
    "ai_evidence_ollama_url": SettingDetails(
        decides=(
            "Left empty, requests go to Ollama on this computer at port 11434; an https address "
            "elsewhere sends the track facts or pictures to that server, while plain http works "
            "only for this computer's own addresses. The address is the base one: each request "
            "adds /api/chat to it. Machine-local: settings profiles do not carry it."
        ),
        options=(
            level("Empty", "Ollama on this computer at http://127.0.0.1:11434."),
            level(
                "http://localhost:… (this computer)",
                "Plain http:// only for localhost, 127.0.0.1 and ::1.",
            ),
            level(
                "https://… (the network)",
                "An Ollama server elsewhere, with a certificate this computer trusts; the track "
                "facts or pictures then go to that server.",
            ),
        ),
        default="Empty: Ollama's own address on this computer.",
        interactions=(
            "Read when AI report provider or Cover reading provider is Ollama. The Assistant "
            "has its own endpoint (Assistant endpoint)."
        ),
        when_to_change="Enter the address of an Ollama server on another computer.",
        safety=_EVIDENCE_ONLY,
        example="Leave the address blank to use local Ollama on its default port, 11434.",
    ),
    "ai_evidence_tracks": SettingDetails(
        decides=(
            "Which tracks Asking AI for research reports and Reading covers with AI ask about "
            "when they name none. Research's failed and blocked tracks, approved tracks and "
            "tracks kept as they are never count; named tracks are always asked about."
        ),
        options=(
            choice(
                "in_review",
                "Hard tracks waiting in Review · Recommended",
                "Tracks whose research proposal waits in Review with a lead under the hard-track "
                "threshold, the lowest scores first.",
            ),
            choice(
                "in_review_and_unresolved",
                "Also tracks research found nothing for",
                "Adds every researched track without a proposal (local acts, library music, but "
                "also sound effects, speech and personal recordings), after the ones in Review. "
                "On a large library that is often ten times as many tracks.",
            ),
        ),
        default=(
            "Hard tracks waiting in Review: the tracks a person is about to decide, where the "
            "evidence helps at once, and a scope the budgets can cover."
        ),
        example=(
            "On a library of about 146,000 tracks: about 3,000 hard tracks wait in Review, and "
            "about 30,000 more have no proposal at all."
        ),
        interactions=(
            "Hard tracks and Hard tracks are judged by (Confidence shown and acted on) decide "
            "which proposals are hard. The budgets still bound every paid run."
        ),
        when_to_change=(
            "Add the tracks without a proposal for a local model (free) or after the Review "
            "tracks are done."
        ),
        safety=_EVIDENCE_ONLY,
    ),
    "ai_evidence_in_research": SettingDetails(
        decides=(
            "Turned on, Deep Research's hard-track evidence step adds a track's cited research "
            "report and cover reading to its candidates for Review and the confidence model; "
            "turned off, the step leaves them to the Why area. It reads the database only and "
            "sends nothing."
        ),
        options=(
            choice(
                "on",
                "On · Recommended",
                "Stored answers are added to research's candidates as evidence (a cited report "
                "names a release, an uncited one is never added; a cover names the album "
                "and the artist printed on it).",
            ),
            choice(
                "off",
                "Off",
                "Answers are shown only in Review's Why area for the track, never added to "
                "research's evidence.",
            ),
        ),
        default=(
            "On: answers you paid for count as evidence, and evidence never changes a proposal "
            "by itself."
        ),
        interactions=(
            "Applies only to proposals under Hard tracks, like the other hard-track sources, "
            "and only to tracks with stored answers."
        ),
        when_to_change="Turn it off to judge the AI answers yourself before research uses them.",
        safety=_EVIDENCE_ONLY,
        example=(
            "A stored report cites the original release. With this on, research can use the "
            "citation as supporting evidence on a proposal."
        ),
    ),
}


__all__ = ["DETAILS"]
