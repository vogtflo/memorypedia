"""Build Memorypedia, a local Wikipedia-style reader for shared and project memory."""
import base64
import functools
import hashlib
import html
import json
import os
import re
import secrets
import subprocess
import sys
import time
import urllib.parse
import urllib.request
import webbrowser
from itertools import groupby
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import settings

try:
    from markdown_it import MarkdownIt
except ImportError:
    sys.exit("missing Python package markdown-it-py: run `sudo apt install python3-markdown-it`, or see the README")

OUT = settings.W / "site/memorypedia.html"
MD = MarkdownIt("commonmark", {"html": False}).enable("table")
for rule in ("em_open", "em_close"):  # pages use * as multiply and glob, never as italics
    MD.add_render_rule(rule, lambda self, t, i, o, e: t[i].markup)


def image(self, tokens, i, options, env):
    """A figure with its caption. The file is embedded later, so the cache never holds an old one."""
    caption = tokens[i].content
    src = tokens[i].attrGet("src")
    if src.startswith(("http://", "https://")):  # never loaded, only linked
        return f'<a href="{e(src)}" target="_blank" rel="noreferrer">{e(caption) or e(src)}</a>'
    if not src.startswith(("figures/", "./figures/", "~/agent-memory/figures/")):
        return e(caption)
    alt = e(WIKI.sub(lambda m: m[2] or m[1], re.sub(r"\[\^[\w-]+\]", "", caption))).replace("[", "&#91;")  # later passes must not add tags inside an attribute
    return f'<figure class="paper"><img src="fig:{e(tokens[i].attrGet("src"))}" alt="{alt}"><figcaption>{e(caption)}</figcaption></figure>'


MD.add_render_rule("image", image)
# most of the build time, and the server builds again on every reload
markdown = functools.lru_cache(maxsize=2000)(MD.render)
assert "a*b*c" in MD.render("a*b*c") and "<script>" not in MD.render("<script>")
NOTE_DEF = re.compile(r"^\[\^([\w-]+)\]:\s*\[(.+?)\]\(<?(.+?)>?\)\s*$", re.M)
COLORS = ["#d9822b", "#d33", "#14866d", "#36c", "#6b4ba1", "#72777d", "#ac6600", "#c2408c"]
e = html.escape
MAX_FIGURE = 1_500_000  # bytes per picture
# shortcut: all pictures are in one HTML file, serve them one by one above about 50 MB


def embed(src):
    """Data URL of a PNG or JPEG in ~/agent-memory/figures, else None. Pages cannot embed other files."""
    try:
        path = (settings.W / Path(urllib.parse.unquote(html.unescape(src))).expanduser()).resolve()
        kind = {".png": "png", ".jpg": "jpeg", ".jpeg": "jpeg"}.get(path.suffix.lower())
        if kind and path.is_relative_to((settings.W / "figures").resolve()) and path.stat().st_size <= MAX_FIGURE:
            return f"data:image/{kind};base64,{base64.b64encode(path.read_bytes()).decode()}"
    except (OSError, RuntimeError, ValueError):  # RuntimeError: symlink loop before Python 3.13
        pass


def sources():
    yield "Sessions", settings.session_pages(settings.load())
    yield "Shared", sorted(settings.W.glob("*.md"))
    for d in sorted((settings.CLAUDE / "projects").glob("*/memory")):
        yield settings.project_name(d), sorted(d.glob("*.md"))


WIKI = re.compile(r"\[\[([\w-]+)(?:\|([^\]]+))?\]\]")  # [[page]] or [[page|shown text]]


def read(group, path):
    text = path.read_text(encoding="utf-8", errors="replace")
    m = re.match(r"---\n(.*?)\n---\n(.*)", text, re.S)
    meta, body = m.groups() if m else ("", text)

    def field(keys):
        hit = re.search(rf"^\s*(?:{keys}):[ \t]*(.+)$", meta, re.M)
        return hit[1].strip().strip('"').replace('\\"', '"') if hit else ""

    kind = field("type") or "other"
    title = re.sub(r"\b(llm|api)\b", lambda m: m[0].upper(), path.stem.replace("-", " ").capitalize(), flags=re.I)
    default = "General" if group == "Shared" else f"Projects / {group} / {kind}"
    cat = [c.strip() for c in (field("category") or default).split("/")]
    return dict(
        id=f"{group}/{path.stem}", stem=path.stem, group=group, kind=kind, desc=field("description"),
        title=field("title") or title, cat=cat, area=cat[1] if cat[0] == "Projects" and len(cat) > 1 else cat[0],
        depends=[s.strip() for s in field("depends").strip("[]").split(",") if s.strip()],
        date=field("updated|modified")[:10] or time.strftime("%Y-%m-%d", time.localtime(path.stat().st_mtime)),
        body=body, infobox=field("infobox"), sessions=[s.strip() for s in field("sessions").split(",") if s.strip()], project=field("project"), portal=field("portal"),
    )


def find(stem, group, pages):
    hits = [p for p in pages if p["stem"] == stem]
    return next((p for p in hits if p["group"] == group), hits[0] if hits else None)


def link(p):
    return f'<a href="#{e(p["id"])}" title="{e(p["desc"])}">{e(p["title"])}</a>'


def connect(pages):
    """Map (from, to) to 2 when `to` depends on `from`, or to 1 for a plain [[link]]."""
    edges = {(q["id"], p["id"]): 2 for p in pages for s in p["depends"] if (q := find(s, p["group"], pages))}
    for p in pages:
        for s in (m[0] for m in WIKI.findall(p["body"])) if p["group"] != "Sessions" else []:
            q = find(s, p["group"], pages)
            if q and q is not p and (q["id"], p["id"]) not in edges:
                edges.setdefault((p["id"], q["id"]), 1)
    return edges


