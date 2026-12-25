# Memorypedia

A shared memory for Claude Code. What one session learns, the next one knows. You read it in your browser like a wiki.

- Markdown pages in `~/agent-memory`, loaded at each session start.
- A check for dead links, missing files and pages that are not in the index.
- A weekly local backup, and an order to clean up the memory once a week.
- A wiki page with search, footnote sources and a graph: `/wiki` or the button above the prompt.

## Install

You need Python 3.9 or newer as `python3`, and the package `markdown-it-py`:

- Debian or Ubuntu: `sudo apt install python3-markdown-it`
- Other systems: `python3 -m pip install --user markdown-it-py`. If pip says `externally-managed-environment`, use the package of your system, or add `--break-system-packages`.

In Claude Code:

```
/plugin marketplace add vogtflo/memorypedia
/plugin install memorypedia@memorypedia
```

The button and `/wiki` need mods (Claude Code 2.1.287 or newer in the terminal). The memory works without them.

Tested on Linux only. macOS and Windows are not tested.

## Settings

All are optional, in `~/agent-memory/config.json`:

```json
{
  "projects_dir": "~/code",
  "repos": ["~/code/my-repo"],
  "inbox": "~/memory-inbox",
  "mirror": "~/Dropbox/backup"
}
```

| Key | Effect |
| --- | --- |
| `projects_dir` | Warn about a project folder that no `project-<name>.md` page names. |
| `repos` | List the Markdown and LaTeX documents of these repositories in the memory. |
| `inbox` | Report files that wait there to be filed. |
| `mirror` | Copy the memory into this folder, for example a cloud folder. Nothing is deleted there. This includes the project notes of **all** your projects. |

The wiki opens in your default browser, or in the one that `BROWSER` names. Cited documents open in your default program for that file type. For this, a small server runs on `127.0.0.1` behind a secret address, and stops after 12 idle hours. On a shared computer, other users can possibly see that address in the process list.

## What to know

- The plugin adds rules and your memory index to each session. Claude then writes pages in `~/agent-memory` itself.
- Text in the memory reaches all later sessions. Read what Claude saves from web pages and documents.
- The weekly backup holds only the Markdown pages and project notes, on the same disk. It does not hold `sources/`. Set `mirror` for a second copy of everything.

## License

MIT
