"""Turn session transcripts into small wiki pages (prompts and final answers only). Off unless config "sessions" is true."""
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import settings

OUT = settings.W / "sessions"
# "curl ... -u ", over continued lines. Bounded, so a long line stays fast.
CURL = r"(?i)(\bcurl\b(?:[^\n\\]|\\\n|\\.){0,300}?\s(?:-[a-z]*u|--user)[ \t=]*"
SECRET = [
    (r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(?:-----END[^\n]*|\Z)", "[private key]"),
    (r"(?<![A-Za-z0-9])(?:sk|gh[pousr]|github_pat|glpat|xox[abp])[-_][A-Za-z0-9_-]{10,}|(?:AKIA|ASIA)[0-9A-Z]{16}|AIza[\w-]{30,}", "[secret]"),
    (r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_.-]{10,}", "[secret]"),
    (r"(?i)\b(bearer\s+)[\w.~+/=-]{16,}", r"\1[secret]"),
    (r"""(?i)\b(authorization["'*`:= \t]{1,8}basic[ \t]+)(?!\[)[\w+/=-]+""", r"\1[secret]"),
    (CURL + r"""(["'])[^\s:"']+:)(?!\[)(?:(?!\2)[^\n])+""", r"\1[secret]"),  # quoted, spaces allowed
    (CURL + r"""[^\s:"']+:)(?!\[)(?:"[^"\n]*"|'[^'\n]*'|[^\s"']+)""", r"\1[secret]"),
    # "pw" is also a variable name, so a plain number stays
    (r"(?i)((?<![a-z])pw(?:\s*[:=]\s*|\s+(?:is|ist)\s+))(?!\[|[\d.,]+(?:\s|$))\S+", r"\1[secret]"),
    (r"(://)[^/\s:@]+:[^/\s@]+@", r"\1[secret]@"),
    (r"""(?i)((?:password|passwort|passwd|pwd|token|secret|api[_-]?key|access[_-]?key)(?:[_-]\w+)?["'*`]{0,3}(?:\s*[:=]\s*|\s+(?:is|ist)(?:\s*:)?\s+)(?:[*_]{1,3}\s+)?)(?!\[)(?:"[^"\n]*"|'[^'\n]*'|\S+)""", r"\1[secret]"),
    (r"(?i)(--(?:password|passwd|token|secret|api[_-]?key|access[_-]?key)[ \t]+)(?![-\[])\S+", r"\1[secret]"),
    (r"[\w.+-]{1,64}@[\w-]+(?:\.[\w-]+)*\.[A-Za-z]{2,}", "[email]"),
    (r"\+\d[\d ()/-]{8,}\d", "[phone]"),
]
LONG = re.compile(r"[A-Za-z0-9+/_=-]{40,}")


def long_string(m):
    """Mask long random strings, keep file paths."""
    s = m[0]
    path = s.count("/") >= 2 and (s.startswith("/") or s == s.lower()) and max(map(len, s.split("/"))) < 40
    return s if path else "[long string]"


def mask(text):
    for pattern, new in SECRET:
        text = re.sub(pattern, new, text)
    return LONG.sub(long_string, text)


def clean(text, limit):
    text = text.encode("utf-8", "replace").decode("utf-8")  # half an emoji must not stop the export
    text = re.sub(r"<(system-reminder|pasted_content|task-notification|agent-message|command-\w+|local-command-\w+)\b.*?</\1[^>]*>", "", text, flags=re.S)
    text = mask(text)
    text = text.replace("[[", "[ [").replace("[^", "[ ^")
    text = text.strip()
    if len(text) > limit:
        text = text[:limit].rstrip() + " …"
    fence, lines = "", []
    for line in text.split("\n"):
        mark = re.match(r"\s*(`{3,}|~{3,})", line)
        if mark and not fence:
            fence = mark[1]
        elif mark and line.strip().startswith(fence) and line.strip() == mark[1]:
            fence = ""
        elif not fence:
            line = re.sub(r"^#{1,6}\s+(.*)$", r"**\1**", line)
        lines.append(line)
    return "\n".join(lines + ([fence] if fence else []))


def turns(path):
    """(title, date, [(prompt, last answer)])"""
    title, date, out = "", "", []
    for line in path.open(encoding="utf-8", errors="replace"):
        try:
            j = json.loads(line)
        except ValueError:
            continue
        if j.get("type") == "ai-title":
            title = j.get("aiTitle") or title
        if j.get("type") not in ("user", "assistant") or j.get("isMeta") or j.get("isSidechain") or j.get("isCompactSummary"):
            continue
        content = j.get("message", {}).get("content", "")
        parts = [content] if isinstance(content, str) else [b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text"]
        text = "\n".join(parts).strip()
        if not text:
            continue
        if j["type"] == "user":
            text = clean(text, 1500)
            if text and not text.startswith(("<", "[Request interrupted", "Base directory for this skill", "Another Claude session", "[SYSTEM", "This session is being continued")):
                date = date or j.get("timestamp", "")[:10]
                out.append([text, ""])
        elif out:
            out[-1][1] = text
    return title, date, [(q, clean(a, 2500)) for q, a in out]


def main():
    config = settings.load()
    if config.get("sessions") is not True:
        return
    OUT.mkdir(parents=True, exist_ok=True)
    failed = []
    for path in (settings.CLAUDE / "projects").glob("*/*.jsonl"):
        project = settings.project_name(path.parent / "memory")
        if settings.skipped(config, project):
            continue
        page = OUT / f"session-{path.stem[:8]}.md"
        # also renew after an update of this script, so better masking reaches old pages
        if page.exists() and page.stat().st_mtime >= max(path.stat().st_mtime, Path(__file__).stat().st_mtime):
            continue
        try:
            title, date, talk = turns(path)
            if not talk:
                continue
            title = " ".join(clean(title or talk[0][0], 500).split())[:80].replace('"', "'")
            desc = " ".join(talk[0][0].split())[:160]
            body = "\n\n".join(f"## {' '.join(q.split())[:70]}\n\n" + "\n".join(f"> {x}" for x in q.splitlines()) + (f"\n\n{a}" if a else "") for q, a in talk)
            part = page.with_suffix(f".{os.getpid()}.part")  # a stopped write must not count as done
            part.touch(mode=0o600)
            part.write_text(f"---\ntitle: {title}\ndescription: {desc}\ntype: session\ncategory: Sessions / {project}\nproject: {project}\nupdated: {date}\n---\n\n{body}\n", encoding="utf-8")
            part.replace(page)
        except Exception as err:
            failed.append(f"{path.name}: {err}")
    # Pages without a transcript cannot be converted again, so mask their text.
    for page in OUT.glob("session-*.md"):
        if page.stat().st_mtime < Path(__file__).stat().st_mtime:
            page.write_text(mask(page.read_text(encoding="utf-8", errors="replace")), encoding="utf-8")
    if failed:
        sys.exit(f"{len(failed)} session(s) not converted, first: {failed[0]}")


if __name__ == "__main__":
    main()