assert connect([dict(id="a", stem="a", group="", depends=[], body="[[b]]"), dict(id="b", stem="b", group="", depends=["a"], body="[[a]]")]) == {("a", "b"): 2}


def render(p, pages, missing, docs=None):
    notes = {key: (label, target) for key, label, target in NOTE_DEF.findall(p["body"])}

    def cite(key):
        label, target = notes[key]
        if target.startswith(("http://", "https://")):
            return f'<a href="{e(target)}" target="_blank" rel="noreferrer">{e(label)}</a>'
        try:
            path = Path(target).expanduser()
            found = path.exists()
        except (OSError, RuntimeError, ValueError):  # unknown ~user, name too long
            found = False
        if found:
            kind = "doc pdf" if path.suffix.lower() == ".pdf" else "doc"
            if docs is None:  # the static file can only link, the server opens the default program
                kind = kind.replace("doc", "file")
                return f'<a class="{kind}" href="{e(path.absolute().as_uri())}" target="_blank">{e(label)}</a>'
            key_ = hashlib.sha256(str(path).encode()).hexdigest()[:16]
            docs[key_] = path
            return f'<a class="{kind}" href="open/{key_}">{e(label)}</a>'
        missing.append(f"{p['id']}: {target}")
        return f'<span class="red">{e(label)}</span> (file not found)'

    def entry(m):  # "title[^n]" or "title[^n]: summary" links the title to the document
        same = m[2] in notes and html.unescape(m[1]).strip() == notes[m[2]][0]
        return f"<li>{cite(m[2])}{m[3] or ''}</li>" if same else m[0]

    body = re.sub(r"\n(?=\*\*(?:Why|How to apply):\*\*)", "\n\n", NOTE_DEF.sub("", p["body"]))
    out = re.sub(r"<li>([^<]*?)\[\^([\w-]+)\](:[^\n]*?)?</li>", entry, markdown(body))
    def wiki(m):
        q = find(m[1], p["group"], pages)
        text = m[2] or e(q["title"] if q else m[1])
        return f'<a href="#{e(q["id"])}" title="{e(q["title"])}">{text}</a>' if q else f'<span class="red">{text}</span>'

    out = re.sub(r"<code[^>]*>.*?</code>|" + WIKI.pattern, lambda m: m[0] if m[0].startswith("<code") else wiki(m), out, flags=re.S)
    out = re.sub(r"<p>((?:Main article|Main articles|See also):.*?)</p>", r'<p class="hatnote">\1</p>', out)
    def figure_file(m):
        data = embed(m[1])
        if data:
            return f'<img src="{data}" alt="{m[2]}">'
        missing.append(f"{p['id']}: figure {html.unescape(m[1])} (not a PNG or JPEG in figures/, or too large)")
        return '<span class="red">(picture not found or too large)</span>'

    out = re.sub(r'<img src="fig:([^"]*)" alt="([^"]*)">', figure_file, out)
    out = re.sub(r'<p>((?:<figure class="paper">(?:(?!</figure>).)*</figure>\s*)+)</p>', r"\1", out, flags=re.S)
    order = []

    def mark(m):
        if m[1] not in notes:
            return m[0]
        back = ""
        if m[1] not in order:
            order.append(m[1])
            back = f' id="{e(p["id"])}:c{len(order)}"'
        n = order.index(m[1]) + 1
        return f'<sup{back}><a href="#{e(p["id"])}:{n}" title="{e(notes[m[1]][0])}">[{n}]</a></sup>'

    out = re.sub(r"\[\^([\w-]+)\]", mark, out)
    if order:
        refs = "".join(f'<li id="{e(p["id"])}:{n}"><a href="#{e(p["id"])}:c{n}" aria-label="Back to text">^</a> {cite(key)}</li>' for n, key in enumerate(order, 1))
        out += f'<h2>References</h2><ol class="refs">{refs}</ol>'
    heads = []

    def head(m):
        heads.append(m[1])
        return f'<h2 id="{e(p["id"])}:s{len(heads)}">{m[1]}</h2>'

    out = re.sub(r"<h2>(.*?)</h2>", head, out)
    return out


