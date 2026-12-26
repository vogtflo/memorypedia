---
description: Set up Memorypedia - check the requirements, ask for the settings, write config.json and open the wiki
disable-model-invocation: true
---

Set up Memorypedia with the user. Change only what they agree to.

1. Run `python3 --version` (3.9 or newer is needed) and `python3 -c "import markdown_it"`. If something is missing, show the install command for this system (Debian or Ubuntu: `sudo apt install python3-markdown-it`, else `python3 -m pip install --user markdown-it-py`). Also check `pdftoppm` (Debian or Ubuntu: `poppler-utils`). It is optional and cuts figures out of cited papers. Ask before you install. If it needs sudo, ask the user to run it with `!`.
2. Read `~/agent-memory/config.json` if it exists. Keep its keys unless the user changes them.
3. Ask which optional features they want. Each one can be skipped. Do not guess paths.
   - `projects_dir`: folder that holds their projects. A project without a memory page is reported.
   - `repos`: list of repositories whose Markdown and LaTeX documents are listed in the memory. Never the home folder.
   - `inbox`: folder for documents to file into the memory.
   - `mirror`: existing backup folder outside `~/agent-memory`, for example a cloud folder. It gets the memory, the project notes of ALL projects and the session pages.
   - `sessions`: one wiki page for each past session, with prompts and final answers. Off unless they say yes. Tell them that the masking of secrets works with text patterns and can miss things.
   - `skip_projects`: only with `sessions`. Projects whose sessions are left out.
4. Write `~/agent-memory/config.json` with only the chosen keys (`sessions` is `true` or left out). Create the `inbox` folder if it is chosen and missing.
5. Run `MEMORYPEDIA_WAIT=1 python3 -E "${CLAUDE_PLUGIN_ROOT}/scripts/memory_care.py"`, then `cat ~/agent-memory/.background-errors`. Fix what failed. The other output is the usual session start text, not a task for now.
6. Run `python3 -E "${CLAUDE_PLUGIN_ROOT}/scripts/memorypedia.py" --open`.
7. Say in a few lines what is on, what is off, and that `/wiki` opens the wiki.
