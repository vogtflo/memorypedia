# Memorypedia

A shared memory for Claude Code. What one session learns, the next one knows. You read it in your browser like a wiki.

- Markdown pages in `~/agent-memory`, loaded at each session start.
- A check for dead links, missing files and pages that are not in the index.
- A weekly local backup, and an order to clean up the memory once a week.
- A wiki with Wikipedia-like articles: contents, links in the text, link previews, footnote sources, figures from cited papers, project screenshots, search and a graph. Open it with `/wiki` or the button above the prompt.
- Optional: one page for each past session.

An article with links, a fact box and its sessions (made-up example):

![An article in Memorypedia with a picture](docs/wiki-article.png)

The main page with the graph of all pages:

![The main page with the page graph](docs/wiki-main.png)

## Install

You need Python 3.9 or newer as `python3`, and the package `markdown-it-py`:

- Debian or Ubuntu: `sudo apt install python3-markdown-it`
- Other systems: `python3 -m pip install --user markdown-it-py`. If pip says `externally-managed-environment`, use the package of your system, or add `--break-system-packages`.

In Claude Code:

```
/plugin marketplace add vogtflo/memorypedia
/plugin install memorypedia@memorypedia
```

Then run `/memorypedia:setup`. It checks the requirements, asks for the settings and opens the wiki. Restart Claude Code first if the command is not there.

The button and `/wiki` need mods (Claude Code 2.1.287 or newer in the terminal). The memory works without them.

Tested on Linux only. macOS and Windows are not tested.

## Settings

All are optional, in `~/agent-memory/config.json`:

```json
{
  "projects_dir": "~/code",
  "repos": ["~/code/my-repo"],
  "inbox": "~/memory-inbox",
  "mirror": "~/Dropbox/backup",
  "sessions": true,
  "skip_projects": ["client-work"]
}
```

| Key | Effect |
| --- | --- |
| `projects_dir` | Warn about a project folder that no `project-<name>.md` page names. |
| `repos` | List the Markdown and LaTeX documents of these repositories in the memory. |
| `inbox` | Report files that wait there to be filed. |
| `mirror` | Copy the memory into this folder, for example a cloud folder. This includes the pictures in `figures/`. Nothing is deleted there. This includes the project notes of **all** your projects. |
| `sessions` | `true` writes one page for each session to `~/agent-memory/sessions/`, with your prompts and the final answers. Off by default. |
| `skip_projects` | Projects whose sessions are left out. Write a project name, a part of it, or the path of the project folder. Letter case does not matter. A parent folder such as `~/Documents` does not work. |

If you switch `sessions` off or add a project to `skip_projects`, the wiki and the copy ignore those pages. The files in `~/agent-memory/sessions/` and older copies in `mirror` stay until you delete them. A deleted session page comes back at the next start while Claude Code still has the transcript. To keep it out, use `skip_projects`.

The wiki shows the newest 200 sessions. Older pages stay as files.

Session pages mask common forms of passwords, tokens, emails and phone numbers. The masking works with text patterns and **can miss things**. With `mirror`, the session pages are copied too.

The wiki opens in your default browser, or in the one that `BROWSER` names. Cited documents open in your default program for that file type. For this, a small server runs on `127.0.0.1` behind a secret address, and stops after 12 idle hours. On a shared computer, other users can possibly see that address in the process list.

## What to know

- The plugin adds rules and your memory index to each session. Claude then writes pages in `~/agent-memory` itself.
- Text in the memory reaches all later sessions. Read what Claude saves from web pages and documents.
- The weekly backup holds only the Markdown pages and project notes, on the same disk. It does not hold `sources/` or `figures/`. Set `mirror` for a second copy of everything.

## Uninstall

In Claude Code:

```
/plugin uninstall memorypedia@memorypedia
/plugin marketplace remove memorypedia
```

Your data stays. Delete these folders yourself if you do not want it:

- `~/agent-memory`: your pages, session pages, settings and the built wiki.
- `~/.claude/backups/memory-auto`: the weekly backups.
- the `memorypedia` folder inside your `mirror` folder.

A wiki server that still runs stops after 12 idle hours.

## License

MIT