def article(p, pages, missing, edges, docs=None):
    by = {q["id"]: q for q in pages}
    rows = {
        "Depends on": [by[a] for (a, b), kind in edges.items() if b == p["id"] and kind == 2],
        "Needed by": [by[b] for (a, b), kind in edges.items() if a == p["id"] and kind == 2],
        "Related": [by[b if a == p["id"] else a] for (a, b), kind in edges.items() if p["id"] in (a, b) and kind == 1],
    }
    if p["kind"] == "article":
        rows = {}
    near = "".join(f'<tr><th>{name}</th><td>{"<br>".join(map(link, qs))}</td></tr>' for name, qs in rows.items() if qs)
    small = f'<tr><td colspan="2" class="pic"><canvas class="graph" data-id="{e(p["id"])}" tabindex="-1" role="img" aria-label="Graph of connected pages"></canvas></td></tr>' if near else ""
    def fact(m):
        q = find(m[1], p["group"], pages)
        if not q:
            return m[2] or m[1]
        return f'<a href="#{e(q["id"])}" title="{e(q["desc"])}">{m[2] or e(q["title"])}</a>'

    extra = "".join(f"<tr><th>{e(k.strip())}</th><td>{WIKI.sub(fact, e(v.strip()))}</td></tr>"
                    for k, _, v in (x.partition("=") for x in p["infobox"].split(";")) if v)
    mine = sorted((q for q in pages if q["group"] == "Sessions" and q["project"] in p["sessions"]), key=lambda q: q["date"], reverse=True)
    rows_ = "".join(f'<li>{q["date"]} {link(q)}</li>' for q in mine)
    talk = f'<h2 id="{e(p["id"])}:talk">Sessions</h2><ul class="cols">{rows_}</ul>' if mine else ""
    meta = "" if p["kind"] == "article" else f'<tr><th>Type</th><td>{e(p["kind"])}</td></tr><tr><th>Scope</th><td>{e(p["group"])}</td></tr>'
    info = (f'<table class="info"><tr><th colspan="2" class="top">{e(p["title"])}</th></tr>{extra}{small}{near}{meta}'
            f'<tr><th>Updated</th><td>{e(p["date"])}</td></tr></table>')
    crumbs = " › ".join(f'<a href="#Category:{e(c)}">{e(c)}</a>' if c == p["area"] != "Sessions" else e(c) for c in p["cat"])
    return (f'<article id="{e(p["id"])}"><h1>{e(p["title"])}</h1><p class="from">From Memorypedia. Category: {crumbs}</p>'
            f'{info}<p class="lead{" hide" if p["kind"] in ("article", "session") else ""}">{e(p["desc"])}</p>{render(p, pages, missing, docs)}{talk}</article>')


def figure(root, colors, label, few=False):
    keys = "".join(f'<li><a href="#Category:{e(a)}"><i style="background:{c}"></i>{e(a)}</a></li>' for a, c in colors.items() if root in ("", f"Category:{a}"))
    return (f'<figure{" class=few" if few else ""}><canvas class="graph" data-id="{e(root)}" tabindex="-1" role="img" aria-label="{e(label)}"></canvas>'
            '<div class="tools"><button data-do="in" aria-label="Zoom in">+</button><button data-do="out" aria-label="Zoom out">−</button>'
            '<button data-do="reset">Reset</button><button data-do="full">Full screen</button></div>'
            f'<figcaption><p class="tip"></p><ul class="legend">{keys}<li>A → B: B depends on A</li><li>— related</li><li><s></s> same category</li></ul></figcaption></figure>')


def category(area, pages, colors):
    inside = [p for p in pages if p["area"] == area]
    out = ""
    for topic, group in groupby(inside, key=lambda p: p["cat"][-1]):
        items = "".join(f'<li>{link(p)}<br><small>{e(p["desc"])}</small></li>' for p in group)
        out += (f"<h2>{e(topic)}</h2>" if topic != area else "") + f"<ul>{items}</ul>"
    return (f'<article id="Category:{e(area)}"><h1>Category:{e(area)}</h1><p class="from">From Memorypedia. Pages in this category: {len(inside)}</p>'
            f'{figure(f"Category:{area}", colors, f"Graph of {area}", len(inside) < 10)}{out}</article>')


def tree(pages, depth=0):
    out = "".join(f"<li>{link(p)}</li>" for p in pages if len(p["cat"]) == depth)
    for name in dict.fromkeys(p["cat"][depth] for p in pages if len(p["cat"]) > depth):
        inside = [p for p in pages if len(p["cat"]) > depth and p["cat"][depth] == name]
        is_open = " open" if depth < 2 and inside[0]["cat"][0] not in ("Projects", "Sessions") else ""
        out += f"<li><details{is_open}><summary>{e(name)} ({len(inside)})</summary>{tree(inside, depth + 1)}</details></li>"
    return f"<ul>{out}</ul>"


