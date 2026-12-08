# Changelog

All notable changes to this project are listed here. Versions follow [semantic versioning](https://semver.org/).

## [Unreleased]

### Added
- Side browser inside the app window (WKWebView in a split view) with back, forward, reload, address/search bar, "open in your browser" and close. The model gets `browser_read` (the page the user has open) and `browser_open` (open a URL there and read it), and pages read with `fetch_url` are shown in it (can be turned off in Settings).
- Images with Apple's Image Playground: the model gets a `create_image` tool (with the workspace tools on). Image Playground opens with the model's description, in any language, already filled in; the image you pick is saved as PNG in the workspace and shown in the chat. It uses a small Swift helper (`helper/`) that `install.sh` builds when the Xcode command line tools are installed.
- Apple's own models through `fm serve` (macOS 26+): `system` (on the Mac) and `pcc` (Private Cloud Compute), free and without a key. The address can point to this Mac or another Mac on the network.
- Switch each cloud provider on or off from the model picker; the key is kept, and nothing is sent while it is off.
- "Coordinate" switch: the chosen model plans, delegates self-contained tasks to a helper model with `delegate_task` (several run in parallel) and checks the results. The helper has the web, browser, workspace, skills and MCP tools; its work is shown folded inside each task. Choose the helper in Settings (by default, the model loaded in oMLX).
- Copy a whole conversation as Markdown (button at the top), with thinking, tool calls, results and what the helper did, for example to paste it into a bug report. Long results are shortened.
- Your questions have copy, edit and "send again" buttons; editing or sending again removes everything below that question.
- What the helper did is saved with the conversation and still shown inside its task after the answer ends.
- With Coordinate on, a "Helper" picker appears next to the switch.
- Apple's models (`system`, `pcc`) can be helpers: as they have a tiny context, they get only a `stock_quote` tool (latest price, change and date of an index or share, in one line, from Yahoo Finance) and a two-line prompt, and the coordinator gets the tool's own lines with their report.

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

[Unreleased]: https://github.com/Z3NN-AI/omlx-remote-chat/compare/v1.1.0...HEAD
[1.1.0]: https://github.com/Z3NN-AI/omlx-remote-chat/compare/v1.0.0...v1.1.0
[1.0.0]: https://github.com/Z3NN-AI/omlx-remote-chat/releases/tag/v1.0.0
