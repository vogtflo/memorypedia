"""Run: python3 tests/test_memory.py"""
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "plugin/scripts"


def run(home, script):
    env = {**os.environ, "HOME": str(home), "USERPROFILE": str(home), "PYTHONUSERBASE": site, "MEMORYPEDIA_WAIT": "1"}
    env.pop("CLAUDE_CONFIG_DIR", None)
    done = subprocess.run([sys.executable, str(SCRIPTS / script)], env=env, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    return done.stdout


import site as _site

site = _site.getuserbase()

with tempfile.TemporaryDirectory() as tmp:
    home = Path(tmp)
    memory = home / "agent-memory"

    out = run(home, "memory_care.py")  # first start on an empty home
    assert "Shared memory index" in out and "failed" not in out, out
    assert "cleanup is due" not in out
    assert "/memorypedia:setup" in out
    assert "/memorypedia:setup" not in run(home, "memory_care.py")
    assert (memory / "site/memorypedia.html").exists()

    (home / "code/done").mkdir(parents=True)
    (home / "code/web").mkdir()
    (home / "mirror").mkdir()
    (memory / "sources").mkdir()
    (memory / "sources/a.pdf").write_text("x")
    (memory / "config.json").write_text('{"projects_dir": "~/code", "mirror": "~/mirror"}')
    (memory / "project-done.md").write_text("About the web. `~/code/done` [[nowhere]]\n")
    (memory / "index.md").write_text("- [p](project-done.md)\n- [gone](gone.md)\n")

    out = run(home, "memory_care.py")
    assert "missing page: gone.md" in out and "[[nowhere]]" in out, out
    assert "code/web" in out and "code/done" not in out, out
    (memory / "sources/a.pdf").unlink()
    run(home, "memory_care.py")
    assert (home / "mirror/memorypedia/agent-memory/sources/a.pdf").read_text() == "x"

    (archive,) = (home / ".claude/backups/memory-auto").glob("*")
    with tarfile.open(archive) as tar:
        assert "agent-memory/index.md" in tar.getnames()

    # The server opens a cited document with the default program.
    if sys.platform.startswith("linux"):
        (memory / "sources/b.pdf").write_text("x")
        (memory / "cite.md").write_text("A[^1]\n\n[^1]: [B](<~/agent-memory/sources/b.pdf>)\n")
        fake, log = home / "bin", home / "opened"
        fake.mkdir()
        (fake / "xdg-open").write_text(f'#!/bin/sh\necho "$1" >> "{log}"\n')
        (fake / "xdg-open").chmod(0o755)
        env = {**os.environ, "HOME": str(home), "PYTHONUSERBASE": site, "PATH": f"{fake}:{os.environ['PATH']}"}
        server = subprocess.Popen([sys.executable, str(SCRIPTS / "memorypedia.py"), "--serve"], env=env)
        try:
            state = memory / "site/.server"
            for _ in range(100):
                if state.exists() and state.read_text():
                    break
                time.sleep(0.1)
            url = json.loads(state.read_text())["url"]
            text = urllib.request.urlopen(url).read().decode()
            key = re.search(r'href="open/([0-9a-f]+)"', text)[1]
            assert urllib.request.urlopen(urllib.request.Request(f"{url}open/{key}", method="POST")).status == 204
            for bad in (f"{url}open/nothing", url.rsplit("/", 2)[0] + "/wrong/"):
                try:
                    urllib.request.urlopen(urllib.request.Request(bad, method="POST"))
                    raise AssertionError(bad)
                except urllib.error.HTTPError as err:
                    assert err.code == 404
            for _ in range(50):
                if log.exists():
                    break
                time.sleep(0.1)
            assert log.read_text().strip().endswith("b.pdf")
        finally:
            server.terminate()
            server.wait()
    # Findings of the release review.
    (memory / "config.json").write_text('{"repos": "~", "mirror": "~/agent-memory/sources"}')
    (memory / "project-notes-index.md").write_text("my own page")
    (home / ".claude/projects/x/memory").mkdir(parents=True)
    (home / ".claude/projects/x/memory/n.md").write_text("note")
    (memory / "index.md").write_bytes("Z\u00fcrich".encode("latin-1") + b"\r\n" + b"x" * 20000)
    (home / "docs").mkdir()
    (home / "docs/a.docx").write_text("x")
    (memory / "p.md").write_text("---\nupdated: <script>/*\n---\nA[^1]\n\n[^1]: [Design document](<~/docs/a.docx>)\n")
    run(home, "memory_care.py")
    out = run(home, "memory_care.py")  # errors of the background step show one start later
    assert len(out) < 10000 and "too long" in out and "own page" in out and "outside" in out, out
    assert (memory / "project-notes-index.md").read_text() == "my own page"
    assert (memory / "index.md").read_bytes().startswith(b"Z\xfcrich\r\n")
    assert not (memory / "sources-repo-documents.md").exists()
    text = (memory / "site/memorypedia.html").read_text()
    assert "<script>/*" not in text and "Design document" in text and "docs/a.docx" in text
    (memory / "project-notes-index.md").unlink()
    (memory / "config.json").write_text('{"mirror": ["~/m"]}')
    assert "must be a path" in run(home, "memory_care.py")
    (memory / "config.json").write_text("{bad")
    assert "not valid" in run(home, "memory_care.py")
    run(home, "memory_care.py")
    out = run(home, "memory_care.py")
    assert "failed" not in out, out

    # Weekly cleanup: once when due, then claimed.
    os.utime(memory / ".last-cleanup", (0, 0))
    (memory / ".cleanup-claimed").unlink(missing_ok=True)
    assert "cleanup is due" in run(home, "memory_care.py")
    assert "cleanup is due" not in run(home, "memory_care.py")

    # Bad citation, equal project names, removed repos, wrong config types.
    slug = re.sub(r"[^A-Za-z0-9]", "-", str(home))
    for name in (f"{slug}-x", f"{slug}-Documents-x"):
        (home / ".claude/projects" / name / "memory").mkdir(parents=True)
        (home / ".claude/projects" / name / "memory/same.md").write_text("n")
    (memory / "bad.md").write_text("A[^1]\n\n[^1]: [x](<~nouser/file.pdf>)\n")
    (home / "code/r/node_modules").mkdir(parents=True)
    (home / "code/r/a.md").write_text("# Kept")
    (home / "code/r/node_modules/b.md").write_text("# Skipped")
    (memory / "config.json").write_text('{"repos": ["~/code/r", 5]}')
    run(home, "memory_care.py")
    listing = (memory / "sources-repo-documents.md").read_text()
    assert "Kept" in listing and "Skipped" not in listing
    text = (memory / "site/memorypedia.html").read_text()
    assert '<article id="x/same"' in text and '<article id="Documents-x/same"' in text
    (memory / "config.json").write_text('{"projects_dir": 5, "inbox": 5}')
    out = run(home, "memory_care.py")
    assert "failed" not in out, out
    assert "Kept" not in (memory / "sources-repo-documents.md").read_text()

    # Articles, and session pages only when switched on.
    log = home / ".claude/projects" / f"{slug}-x" / "0123456789.jsonl"
    log.write_text(json.dumps({"type": "user", "timestamp": "2026-01-02T00:00:00Z", "message": {"content": "my password is hunter2 and a@b.ch [[no]]"}}) + "\n"
                   + json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": "done"}]}}) + "\n")
    (memory / "art.md").write_text("---\ntype: article\ninfobox: Key=Val\nsessions: x\n---\n**Art** links to [[cite|a source page]].\n\nMain article: [[cite]]\n")
    (memory / "config.json").write_text("{}")
    run(home, "memory_care.py")
    assert not (memory / "sessions").exists()
    (memory / "config.json").write_text('{"sessions": true, "mirror": "~/mirror"}')
    run(home, "memory_care.py")
    run(home, "memory_care.py")
    (session,) = (memory / "sessions").glob("*.md")
    text = session.read_text()
    assert "hunter2" not in text and "a@b.ch" not in text and "[[no]]" not in text and "done" in text
    assert (home / "mirror/memorypedia/agent-memory/sessions" / session.name).exists()
    html = (memory / "site/memorypedia.html").read_text()
    assert ">a source page</a>" in html and 'class="hatnote"' in html and "<th>Key</th><td>Val</td>" in html and "Sessions/session-01234567" in html
    (memory / "config.json").write_text('{"sessions": true, "skip_projects": "x"}')
    # Excluded pages that exist already are neither shown nor copied.
    (home / "mirror2").mkdir()
    (memory / "config.json").write_text('{"sessions": true, "skip_projects": "x", "mirror": "~/mirror2"}')
    run(home, "memory_care.py")
    assert "session-01234567" not in (memory / "site/memorypedia.html").read_text()
    assert not (home / "mirror2/memorypedia/agent-memory/sessions").exists()
    session.unlink()
    run(home, "memory_care.py")
    assert not list((memory / "sessions").glob("*.md"))

    # Audit findings: secrets, titles, bad characters, file mode, fact box, code blocks.
    secrets_ = ["hunter2", "hunter3", "hunter4", "AKI" "AABCDEFGHIJKLMNOP", "glp" "at-abcdefghij1234567890", "c@d.ch", "Zm9vYmFy" * 6, "pa55word"]
    path = "/home/someone/Documents/memorypedia/plugin/scripts/memory_care.py"
    said = 'DB_PASSWORD=hunter2 {"password": "hunter3"} PWD: \'hunter4\' ' + " ".join(secrets_[3:5]) + f" {secrets_[6]} https://u:pa55word@host/x {path} \udcff"
    (log.parent / "11111111.jsonl").write_text(json.dumps({"type": "ai-title", "aiTitle": "c@d.ch <img src=y>"}) + "\n"
                                              + json.dumps({"type": "user", "message": {"content": said}}) + "\n")
    (memory / "evil.md").write_text("---\ntitle: <img src=x>\n---\nx\n")
    (memory / "art.md").write_text("---\ninfobox: K=[[cite|short name]]\n---\n[[evil]] [[session-11111111]]\n\n```toml\n[[bin]]\n```\n")
    (memory / "config.json").write_text('{"sessions": true}')
    run(home, "memory_care.py")
    text = (memory / "sessions/session-11111111.md").read_text()
    assert not [s for s in secrets_ if s in text], text
    assert path in text
    out_file = memory / "site/memorypedia.html"
    html = out_file.read_text().split("<script>const")[0]
    assert "<img src=" not in html and ">short name</a>" in html and 'class="red">bin' not in html
    if os.name == "posix":
        assert out_file.stat().st_mode & 0o777 == 0o600

    # Second audit: more secret forms, normal words, code blocks, many sessions.
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(SCRIPTS))
    from sessions import clean

    for said in ("clientSecret=x9x9x9", "accessToken: x9x9x9", "**Password:** x9x9x9", "**Password**: x9x9x9", "password is: x9x9x9", "mysql --password x9x9x9"):
        assert "x9x9x9" not in clean(said, 500), said
    for said in ("risk-assessment-procedure", "disk-usage-report-2026", "task_notification_handler", "npm i react@18.3.1", "```sh\n# a comment\n```"):
        assert clean(said, 500) == said, clean(said, 500)
    cut = clean("```sh\n" + "echo x\n" * 500 + "```", 100)
    assert cut.endswith("\n```") and cut.count("```") == 2, cut
    assert clean("## Head", 500) == "**Head**"

    for said, hidden in (("Authorization: Basic dXNlcjpodW50ZXIy", "dXNl"), ("curl -s -u admin:x9x9x9 https://x", "x9x9"),
                         ('curl --user "admin:x9x9x9" x', "x9x9"), ("my pw: x9x9x9", "x9x9"), ("Passwort ist x9x9x9", "x9x9"),
                         ('"Authorization": "Basic dXNlcjpodW50ZXIy"', "dXNl"), ("curl https://x \\\n  -su admin:x9x9x9", "x9x9"),
                         ("curl -uadmin:x9x9x9 x", "x9x9"), ('curl -u admin:"x9x9x9" x', "x9x9"), ("curl -u 'admin:my x9x9x9' x", "x9x9"),
                         ("DB_PW=x9x9x9", "x9x9"), ("a@b.com-c@d.com", "c@d"), ("a@b.de.c@d.de", "c@d")):
        assert hidden not in clean(said, 500), said
    assert clean("pw = 3.2 MPa", 500) == "pw = 3.2 MPa"
    start = time.time()
    clean("a" * 150000, 500)
    clean("curl https://example.com/ " * 6000, 500)
    assert time.time() - start < 5, "masking a long paste is slow"

    import settings
    for name in ("Client-Work", "client work", "~/code/client-work", "~/Documents/code/client-work", "~/documents/code/client-work", "Documents/code/client-work", "client_work"):
        assert settings.skipped({"skip_projects": [name]}, "code-client-work"), name
    for name in ("", "~", "~nosuchuser", "other"):
        assert not settings.skipped({"skip_projects": [name]}, "code-client-work"), name

    # A page older than the script is written again, so better masking reaches it.
    (memory / "config.json").write_text('{"sessions": true}')
    old_page = memory / "sessions/session-11111111.md"
    old_page.write_text("old masking")
    os.utime(log.parent / "11111111.jsonl", (0, 0))
    os.utime(old_page, (1, 1))
    orphan = memory / "sessions/session-orphan00.md"
    orphan.write_text("curl -u a:x9x9x9 x")
    os.utime(orphan, (1, 1))
    run(home, "sessions.py")
    assert old_page.read_text() != "old masking"
    assert "x9x9x9" not in orphan.read_text()
    orphan.unlink()

    (memory / "index.md").write_text("- [c](c.md)\n")
    (memory / "c.md").write_text("```toml\n[[bin]]\n```\n")
    assert "[[bin]]" not in run(home, "memory_care.py")
    for i in range(205):
        (memory / f"sessions/session-z{i:03d}.md").write_text(f"---\ntype: session\nproject: p\nupdated: 2030-01-01\n---\nx\n")
    (memory / "config.json").write_text('{"sessions": true}')
    run(home, "memorypedia.py")
    assert (memory / "site/memorypedia.html").read_text().count('<article id="Sessions/') == 200
    # Figures: only PNG or JPEG files inside figures/ are embedded.
    (memory / "figures").mkdir()
    (memory / "figures/a b.png").write_bytes(b"PNGDATA")
    (memory / "secret.png").write_bytes(b"SECRET")
    (memory / "fig.md").write_text("![Cell size[^k]](<figures/a b.png>)\n\n![x](figures/../secret.png)\n\n![y](https://example.com/y.png)\n\n[^k]: [Paper](<~/nothing.pdf>)\n")
    (memory / "config.json").write_text('{"mirror": "~/mirror"}')
    run(home, "memory_care.py")
    html = (memory / "site/memorypedia.html").read_text()
    assert "data:image/png;base64,UE5HREFUQQ==" in html and "U0VDUkVU" not in html and 'src="https://' not in html
    assert '<figcaption>Cell size<sup' in html and 'alt="Cell size"' in html
    assert (home / "mirror/memorypedia/agent-memory/figures/a b.png").exists()

    # Pictures: stored once, no link in hidden text, refused files are named, links out and large files stay out.
    (memory / "figures/big.png").write_bytes(b"x" * 1_500_001)
    if os.name == "posix":
        (memory / "figures/out.png").symlink_to(memory / "secret.png")
    (memory / "fig.md").write_text("![See [[art]]](<figures/a b.png>)\n\n![again](<figures/a b.png>)\n\n![big](figures/big.png)\n\n![out](figures/out.png)\n")
    run(home, "memorypedia.py")
    html = (memory / "site/memorypedia.html").read_text()
    assert html.count("UE5HREFUQQ==") == 1 and html.count('data-fig="0"') == 2 and 'alt="See art"' in html
    assert html.count("(picture not found or too large)") >= 2 and "U0VDUkVU" not in html

    # Review: no tags inside alt, other path spellings work, web images stay links, the session start names lost pictures.
    (memory / "x onload=y.md").write_text("![q[^[^a]k]](<figures/a b.png>)\n\n[^k]: [K](<~/nothing.pdf>)\n")
    (memory / "fig.md").write_text("![h](<~/agent-memory/figures/a b.png>)\n\n![d](<./figures/a b.png>)\n\n![web](https://example.com/y.png)\n\n![big](figures/big.png)\n")
    out = run(home, "memory_care.py")
    assert "above 1.5 MB: figures/big.png" in out, out
    html = (memory / "site/memorypedia.html").read_text()
    assert not re.search(r'alt="[^"]*<', html) and 'data-fig="0" alt="h"' in html and 'data-fig="0" alt="d"' in html
    assert '<a href="https://example.com/y.png"' in html
    (memory / "x onload=y.md").unlink()

    # A page that cannot be read gives an error text in the browser, not an empty reply.
    if os.name == "posix" and os.geteuid():
        (memory / "locked.md").write_text("x")
        (memory / "locked.md").chmod(0)
        state = memory / "site/.server"
        state.unlink(missing_ok=True)
        env = {**os.environ, "HOME": str(home), "PYTHONUSERBASE": site}
        server = subprocess.Popen([sys.executable, str(SCRIPTS / "memorypedia.py"), "--serve"], env=env)
        try:
            for _ in range(100):
                if state.exists() and state.read_text():
                    break
                time.sleep(0.1)
            try:
                urllib.request.urlopen(json.loads(state.read_text())["url"])
                raise AssertionError("no error")
            except urllib.error.HTTPError as err:
                assert err.code == 500 and b"could not build" in err.read()
        finally:
            server.terminate()
            server.wait()
            (memory / "locked.md").unlink()
print("ok")
