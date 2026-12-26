"""SessionStart: load the shared memory, check it, back it up, report what needs work."""
import contextlib
import os
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import settings
from settings import CLAUDE, H, W

STAMP = W / ".last-cleanup"
CLAIM = W / ".cleanup-claimed"
LOG = W / ".background-errors"
BACKUPS = CLAUDE / "backups/memory-auto"
FIGURE = re.compile(r"^!\[.*\]\(<?(figures/[^)>]+)>?\)", re.M)
LINK = re.compile(r"\]\(<~/(.+?)>\)\s*$", re.M)
RULES = """# Shared memory (~/agent-memory)
- Save there what helps outside one repository: findings, facts about the user, this computer and tools. No secrets.
- One topic per page, with frontmatter `title`, `description`, `type`, `updated`, `category` (`Area / Topic`) and `depends` (page names). Add one line to `index.md`.
- Update a page before you create one. Cite files as `[^key]`, with `[^key]: [label](<~/path>)` at the end.
- Before you report a task as done, save new findings and decisions that a later session needs.
- Write pages like Wikipedia articles (`type: article`): prose, subject in bold first, `##` sections, `[[page|shown text]]` links in the sentences, `Main article: [[page]]` under a section with its own page, `infobox: Key=Value; Key=Value` and `sessions: <project>` in the frontmatter.
- When a page is new or changes, update the article that leads to it. A topic with several pages gets an overview article.
- Add pictures to articles: key figures of cited papers (at most 3, cut from a `pdftoppm` page render), screenshots or result plots of projects. PNG or JPEG up to 1.5 MB in `~/agent-memory/figures/`, shown with `![what it shows, source[^key]](figures/name.png)` on its own line. Look at each picture first. Take a new screenshot only if the user agrees. No passwords, tokens or other people's data, and no paper figures in public repositories.
- Open a page only when it is relevant. The index follows.
"""


def read(path):
    return path.read_text(encoding="utf-8", errors="replace")


def write(path, text):
    path.write_text(text, encoding="utf-8")


def ensure_memory():
    W.mkdir(parents=True, exist_ok=True)
    if not (W / "index.md").exists():
        write(W / "index.md", "# Shared memory index\n\nOne line per page.\n")


def write_page(name, title, desc, body, hint):
    """Write an auto-made shared page and list it in the index."""
    new = f"---\ntitle: {title}\ndescription: {desc}\ntype: reference\ncategory: General\nupdated: auto\n---\n{body}\n"
    page, index = W / f"{name}.md", W / "index.md"
    old = page.read_bytes().decode("utf-8", "replace") if page.exists() else None
    if old is not None and "updated: auto" not in old:
        raise RuntimeError(f"{page} is your own page, it was not overwritten. Delete it, or set `updated: auto` to renew it")
    if old != new:
        write(page, new)
    if f"({name}.md)" not in index.read_bytes().decode("utf-8", "replace"):
        with index.open("a", encoding="utf-8") as f:  # append: never rewrite the user's text
            f.write(f"\n- [{title}]({name}.md): {hint}\n")


def doc_title(path):
    text = read(path)
    m = re.search(r"^#\s+(.+)$", text, re.M) or re.search(r"\\title\{([^{}\\]*)\}", text)
    name = m[1] if m else path.stem.replace("_", " ")
    return " ".join(re.sub(r"[\[\]<>`*\\]", "", name).split()) or path.stem


SKIP = ("node_modules", "venv", "vendor", "target", "build")


def index_documents():
    body, notes = [], []
    for repo in settings.repos(settings.load()):
        files = []
        for top, dirs, names in os.walk(repo):
            dirs[:] = [d for d in dirs if not d.startswith(".") and d not in SKIP]  # prune before walking
            files += [Path(top) / n for n in names if not n.startswith(".")]
        found = [p for p in sorted(files) if p.suffix in (".md", ".tex") and p.is_file()
                 and (p.suffix == ".md" or "\\documentclass" in read(p))]
        if found:
            body.append(f"\n## {repo.name}")
        for p in found:
            n = len(notes) + 1
            label = f"{doc_title(p)} ({p.relative_to(repo).as_posix()})"
            target = f"~/{p.relative_to(H).as_posix()}" if p.is_relative_to(H) else p.as_posix()
            body.append(f"- {label}[^{n}]")
            notes.append(f"[^{n}]: [{label}](<{target}>)")
    if notes or (W / "sources-repo-documents.md").exists():  # empty an outdated list
        write_page("sources-repo-documents", "Sources: documents in the repositories", "Reports, notes and docs in your repositories",
                   "\n".join(body) + "\n\n" + "\n".join(notes), "document list")