STYLE = """
body{margin:0;font:14px/1.6 sans-serif;color:#202122;background:#fff}
a{color:#36c;text-decoration:none}a:hover{text-decoration:underline}a:visited{color:#6b4ba1}
main a.pdf::after{content:" (PDF)";font-size:11px;color:#54595d}
header{display:flex;gap:24px;align-items:center;padding:8px 24px;border-bottom:1px solid #a2a9b1}
.logo{font:24px 'Linux Libertine',Georgia,serif;color:#202122!important;font-variant:small-caps}
header input{font:inherit;padding:6px 10px;border:1px solid #a2a9b1;flex:0 1 480px;min-width:0}
.wrap{display:grid;grid-template:auto/240px minmax(0,1000px);gap:32px;padding:16px 24px}
main{grid-area:1/2}aside{grid-area:1/1;align-self:start;position:sticky;top:0;max-height:100vh;overflow:auto;font-size:13px}
aside ul{list-style:none;margin:0;padding-left:12px}aside summary{cursor:pointer;font-weight:bold}
aside li a{display:block;padding:1px 4px}aside a.now{background:#eaecf0;color:#202122;font-weight:bold}
h1,h2{font-family:'Linux Libertine',Georgia,serif;font-weight:400;border-bottom:1px solid #a2a9b1;margin:0 0 6px;line-height:1.3}
h1{font-size:28.8px}h2{font-size:21px;margin-top:20px;display:flow-root}h3{font-size:15px;margin:8px 0 0}
.from{font-size:12px;color:#54595d;margin:0 0 10px}article{display:none;overflow-wrap:anywhere}
article li{margin:3px 0}small{font-size:12px;color:#54595d}
.info{float:right;width:300px;margin:0 0 12px 20px;background:#f8f9fa;border:1px solid #a2a9b1;border-collapse:collapse;font-size:12.5px;line-height:1.5}
.info th,.info td{padding:3px 8px;vertical-align:top;text-align:left}.info th{white-space:nowrap}
.info .top{background:#eaecf0;padding:6px;text-align:center;font-size:14px;white-space:normal}.info .pic{padding:0}
figure.paper{display:table;margin:12px 0;padding:6px}figure.paper img{display:block;max-width:min(620px,80vw);max-height:460px}figure.paper figcaption{display:table-caption;caption-side:bottom;border:0;padding:4px 6px}
.lead{font-size:15px;margin-top:0}.red{color:#d73333}
.graph{display:block;width:100%;height:220px;background:#fff;touch-action:pan-y;outline-offset:-2px}
figure{position:relative;margin:12px 0;border:1px solid #a2a9b1;background:#f8f9fa}
figure .graph{height:clamp(420px,64vh,680px)}.few .graph{height:300px}figure:fullscreen{display:flex;flex-direction:column;margin:0}figure:fullscreen .graph{flex:1;height:0}
.tools{position:absolute;top:8px;right:8px;display:flex;gap:4px}
.tools button{font:13px sans-serif;min-width:28px;height:28px;border:1px solid #a2a9b1;background:#f8f9fa;color:#202122;cursor:pointer}.tools button:hover{background:#fff}
figcaption{border-top:1px solid #a2a9b1;padding:6px 10px;font-size:12.5px}.tip{margin:0;height:3.2em;overflow:hidden}
.legend{list-style:none;display:flex;flex-wrap:wrap;gap:0 16px;margin:4px 0 0;padding:0}.legend i{display:inline-block;width:10px;height:10px;border-radius:50%;margin-right:5px}
.legend s{display:inline-block;width:22px;border-top:1px dashed #72777d;vertical-align:middle}.toc{display:table;background:#f8f9fa;border:1px solid #a2a9b1;padding:6px 12px;font-size:13px;margin:10px 0}.toc summary{font-weight:bold;cursor:pointer}.toc ol{margin:4px 0;padding-left:22px}
.hello{border:1px solid #a2a9b1;background:#f8f9fa;padding:8px 14px}.hello b{font:22px 'Linux Libertine',Georgia,serif}
.boxes{display:grid;grid-template-columns:2fr 1fr;gap:12px}.boxes section{padding:6px 10px;border:1px solid}.boxes h2{margin:0;padding:2px 8px;font-size:17px;font-weight:bold;border:1px solid}
.green{background:#f5fffa;border-color:#cef2e0!important}.green h2{background:#cef2e0;border-color:#a3bfb1}
.blue{background:#f5faff;border-color:#cedff2!important}.blue h2{background:#cedff2;border-color:#a3b0bf}
.boxes ul{margin:0;padding-left:20px}.boxes section:only-child{grid-column:1/-1}
article{font-size:15.5px;line-height:1.65}.info,.refs{line-height:1.5}.hide{display:none}.hatnote{font-style:italic;padding-left:24px;margin:2px 0 10px}
h3{font-size:17px;margin:16px 0 4px}#toc a{display:block;padding:3px 4px}#toc a.h3{padding-left:18px}#toc a.here{color:#202122;font-weight:bold}#toc b{display:block;border-bottom:1px solid #a2a9b1;margin-bottom:4px}#nav{margin-top:18px}
#peek{position:absolute;z-index:9;width:320px;background:#fff;border:1px solid #a2a9b1;box-shadow:0 4px 18px #0003;padding:10px 14px;font-size:13.5px;pointer-events:none}#peek b{display:block;font-size:15px;margin-bottom:4px}
.cols{columns:22em}.cols li{break-inside:avoid}article blockquote{margin:4px 0 10px;padding:4px 12px;border-left:3px solid #a2a9b1;background:#f8f9fa}
sup{line-height:0}code{background:#f8f9fa;border:1px solid #eaecf0;padding:0 3px}.refs{font-size:13px;columns:30em}.refs li{break-inside:avoid;margin:0;padding:3px 0}
li:target,sup:target{background:#eaf3ff}table:not(.info){border-collapse:collapse}table:not(.info) :is(td,th){border:1px solid #a2a9b1;padding:3px 8px}
@media(max-width:800px){header,.wrap{padding-left:12px;padding-right:12px}header{gap:12px}.wrap{display:block}aside{position:static;max-height:none;margin-top:24px;border-top:1px solid #a2a9b1}
.info{float:none;width:100%;margin:0 0 10px}.boxes{grid-template-columns:1fr}}
"""
GRAPH = """
const HINT='Point at a dot to see its summary and connections. Click it to open the page. Drag to move, Ctrl + scroll to zoom.';
let stop=()=>{};
function wrap(t){const out=[''];for(const w of t.split(' ')){if((out.at(-1)+w).length>19&&out.at(-1))out.push('');out[out.length-1]+=(out.at(-1)&&' ')+w}
return out.length>3?[out[0],out[1],out[2]+' …']:out}
function graph(c){stop();if(!c)return;
const ctx=c.getContext('2d'),fig=c.closest('figure'),tip=fig?.querySelector('.tip'),root=c.dataset.id;
const kinds=EDGES.filter(l=>l[2]||fig),keep=new Set(kinds.filter(l=>!root||l.includes(root)).flatMap(l=>l.slice(0,2)));
const nodes=NODES.filter(n=>keep.has(n[0])).map(([id,title,color,desc,hub])=>({id,title,color,desc,hub,lines:wrap(title),near:new Set(),x:0,y:0}));
const by=new Map(nodes.map(n=>[n.id,n])),links=kinds.filter(([a,b])=>by.has(a)&&by.has(b)).map(([a,b,kind])=>({a:by.get(a),b:by.get(b),kind}));
links.forEach(({a,b})=>{a.near.add(b);b.near.add(a)});
const hubs=nodes.filter(n=>n.hub),box=()=>{const xs=nodes.map(n=>n.x),ys=nodes.map(n=>n.y);return[Math.min(...xs),Math.max(...xs),Math.min(...ys),Math.max(...ys)]};
nodes.forEach(n=>n.size=n.hub?11:n.id===root?10:5+Math.min(n.near.size,6)*.6);
let zoom=1,px=0,py=0,auto=true,hover=null,drag=null,last=null,moved=0,heat=0,frame=0,flat=1;
// shortcut: compares all pairs, use a grid above about 500 pages
function step(){
for(let i=0;i<nodes.length;i++)for(let j=0;j<i;j++){const a=nodes[i],b=nodes[j],dx=a.x-b.x||.1,dy=a.y-b.y||.1,d=Math.max(dx*dx+dy*dy,400);
let fx=dx/d*60*heat,fy=dy/d*60*heat;const ox=138-Math.abs(dx),oy=58-Math.abs(dy);
if(heat<.3&&ox>0&&oy>0){if(ox/138<oy/58)fx+=Math.sign(dx)*ox*.25;else fy+=Math.sign(dy)*oy*.25}
if(a!==drag){a.x+=fx;a.y+=fy}if(b!==drag){b.x-=fx;b.y-=fy}}
for(const {a,b,kind} of links){const dx=b.x-a.x,dy=b.y-a.y,d=Math.hypot(dx,dy)||1,f=(d-90)/d*(kind?.03:.05)*heat;if(a!==drag){a.x+=dx*f;a.y+=dy*f}if(b!==drag){b.x-=dx*f;b.y-=dy*f}}
for(const n of nodes)if(n!==drag){n.x-=n.x*.02*heat;n.y-=n.y*.02*flat*heat}
heat*=.992}
// Runs the layout a few times until its shape matches the view.
function place(){const wide=Math.max(.3,(c.clientWidth-130)/(c.clientHeight-100));flat=wide;
for(let k=0;k<(fig?5:1);k++){
hubs.forEach((n,i)=>{const t=i*6.283/hubs.length,far=hubs.length>1?150:0;n.x=Math.cos(t)*far*wide;n.y=Math.sin(t)*far});
nodes.forEach((n,i)=>{if(n.hub)return;const h=[...n.near].find(m=>m.hub)||{x:0,y:0};n.x=h.x+Math.cos(i*2.4)*60;n.y=h.y+Math.sin(i*2.4)*60});
heat=1;for(let i=0;i<500;i++)step();heat=0;
const [x0,x1,y0,y1]=box(),off=wide/((x1-x0)/(y1-y0||1)||1);if(Math.abs(off-1)<.1)break;flat*=Math.min(2,Math.max(.5,off))}}
function draw(){const r=devicePixelRatio||1,w=c.clientWidth,h=c.clientHeight;if(!w||!h)return;
if(c.width!==Math.round(w*r)||c.height!==Math.round(h*r)){c.width=Math.round(w*r);c.height=Math.round(h*r)}
if(auto){const [x0,x1,y0,y1]=box();
zoom=Math.min((w-130)/(x1-x0||1),(h-(fig?100:75))/(y1-y0||1),1.3);px=w/2-zoom*(x0+x1)/2;py=(h-(fig?-10:20))/2-zoom*(y0+y1)/2}
ctx.setTransform(r,0,0,r,0,0);ctx.clearRect(0,0,w,h);
const lit=n=>!hover||n===hover||hover.near.has(n),X=n=>px+n.x*zoom,Y=n=>py+n.y*zoom,R=n=>n.size*Math.min(1.4,Math.max(.7,zoom));
for(const {a,b,kind} of links){const on=hover&&(a===hover||b===hover),ang=Math.atan2(Y(b)-Y(a),X(b)-X(a)),x=X(b)-Math.cos(ang)*(R(b)+1),y=Y(b)-Math.sin(ang)*(R(b)+1);
ctx.globalAlpha=hover&&!on?.15:1;ctx.strokeStyle=ctx.fillStyle=on?'#36c':kind?'#72777d':'#c8ccd1';ctx.lineWidth=kind?1.4:1;ctx.setLineDash(kind?[]:[3,3]);
ctx.beginPath();ctx.moveTo(X(a),Y(a));ctx.lineTo(x,y);ctx.stroke();
if(kind===2){ctx.setLineDash([]);ctx.beginPath();ctx.moveTo(x,y);for(const s of[-.4,.4])ctx.lineTo(x-Math.cos(ang+s)*9,y-Math.sin(ang+s)*9);ctx.fill()}}
ctx.setLineDash([]);
for(const n of nodes){ctx.globalAlpha=lit(n)?1:.2;ctx.fillStyle=n.color;ctx.beginPath();ctx.arc(X(n),Y(n),R(n),0,7);ctx.fill();if(n.hub||n.id===root||n===hover){ctx.lineWidth=2;ctx.strokeStyle='#202122';ctx.stroke()}}
const rank=n=>(n===hover)*100+(hover&&lit(n))*50+n.hub*20+(n.id===root)*20+n.near.size,used=[];ctx.textAlign='center';ctx.lineJoin='round';ctx.fillStyle='#202122';
for(const n of[...nodes].sort((a,b)=>rank(b)-rank(a))){ctx.font=n.hub?'bold 13px sans-serif':'12px sans-serif';
const tw=Math.max(...n.lines.map(l=>ctx.measureText(l).width))/2,box=[X(n)-tw,Y(n)+R(n)+2,X(n)+tw,Y(n)+R(n)+3+14*n.lines.length];
if(used.some(b=>box[0]<b[2]&&box[2]>b[0]&&box[1]<b[3]&&box[3]>b[1]))continue;used.push(box);ctx.globalAlpha=lit(n)?1:.2;
n.lines.forEach((l,i)=>{const y=box[1]+11+14*i;ctx.lineWidth=3;ctx.strokeStyle='#fff';ctx.strokeText(l,X(n),y);ctx.fillText(l,X(n),y)})}
ctx.globalAlpha=1}
const paint=()=>{cancelAnimationFrame(frame);frame=requestAnimationFrame(()=>{if(drag&&moved>=4)heat=Math.max(heat,.3);if(heat>.02)step();draw();if(heat>.02)paint()})};
const pick=ev=>{const b=c.getBoundingClientRect(),x=(ev.clientX-b.left-px)/zoom,y=(ev.clientY-b.top-py)/zoom;return nodes.find(n=>Math.hypot(n.x-x,n.y-y)<16/zoom)||null};
const point=n=>{if(n===hover)return;hover=n;c.style.cursor=n?'pointer':'grab';if(tip)tip.textContent=n?n.title+': '+n.desc:HINT;paint()};
const scale=(f,x=c.clientWidth/2,y=c.clientHeight/2)=>{auto=false;f=Math.min(4,Math.max(.2,zoom*f))/zoom;zoom*=f;px=x-(x-px)*f;py=y-(y-py)*f;paint()};
c.onpointerdown=ev=>{c.setPointerCapture(ev.pointerId);drag=pick(ev);last=[ev.clientX,ev.clientY];moved=0};
c.onpointermove=ev=>{if(!last)return point(pick(ev));const dx=ev.clientX-last[0],dy=ev.clientY-last[1];moved+=Math.abs(dx)+Math.abs(dy);last=[ev.clientX,ev.clientY];
if(moved<4)return;auto=false;if(drag){drag.x+=dx/zoom;drag.y+=dy/zoom}else{px+=dx;py+=dy}paint()};
c.onpointerup=()=>{if(drag&&moved<4&&drag.id!==root)location.hash=drag.id;drag=last=null};
c.onpointercancel=()=>{drag=last=null};
c.onpointerleave=()=>{if(!last)point(null)};
// plain scroll keeps scrolling the page
c.onwheel=ev=>{if(!ev.ctrlKey&&!document.fullscreenElement)return;ev.preventDefault();const b=c.getBoundingClientRect();scale(ev.deltaY<0?1.12:.89,ev.clientX-b.left,ev.clientY-b.top)};
fig?.querySelectorAll('button').forEach(b=>b.onclick=()=>({in:()=>scale(1.3),out:()=>scale(.77),reset:()=>{auto=true;place();paint()},full:()=>document.fullscreenElement?document.exitFullscreen():fig.requestFullscreen()})[b.dataset.do]());
if(tip)tip.textContent=HINT;c.style.cursor='grab';
place();draw();
let was=c.clientWidth+'x'+c.clientHeight;
const watch=new ResizeObserver(()=>{const now=c.clientWidth+'x'+c.clientHeight;if(now!==was&&auto&&c.clientWidth)place();was=now;paint()});watch.observe(c);onresize=paint;
stop=()=>{cancelAnimationFrame(frame);watch.disconnect();onresize=null}}
"""
SCRIPT = """
const arts=[...document.querySelectorAll('article')],side=[...document.querySelectorAll('aside a')];
function find(text){const words=text.toLowerCase().split(/\\s+/).filter(Boolean),name=a=>a.querySelector('h1').textContent,rank=a=>words.every(w=>name(a).toLowerCase().includes(w));
const hits=arts.filter(a=>a.id.includes('/')&&words.every(w=>a.textContent.toLowerCase().includes(w))).sort((a,b)=>rank(b)-rank(a));
count.textContent=hits.length?'Results for "'+text+'": '+hits.length+'. Enter opens the first one.':'There were no results matching "'+text+'".';
results.replaceChildren(...hits.map(a=>{const li=document.createElement('li'),link=document.createElement('a'),small=document.createElement('small');
link.href='#'+a.id;link.textContent=name(a);small.textContent=a.querySelector('.lead').textContent;li.append(link,document.createElement('br'),small);return li}))}
function plain(s){try{return decodeURIComponent(s)}catch{return s}}
function go(){const id=plain(location.hash.slice(1))||'main',text=id.startsWith('search:')&&id.slice(7);
if(document.fullscreenElement)document.exitFullscreen();
if(text)find(text);if(document.activeElement!==q)q.value=text||'';
const el=document.getElementById(text?'search':id)||document.getElementById('main'),art=el.closest('article');
arts.forEach(a=>a.style.display=a===art?'block':'none');document.title=art.querySelector('h1').textContent+' - Memorypedia';
side.forEach(a=>{const now=a.getAttribute('href')==='#'+art.id;a.classList.toggle('now',now);if(now){a.setAttribute('aria-current','page');for(let d=a;(d=d.parentElement.closest('details'))&&d.id!=='nav';)d.open=true}else a.removeAttribute('aria-current')});
graph(art.querySelector('.graph'));contents(art);if(el===art)scrollTo(0,0);else el.scrollIntoView()}
arts.forEach(a=>a.querySelectorAll('h2:not([id]),h3').forEach((h,i)=>h.id=a.id+':h'+i));
function contents(art){const list=[...art.querySelectorAll('h2,h3')].filter(h=>!h.closest('.boxes,figure'));
const item=(href,text,cls)=>{const a=document.createElement('a');a.href=href;a.textContent=text;a.className=cls;return a};
const head=document.createElement('b');head.textContent='Contents';
toc.replaceChildren(...(list.length?[head,item('#'+art.id,'(Top)','here'),...list.map(h=>item('#'+h.id,h.textContent,h.tagName.toLowerCase()))]:[]))}
addEventListener('scroll',()=>{const links=[...toc.querySelectorAll('a')];let now=links[0];
for(const a of links.slice(1)){const h=document.getElementById(a.getAttribute('href').slice(1));if(h&&h.getBoundingClientRect().top<90)now=a}
links.forEach(a=>a.classList.toggle('here',a===now))},{passive:true});
// preview of the linked page, as on Wikipedia
addEventListener('mouseover',ev=>{const a=ev.target.closest('article a');const to=a&&document.getElementById(decodeURIComponent((a.getAttribute('href')||'').slice(1)));
if(!to||to.tagName!=='ARTICLE'||!to.id.includes('/')){peek.hidden=true;return}
const first=to.querySelector(':scope>p:not(.from):not(.lead):not(.hatnote)'),lead=to.querySelector('.lead:not(.hide)');
const name=document.createElement('b');name.textContent=to.querySelector('h1').textContent;
const text=(lead||first||{textContent:''}).textContent.replace(/\\[\\d+\\]/g,'');
peek.replaceChildren(name,text.length>260?text.slice(0,260)+' …':text);peek.hidden=false;
const r=a.getBoundingClientRect();peek.style.left=Math.min(r.left+scrollX,document.documentElement.clientWidth-350)+'px';peek.style.top=r.bottom+scrollY+6+'px'});
onhashchange=()=>{peek.hidden=true;go()};go();
onclick=ev=>{const a=ev.target.closest('a');if(a?.hash&&a.hash===location.hash)go()};
q.oninput=()=>{const to=q.value.trim()?'#search:'+encodeURIComponent(q.value.trim()):'#main';if(location.hash.startsWith('#search:'))location.replace(to);else location.hash=to};
q.onkeydown=ev=>{if(ev.key==='Enter'&&results.firstChild&&location.hash.startsWith('#search:')){q.blur();results.querySelector('a').click()}};
onkeydown=ev=>{if(ev.key==='/'&&document.activeElement!==q){ev.preventDefault();q.focus()}};
"""


