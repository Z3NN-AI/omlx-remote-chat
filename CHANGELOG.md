# Changelog

All notable changes to this project are listed here. Versions follow [semantic versioning](https://semver.org/).

## [Unreleased]

### Added
- Notebooks (sidebar › Notebooks), NotebookLM-style: a notebook is a folder of sources in the workspace (`cuadernos/` in Spanish, `notebooks/` in English) — PDF, EPUB, MOBI, FB2, XPS, Word and PowerPoint (through MarkItDown on oMLX), Markdown, text and CSV, plus web pages and videos (their transcript) added by address. Each source is cut into passages with its page or section, embedded with EmbeddingGemma on oMLX, and summarised by the chat model that is loaded. `notebook_search` mixes exact words (BM25) and meaning (vectors) and returns passages to cite with source and page; `notebook_list`, `notebook_add` and `notebook_audio` (a spoken overview read with the app's voice, saved as audio in the notebook) complete it. Files dropped in a notebook's folder from the Finder are indexed too. From Telegram, an audio overview comes back as a file.
- Audiobooks: any source of a notebook read aloud whole, in one `.m4a` with chapters (from its headings). Each notebook has its own voice: one of the app's designed voices cloned with Qwen3-TTS, or Kokoro, both running on the oMLX server (much faster than a base Mac), or the Mac's voices. It goes piece by piece in the background with progress and time left, and can be stopped and continued, also after closing the app. The audio overview uses the notebook's voice too.
- Telegram bot (Settings › Telegram): talk to the app from the phone, with all its tools and skills, while the app is open. Only the Telegram IDs you allow get an answer (anyone else is told their ID, so you can add yourself). Voice notes are transcribed with Cohere Transcribe 2.0; photos, PDFs and documents work as attachments; the charts and files the answer makes come back as photos and documents. `/models` shows the models and `/model N` switches (if it is not loaded, it asks before unloading the one in memory); `/new` starts a new conversation. Scheduled tasks with a notification also send their result to Telegram.
- Telegram: HTML pages (cards, reports) arrive as images, drawn with WebKit, instead of an HTML file that Telegram warns about; downloaded videos and audio arrive playable (up to 50 MB, Telegram's limit for bots), and the model can send a file that already exists with show_file.
- Telegram in groups is off unless Settings › Telegram › "Answer in groups too" is ticked (everyone in a group sees the answers and the files). Writing to the bot in a group while it is off gets a private note saying where to turn it on; strangers in a group are no longer told their ID there.

### Fixed
- Quitting the app after reading a PDF or EPUB showed "Python quit unexpectedly": MuPDF printed its pending warnings after Python had gone. They are printed when the window closes.
- A scheduled task checks which models are loaded right before it starts: the list was not refreshed while another conversation was working, so a task could start with a model that was no longer loaded and fail.
- Dictation: a microphone button next to Send. Press it and speak: the text appears in the message box as you speak (about every second; each sentence is kept at a pause), and pressing it again finishes in under a second. The Mac's microphone is recorded with ffmpeg and turned into text on this Mac with Cohere Transcribe 2.0, kept loaded while you speak; the recording is deleted. macOS asks once for access to the microphone.
- Listen to an answer: a speaker button under each answer reads it aloud on this Mac. Settings › Voice chooses the engine and its voice: the Mac's own voices (`say`, instant; the default), Kokoro (a small MLX model, several times faster than speech, ~340 MB) or Qwen3-TTS (MLX, through mlx-audio), the most expressive. Emoji are not read. With Qwen3-TTS: VoiceDesign makes candidate voices from a description in words, you listen to them and keep one, and every answer is read by cloning that voice with Qwen3-TTS Base (from its speaker embedding, faster than speech on a base M1), so it never changes between sentences. It speaks sentence by sentence while the next ones are made; where the Mac makes the voice slower than it is spoken (an M1 needs about 7 s for 5 s of speech), it waits at the start until the rest can be made in time and then reads without pauses. It turns titles, lists and tables into something that can be said, skips code and links, and stops when pressed again. Each reading runs in its own process that gives its memory back at the end; the models (~1.2 GB and ~1 GB) are downloaded the first time.

## [1.3.0] - 2026-12-08

### Changed
- A tool call that already failed 3 times with exactly the same arguments is not run again: the model is told to change something or explain the problem. A model had repeated a failing call 24 times.
- Apple's small models as helpers answer that they cannot do a task outside market quotes and sums, instead of inventing a result, and the coordinator is told not to give them files, PDFs or web pages.
- Looking up a name prefers what matches it exactly and follows Yahoo's order, so "Google" is Alphabet and not an index about it; receipts of other countries and OTC listings come last.

### Added
- `browser_look`: a local model with vision sees the side browser as the user does (a screenshot of the web view, sent as an image after the tool result), for charts, dashboards and images that text does not carry. Not offered to cloud models, since the page may be private.
- Work is not lost when the app closes, the Mac sleeps or the server fails: an answer that was cut shows a **Continue** button (tool calls left halfway are reported to the model, which can run them again); a scheduled task cut while it ran goes back to the pending bar; a translation keeps every translated chunk on disk and, after a restart, shows **Resume** and only translates what was missing.
- `decide`: decision models on the oMLX server (such as Liquid's d1-2B) answer yes/no, one-of-several and scale questions with calibrated probabilities about many texts, images, PDF pages or paragraphs at once, in a fraction of a second each, without writing text. For filtering before reading, finding pages in a report or classifying; the whole table is saved as CSV in `decisions/`. In a scheduled task it never loads a model.
- `decide` on many items (more than 60, a folder of photos, or videos) runs as a background job: a bar in the window shows the progress and the time left, with Stop and Resume, and a macOS notification says when it ends. Each row is saved at once, so nothing is lost if the app closes (the job shows as interrupted, ready to resume), and a job with the name of an existing table only asks about new items (e.g. the new photos of a folder, from a scheduled task). Photos (HEIC from the iPhone too) are sent at low, medium or high detail; low is about 3 times faster. Videos are judged one frame every few seconds, with the time of each frame. `decide_jobs` gives the model the progress and the result.
- `decide` can use EmbeddingGemma 2 (`embeddinggemma-2-bf16` in oMLX) as a zero-shot model: each option is an English sentence, compared with the picture by cosine similarity and softmax; an option called "other" competes with a set of everyday scenes. It is strong at what a picture is about (activities: 20 of 23 on a public test set; dogs: 23 of 23) and weaker than d1 at details such as screenshots or someone far away. It appears with the decision models in the picker.
- `decide` can read the Photos app (the whole library or an album, by dates, iCloud photos too) through a small Swift helper that `install.sh` builds; macOS asks for permission the first time. `limit` (and `random`) tries it on a few photos first. `photos_albums` lists the albums. If nothing could be read, `decide` says so as an error instead of reporting an empty result. `photos_album` puts the photos of a table that meet a condition (e.g. a dog) in an album, created if new, only when the user asks; it never deletes or edits photos.
- Decision models have their own section in the model picker: there you choose which one `decide` uses (or automatic), without changing the chat model, and they no longer appear as chat models. oMLX's own decision models are found by themselves, and so are d1 and D3 ones by their architecture; any other can be marked in Models. Those oMLX cannot run as decision models yet (such as d1-omni) are shown but greyed out.
- "Research" switch: in-depth research with sources. The model splits the question into 3–6 parts, searches each with several queries and languages preferring primary sources, appends what it reads to notes in `research/<name>/` (so a long research does not depend on its memory), cross-checks and writes `report.md` with a summary, a section per part, what is uncertain and numbered sources, and opens it in the side browser. With Coordinate on, one helper per part researches in parallel and the coordinator reads their notes and asks for what is missing. It turns on Web and Folder, and can be used in scheduled tasks.
- `calculate` tool for every model: exact arithmetic (sums, percentages, changes…) instead of doing it "in its head". Only numbers, operators and a few math functions are accepted; the expression is parsed, never run as code.
- `stock_history` (with the Web switch on): closing prices of an index or share over 5 days to its whole history, with start, end, change, highest and lowest close and a short table, using the yfinance library. With `chart` it draws a line chart, saves it as PNG in `charts/` in the workspace and shows it in the chat.
- `company_financials` (with Web on): a company's yearly or quarterly figures from its financial statements (revenue, profits, EBITDA, cash flow, free cash flow, buybacks, dividends, cash, debt, equity, shares and approximate earnings per share) plus market cap and P/E, from Yahoo Finance.
- `earnings_card` (with Web on): a 16:9 image with a company's latest quarterly results, like the ones on market streams: logo, fiscal quarter, price and market cap, and 2 rows of 3 boxes (revenue, net income, EPS against the analysts' estimate, free cash flow, gross margin, debt), each with its change against the same quarter a year before in green or red. Dark or light, in the app's language, saved as PNG and shown in the chat.
- `create_chart` (with the Folder switch on): a bar or line chart from the numbers the model gives, with an optional right axis for series on another scale, saved as PNG in `charts/` (light theme by default, for slides) and shown in the chat.
- `show_file` (with the Folder switch on): the model can open a workspace file in the side browser (an HTML page it wrote, a chart, an image, a PDF). Relative links between files of the folder work.
- Videos with yt-dlp (with Web on), from YouTube and most video sites: `video_download` saves the whole video as MP4 (up to 1080p) in `videos/` or only its audio as MP3 in `audio/`; `video_transcript` gets its transcript with time marks, saved as Markdown in `transcripts/` (a long one is cut in the chat; the file has it all). It uses the author's subtitles, or else transcribes the audio on this Mac, or else the site's automatic subtitles.
- `transcribe_audio` (with Folder on, Apple silicon): transcribes an audio or video file of the workspace on this Mac with Cohere Transcribe 2.0 (4-bit MLX through mlx-audio, 14 languages). The model (~1.6 GB) is downloaded from Hugging Face the first time; each transcription runs in its own process, one at a time, and gives its memory (~1.5 GB) back when it ends.
- `copy_path` workspace tool: copies a file or folder exactly as it is. Before, to "keep the whole text" in another folder a model typed it again from memory and changed it. It never overwrites a file.
- The video and transcription tools take an optional `folder` to save in (e.g. "finance videos").
- "Features" button in the sidebar: everything the app can do, grouped, with the switches each one needs and an example. "Try" switches them on and leaves the example in the message box.
- `stock_quote` is also available to every model with the Web switch on (before, only to Apple's models as helpers). Apple's models as helpers now get `stock_quote` and `calculate`.

## [1.2.0] - 2026-12-08

### Added
- Scheduled tasks (Tasks button in the sidebar): a request sent at a set time on the chosen days, in a new conversation, with its own model, helper and tool switches. Optionally a macOS notification when it ends and the answer saved as .md in the workspace. Tasks run only while the app is open, and a task never loads an oMLX model by itself (the server may be busy): a task that could not run on time (app closed, Mac asleep, model not loaded) waits in a bar at the top until you run it or skip it.
- Side browser inside the app window (WKWebView in a split view) with back, forward, reload, address/search bar, "open in your browser" and close. The model gets `browser_read` (the page the user has open) and `browser_open` (open a URL there and read it), and pages read with `fetch_url` are shown in it (can be turned off in Settings).
- Images with Apple's Image Playground: the model gets a `create_image` tool (with the workspace tools on). Image Playground opens with the model's description, in any language, already filled in; the image you pick is saved as PNG in the workspace and shown in the chat. It uses a small Swift helper (`helper/`) that `install.sh` builds when the Xcode command line tools are installed.
- Apple's own models through `fm serve` (macOS 26+): `system` (on the Mac) and `pcc` (Private Cloud Compute), free and without a key. The address can point to this Mac or another Mac on the network.
- Switch each cloud provider on or off from the model picker; the key is kept, and nothing is sent while it is off.
- "Coordinate" switch: the chosen model plans, delegates self-contained tasks to a helper model with `delegate_task` (several run in parallel) and checks the results. The helper has the web, browser, workspace, skills and MCP tools; its work is shown folded inside each task. Choose the helper in Settings (by default, the model loaded in oMLX).
- Copy a whole conversation as Markdown (button at the top), with thinking, tool calls, results and what the helper did, for example to paste it into a bug report. Long results are shortened.
- Your questions have copy, edit and "send again" buttons; editing or sending again removes everything below that question.
- What the helper did is saved with the conversation and still shown inside its task after the answer ends.
- With Coordinate on, a "Helper" picker appears next to the switch.
- Apple's models (`system`, `pcc`) can be helpers: as they have a tiny context, they get only a `stock_quote` tool (latest price, change and date of an index or share, in one line, from Yahoo Finance; the main index of each market is also found by its country name) and a two-line prompt, and the coordinator gets the tool's own lines with their report.

### Changed
- The tool switches under the message box (Web, Folder, Skills, MCP) are always visible: filled with a tick when on, grey when off, one click toggles them.
- Text in the app window can be selected with the mouse and copied (pywebview turns that off by default).

## [1.1.0] - 2026-12-07

### Added
- Cloud providers: Claude (Anthropic), ChatGPT (OpenAI), DeepSeek and Gemini. Add an API key in the connection dialog and their models appear in the model picker, grouped by provider. The app also works with cloud providers only, without an oMLX server.
- Claude uses the official Anthropic SDK with adaptive thinking, effort levels, prompt caching and the server-side refusal fallback on the models that support it.
- Rename conversations with the pencil button or a double click.
- Composer like the oMLX web chat: a "+" menu (image, document, tools), the model and thinking level next to the send button, and a context meter.

### Changed
- The installer reads the version from `remote_chat.py`.

## [1.0.0] - 2026-12-07

First public release.

[Unreleased]: https://github.com/Z3NN-AI/omlx-remote-chat/compare/v1.3.0...HEAD
[1.3.0]: https://github.com/Z3NN-AI/omlx-remote-chat/compare/v1.2.0...v1.3.0
[1.2.0]: https://github.com/Z3NN-AI/omlx-remote-chat/compare/v1.1.0...v1.2.0
[1.1.0]: https://github.com/Z3NN-AI/omlx-remote-chat/compare/v1.0.0...v1.1.0
[1.0.0]: https://github.com/Z3NN-AI/omlx-remote-chat/releases/tag/v1.0.0