def project_notes():
    return (CLAUDE / "projects").glob("*/memory")


def index_notes():
    body = []
    for d in sorted(project_notes()):
        pages = [p for p in sorted(d.glob("*.md")) if p.name != "MEMORY.md"]
        if pages:
            body.append(f"\n## {settings.project_name(d)}")
        for p in pages:
            m = re.search(r"^description:\s*(.+)$", read(p), re.M)
            body.append(f"- `{p}`: {m[1].strip().strip(chr(34)) if m else p.stem}")
    if body or (W / "project-notes-index.md").exists():
        write_page("project-notes-index", "Project notes of all projects", "Where each project memory note is, to read from any project",
                   "\n".join(body), "detail notes, readable from any project")


def check():
    config = settings.load()
    folders = [W, *sorted(project_notes())]
    pages = [p for d in folders for p in d.glob("*.md")]
    stems = {p.stem for p in pages}
    found, cited = [], set()
    for d in folders:
        index = d / ("index.md" if d == W else "MEMORY.md")
        listed = set(re.findall(r"\]\(<?([^)/>]+)\.md>?\)", read(index))) if index.exists() else set()
        here = {p.stem for p in d.glob("*.md")} - {"MEMORY", "index"}
        found += [f"not in {index}: {s}.md" for s in sorted(here - listed)]
        found += [f"{index} lists a missing page: {s}.md" for s in sorted(listed - here)]
    for p in pages:
        text = read(p)
        found += [f"dead link [[{s}]] in {p}" for s in sorted(set(re.findall(r"\[\[([\w-]+)(?:\|[^\]]+)?\]\]", re.sub(r"(?ms)^[ \t]*(```|~~~).*?^[ \t]*\1|`[^`\n]*`", "", text))) - stems)]
        for target in LINK.findall(text):
            cited.add(H / target)
            if not (H / target).exists():
                found.append(f"missing file in {p.name}: ~/{target}")
    for p in pages:
        for src in FIGURE.findall(read(p)) if p.parent == W else []:
            path = W / src
            if not (path.is_file() and path.stat().st_size <= 1_500_000):
                found.append(f"picture in {p.name} is missing or above 1.5 MB: {src}")
    found += [f"source not cited by any page: {p}" for p in (W / "sources").rglob("*")
              if p.is_file() and p.suffix.lower() in (".pdf", ".docx", ".xlsx", ".pptx") and p not in cited]
    projects, inbox = settings.folder(config, "projects_dir"), settings.folder(config, "inbox")
    if projects and projects.is_dir():
        text = "".join(read(p) for p in W.glob("project-*.md"))
        found += [f"project without a project-<name>.md page that names its path: {d}" for d in sorted(projects.iterdir())
                  if d.is_dir() and not d.is_symlink() and not d.name.startswith(".") and d != inbox
                  and not re.search(rf"{re.escape(projects.name)}/{re.escape(d.name)}(?![\w-])", text)]
    if inbox:
        waiting = [p for p in inbox.glob("*") if p.is_file()]
        if waiting:
            found.append(f"{len(waiting)} file(s) wait in {inbox}: move them to ~/agent-memory/sources/ and cite them")
    return found


def backup():
    """One archive per week, whatever the cleanup state, so a bad cleanup cannot push out good copies."""
    BACKUPS.mkdir(parents=True, exist_ok=True)
    if any(time.time() - p.stat().st_mtime < 7 * 86400 for p in BACKUPS.glob("*.tgz")):
        return
    target = BACKUPS / f"{time.strftime('%Y-%m-%d-%H%M%S')}.tgz"
    part = target.with_suffix(f".{os.getpid()}.part")  # an interrupted write must not count as a backup
    with tarfile.open(part, "w:gz") as tar:
        for p in W.glob("*.md"):
            tar.add(p, Path("agent-memory") / p.name)
        for d in project_notes():
            for p in d.glob("*.md"):
                tar.add(p, Path("project-notes") / d.parent.name / p.name)
    part.replace(target)
    for old in sorted(BACKUPS.glob("*.tgz"))[:-8]:
        old.unlink()