MAX_SESSIONS = 200


def page(docs=None):
    """The whole reader as HTML. With `docs`, links open through the server and are collected there."""
    pages = [read(g, f) for g, files in sources() for f in files if f.name not in ("MEMORY.md", "index.md") and f.is_file()]
    pages.sort(key=lambda p: (p["cat"][0] == "Projects", p["cat"], p["title"]))
    # shortcut: one HTML file, so older sessions are left out of it
    newest = sorted((p for p in pages if p["group"] == "Sessions"), key=lambda p: p["date"], reverse=True)
    old = {p["id"] for p in newest[MAX_SESSIONS:]}
    pages = [p for p in pages if p["id"] not in old]
    missing = []
    edges = connect(pages)
    notes_ = [p for p in pages if p["group"] != "Sessions"]
    areas = list(dict.fromkeys(p["area"] for p in notes_))
    colors = {a: COLORS[i % len(COLORS)] for i, a in enumerate(areas)}
    articles = "".join(article(p, pages, missing, edges, docs) for p in pages) + "".join(category(a, pages, colors) for a in areas)
    figs = {}  # a picture used on two pages is stored once
    articles = re.sub(r'src="(data:image/[^"]+)"', lambda m: f'data-fig="{figs.setdefault(m[1], len(figs))}"', articles)
    nodes = [[f"Category:{a}", a, c, f"Category with {sum(p['area'] == a for p in pages)} pages", 1] for a, c in colors.items()]
    nodes += [[p["id"], p["title"], colors[p["area"]], p["desc"], 0] for p in notes_]
    lines = [[f"Category:{p['area']}", p["id"], 0] for p in notes_] + [[*pair, kind] for pair, kind in edges.items()]
    data = json.dumps([nodes, lines]).replace("<", "\\u003c")
    recent = ""
    for date, group in groupby(sorted(notes_, key=lambda p: p["date"], reverse=True)[:10], key=lambda p: p["date"]):
        recent += f'<h3>{e(date)}</h3><ul>{"".join(f"""<li>{link(p)} <small>{e(p["desc"])}</small></li>""" for p in group)}</ul>'
    inbox = settings.folder(settings.load(), "inbox")
    drive = ""
    if inbox:
        waiting = [f.name for f in inbox.glob("*") if f.is_file()]
        items = f'<ul>{"".join(f"<li>{e(n)}</li>" for n in waiting)}</ul>' if waiting else "<p>Nothing to file.</p>"
        drive = f'<section class="blue"><h2>Waiting in the inbox</h2>{items}</section>'
    overview = "".join(f'<li>{link(p)}: {e(p["desc"])}</li>' for p in ([p for p in notes_ if p["portal"]] or [p for p in notes_ if p["kind"] == "article"]))
    main_page = (f'<article id="main"><h1>Main Page</h1><div class="hello"><b>Welcome to <a href="#main">Memorypedia</a>,</b><br>the shared memory of your agents. '
                 f'{len(notes_)} articles and {len(pages) - len(notes_)} sessions in {len(areas)} {"category" if len(areas) == 1 else "categories"}.</div>{figure("", colors, "Graph of all pages")}'
                 f'<h2>Overview articles</h2><ul>{overview}</ul>'
                 f'<div class="boxes"><section class="green"><h2>Recently changed</h2>{recent}</section>'
                 f'{drive}</div></article>')
    search = '<article id="search"><h1>Search results</h1><p class="from" id="count" role="status"></p><ul id="results"></ul></article>'
    return (
        '<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width">'
        '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; img-src data:; style-src \'unsafe-inline\'; script-src \'unsafe-inline\'; connect-src \'self\'">'
        f'<title>Memorypedia</title><style>{STYLE}</style><header><a class="logo" href="#main">Memorypedia</a>'
        '<input id="q" aria-label="Search" type="search" placeholder="Search Memorypedia (press /)"></header>'
        f'<div class="wrap"><main>{main_page}{search}{articles}</main><aside><nav id="toc" aria-label="Contents"></nav><details id="nav"><summary>All pages</summary><a href="#main">Main page</a>{tree(pages)}</details></aside><div id="peek" hidden></div></div>'
        f'<script>const [NODES,EDGES]={data},FIGS={json.dumps(list(figs))};document.querySelectorAll("img[data-fig]").forEach(i=>i.src=FIGS[i.dataset.fig]);{GRAPH}{SCRIPT}{CLICK if docs is not None else ""}</script>'
    ), missing, len(pages)


