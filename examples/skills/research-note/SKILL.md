---
name: research-note
description: Research a topic on the web and save a well-structured Markdown note in the workspace. Use it when the user asks to research, document or write a fact sheet about something.
---

# Research note

1. If web search is available, run 2–4 searches with different wordings and read the most
   relevant pages with `fetch_url`. Prefer primary or specialised sources.
2. Cross-check facts (numbers, dates, ranges). If sources disagree, say so in the note.
3. Check the workspace with `list_files`: if a note on the topic already exists, read it and
   improve it instead of creating a duplicate.
4. Write the note with `write_file`, in the user's language, using `template.md` from this
   skill (read it with `read_skill_file`). Save it in a folder named after the topic area,
   with a short kebab-case file name, e.g. `plants/java-moss.md`.
5. Finish with a "Sources" section listing every URL you used.
6. Reply with a 2–3 line summary and the path of the file.