def mirror():
    """Copy memory and archives to the folder `mirror`. Never deletes there, so a local loss stays recoverable."""
    root = settings.folder(settings.load(), "mirror")
    if not root:
        return
    if root.resolve().is_relative_to(W.resolve()):
        raise RuntimeError("mirror must be outside ~/agent-memory")
    if not root.is_dir():
        raise RuntimeError(f"{root} is missing, nothing was copied")
    files = [(p, Path("agent-memory") / p.relative_to(W)) for p in [*W.glob("*.md"), *(W / "sources").rglob("*"), *(p for p in (W / "figures").rglob("*") if not p.is_symlink()), *settings.session_pages(settings.load())]]
    files += [(p, Path("project-notes") / d.parent.name / p.name) for d in project_notes() for p in d.glob("*.md")]
    files += [(p, Path("archives") / p.name) for p in BACKUPS.glob("*.tgz")]
    for src, rel in files:
        dst = root / "memorypedia" / rel
        if not src.is_file():
            continue
        now = src.stat()
        if dst.exists() and (dst.stat().st_size, int(dst.stat().st_mtime)) == (now.st_size, int(now.st_mtime)):
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        part = dst.with_name(f"{dst.name}.{os.getpid()}.part")
        shutil.copy2(src, part)
        part.replace(dst)


def age(path):
    return time.time() - path.stat().st_mtime if path.exists() else float("inf")


def step(name, fn, default=None):
    try:
        return fn()
    except Exception as err:  # one bad file must not silence the other steps
        print(f"Shared memory: {name} failed: {err}")
        return default


def build():
    run = subprocess.run([sys.executable, "-E", str(Path(__file__).with_name("memorypedia.py"))], capture_output=True, text=True)
    if run.returncode:
        raise RuntimeError((run.stderr.strip().splitlines() or ["unknown error"])[-1])


LIMIT = 9000  # Claude Code cuts hook output above 10000 characters


def check_config():
    with contextlib.redirect_stderr(sys.stdout):  # hook stderr is not shown
        config = settings.load()
        for key in ("projects_dir", "inbox", "mirror"):
            settings.folder(config, key)


def cleanup_order():
    if not STAMP.exists() and not CLAIM.exists():
        STAMP.touch()  # a new memory needs no cleanup yet
    elif age(STAMP) > 7 * 86400 and age(CLAIM) > 86400:  # claim: only one session a day gets the order
        CLAIM.touch()
        return (f"Weekly memory cleanup is due (backups are in {BACKUPS}). After the user's task, without waiting to be asked: "
                "merge duplicates, keep the articles in step with their subpages, check all pages and project notes for outdated or contradicting facts (keep the newer or better sourced one, say which), "
                "leave pages with `updated: auto` as they are, fix the findings above, tell the user what changed, "
                f"ask before you delete a page, then run: touch {shlex.quote(str(STAMP))}")


def export_sessions():
    run = subprocess.run([sys.executable, "-E", str(Path(__file__).with_name("sessions.py"))], capture_output=True, text=True)
    if run.returncode:
        raise RuntimeError((run.stderr.strip().splitlines() or ["unknown error"])[-1])


def background():
    """Slow work, outside the session start. Errors are shown at the next start."""
    errors = []
    for name, fn in (("session pages", export_sessions), ("mirror", mirror), ("page build", build)):
        try:
            fn()
        except Exception as err:
            errors.append(f"Shared memory: {name} failed: {err}")
    LOG.write_text("\n".join(errors), encoding="utf-8")


def start_background():
    if LOG.exists() and LOG.read_text(encoding="utf-8").strip():
        print(LOG.read_text(encoding="utf-8"))
    quiet = subprocess.DEVNULL
    how = subprocess.run if os.environ.get("MEMORYPEDIA_WAIT") else subprocess.Popen  # tests wait
    how([sys.executable, "-E", __file__, "--background"], stdin=quiet, stdout=quiet, stderr=quiet, start_new_session=True)


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    new = not (W / "index.md").exists()
    step("setup", ensure_memory)
    step("config", check_config)
    step("backup", backup)
    step("document index", index_documents)
    step("notes index", index_notes)
    found = step("check", check, [])
    out = [RULES]
    if new:
        out.append("This is the first start of Memorypedia. Tell the user that they can run /memorypedia:setup to choose the optional features.")
    if found:
        out.append("Shared memory check found:\n" + "\n".join(f"- {f[:200]}" for f in found[:15]))
        if len(found) > 15:
            out.append(f"- and {len(found) - 15} more")
    out.append(step("cleanup order", cleanup_order) or "")
    index = step("index", lambda: read(W / "index.md"), "")
    fits = len("\n".join(out)) + len(index) < LIMIT
    out.append(index if fits else "The index is too long to show here. Read ~/agent-memory/index.md first.")
    print("\n".join(x for x in out if x), flush=True)
    step("background start", start_background)


if __name__ == "__main__":
    background() if "--background" in sys.argv else main()