OPENABLE = {".pdf", ".docx", ".xlsx", ".pptx", ".odt", ".txt", ".md", ".csv", ".tex", ".yaml", ".yml", ".json", ".png", ".jpg", ".jpeg"}
CLICK = """
addEventListener('click',ev=>{const a=ev.target.closest('a.doc');if(!a)return;ev.preventDefault();
fetch(a.getAttribute('href'),{method:'POST'}).then(r=>{if(!r.ok)alert('Cannot open '+a.textContent)}).catch(()=>alert('Memorypedia is not running. Open it again from Claude Code.'))});
"""


def open_file(path):
    """Open a document with the system default program. Other types could run code."""
    if path.suffix.lower() not in OPENABLE or not path.is_file():
        return False
    if sys.platform == "win32":
        os.startfile(path)
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(path)], start_new_session=True)
    return True


def serve():
    """Serve the reader on this computer only, until it is idle for 12 hours."""
    token, docs, idle = secrets.token_urlsafe(16), {}, []

    class Handler(BaseHTTPRequestHandler):
        def reply(self, code, body=b""):
            self.send_response(code)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path == f"/{token}/ping":
                return self.reply(204)
            if self.path != f"/{token}/":
                return self.reply(404)
            try:
                body = page(docs)[0].encode("utf-8", "replace")
            except Exception as err:  # else the browser only shows an empty reply
                return self.reply(500, e(f"Memorypedia could not build the page: {err}").encode())
            self.reply(200, body)

        def do_POST(self):
            prefix = f"/{token}/open/"
            path = docs.get(self.path.removeprefix(prefix)) if self.path.startswith(prefix) else None
            self.reply(204 if path and open_file(path) else 404)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.timeout = 12 * 3600
    server.handle_timeout = lambda: idle.append(True)
    state = OUT.parent / ".server"
    state.parent.mkdir(parents=True, exist_ok=True)
    state.touch(mode=0o600)
    state.write_text(json.dumps({"url": f"http://127.0.0.1:{server.server_port}/{token}/", "pid": os.getpid(), "code": Path(__file__).stat().st_mtime}))
    while not idle:
        server.handle_request()


def running():
    """URL of a live server that runs this version of the script, else None."""
    try:
        state = json.loads((OUT.parent / ".server").read_text())
        if state["code"] == Path(__file__).stat().st_mtime:
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(state["url"] + "ping", timeout=5) as r:  # never via a proxy
                return state["url"] if r.status == 204 else None
    except Exception:  # stale file, or another program on that port
        pass


def show():
    url = running()
    if not url:
        quiet = subprocess.DEVNULL
        subprocess.Popen([sys.executable, "-E", __file__, "--serve"], stdin=quiet, stdout=quiet, stderr=quiet, start_new_session=True)
        for _ in range(50):
            time.sleep(0.2)
            if url := running():
                break
    if not url:
        build()
        sys.exit(f"could not start the server, open {OUT}")
    try:
        webbrowser.get()
    except webbrowser.Error:
        sys.exit(f"no browser found, open {url}")
    quiet = subprocess.DEVNULL  # detached: some browsers keep the caller waiting until they close
    subprocess.Popen([sys.executable, "-I", "-c", "import sys, webbrowser; webbrowser.open(sys.argv[1])", url],
                     stdin=quiet, stdout=quiet, stderr=quiet, start_new_session=True)


def build():
    """Write the static file."""
    text, missing, count = page()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.touch(mode=0o600)
    OUT.chmod(0o600)  # holds the session pages
    OUT.write_text(text, encoding="utf-8")
    print(f"{count} pages -> {OUT}")
    for item in missing:
        print("missing source:", item)


def main():
    if "--serve" in sys.argv:
        return serve()
    if "--open" in sys.argv:
        return show()  # the server builds the page, a second build here would double the wait
    build()


if __name__ == "__main__":
    main()
