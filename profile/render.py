#!/usr/bin/env python3
"""Animated SVG cards for a GitHub profile README.

    python profile/render.py                 render every card into profile/cards/
    python profile/render.py --only header   render a subset (comma separated names)
    STATIC=1 python profile/render.py        render the final frame, no animation
    OFFLINE=1 python profile/render.py       never touch the network (sample data)
    OUT_DIR=/tmp/cards python profile/render.py   write somewhere else

Every card is a self-contained SVG that works inside GitHub's image sandbox: no
JavaScript, one inline <style> block (CSS keyframes) plus SMIL, fonts subset to
exactly the characters used and embedded as base64 WOFF, text measured from the
font's hmtx table, all animation switched off under prefers-reduced-motion.

Edit CONFIG below for your details. Needs: pip install fonttools pillow
"""
from __future__ import annotations

import base64
import datetime as dt
import io
import json
import math
import os
import random
import re
import sys
import tarfile
import urllib.request
from pathlib import Path
from xml.dom import minidom

from fontTools import subset as ftsubset
from fontTools.ttLib import TTFont
from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent
OUT = Path(os.environ.get("OUT_DIR") or HERE / "cards")
FONT_DIR = HERE / "fonts"
STATIC = os.environ.get("STATIC") == "1"
OFFLINE = os.environ.get("OFFLINE") == "1"
TOKEN = os.environ.get("GITHUB_TOKEN", "")

# --------------------------------------------------------------------------- config
CONFIG = {
    "login": "Dineshs65663",
    "name": "Dinesh S",
    "roles": [
        "Full-Stack Developer",
        "Bot Engineer & Automation Builder",
        "Django | React | Python",
        "Turning ideas into working systems",
    ],
    "location": "Bengaluru, India",
    "college": "B.E. Computer Science, KS School of Engineering & Management",
    "college_years": "2021–2025",
    "learning": "Data Science · Django REST Framework · Flask · Docker",
    "status": "Open to work",
    "email": "dineshs65663@gmail.com",
    "linkedin": "https://www.linkedin.com/in/dinesh-s-434359202",
    "portfolio": "https://dinesh-projects.netlify.app/",
    "footer": "Thanks for stopping by — let's build something that scales.",
    # logos on the dashed orbit in the header (slugs from profile/icons.json)
    "orbit": ["python", "django", "react", "javascript", "mysql", "docker", "git", "telegram"],
    # 3 rings x 12 tools. Some are padding around your real stack (marked pad) -- trim freely,
    # but keep 12 per ring so the rings stay evenly spaced.
    "rings": [
        ("LANGUAGES · FRONTEND", "#FF8A3D", ["python", "javascript", "typescript", "java", "c", "html5", "css",
                                            "react", "tailwindcss", "nodedotjs", "npm", "express"]),  # typescript c npm express = pad
        ("BACKEND · DATA", "#8FD694", ["django", "flask", "fastapi", "mysql", "sqlite", "mongodb", "postgresql",
                                      "redis", "pandas", "numpy", "scikitlearn", "jupyter"]),  # fastapi postgresql redis = pad
        ("TOOLS · CLOUD", "#FF9EB1", ["git", "github", "githubactions", "postman", "docker", "linux", "vercel",
                                     "netlify", "telegram", "aws", "selenium", "nginx"]),  # linux aws nginx = pad
    ],
    "chat": [
        ("Hey! Who are you and what do you build?",
         "I'm Dinesh, a full-stack developer and bot engineer in Bengaluru. I ship web apps, Telegram bots and OSINT tooling."),
        ("What does your stack look like?",
         "Python and Django on the back end, React on the front, MySQL and SQLite for data. Flask and Docker are next."),
        ("Where have you worked and studied?",
         "Maven Silicon, Prinston Smart Engineers, 24/7 InTouch CX and PTW. B.E. Computer Science at KS School of Engineering & Management."),
        ("What are you looking for next?",
         "Full-stack, backend or automation roles where I can own things end to end. Let's build something."),
    ],
    "projects": [
        dict(repo="furniture-ecommerce", lang="Python", tech=["django", "mysql", "javascript"],
             desc="Full-stack store with a dynamic cart, auto-generated invoices, and MySQL-backed order management."),
        dict(repo="telegram-osint-bots", lang="Python", tech=["python", "telegram"],
             desc="Phone and vehicle lookup bots with an automated data-retrieval pipeline over public APIs."),
        dict(repo="game-economy-bot", lang="Python", tech=["python", "sqlite", "telegram"],
             desc="Telegram game with a full economy, leaderboards, and persistent SQLite state."),
        dict(repo="xor-zlib-encoder-bot", lang="Python", tech=["python", "telegram"],
             desc="Encodes and decodes .py files with a custom XOR key layered over zlib compression."),
    ],
    # Competitive programming. Put your usernames here; the script then scrapes live numbers
    # and falls back to clearly labelled sample data when a profile cannot be read.
    "platforms": {
        "leetcode": {"user": "", "goal": 500},
        "codechef": {"user": "", "goal": 300},
        "geeksforgeeks": {"user": "", "goal": 300},
        "hackerrank": {"user": "", "goal": 100},
    },
}

# --------------------------------------------------------------------------- palette
BG0 = "#0F1012"
BORDER = "#26292E"
PANEL = "#16181B"
TEXT = "#F3EEE6"
MUTED = "#A29C94"
TANG = "#FF8A3D"
BUTTER = "#FFD45C"
SAGE = "#8FD694"
BLUSH = "#FF9EB1"
INK = "#17120C"
HEAT = ["#1C1E22", "#2E4429", "#4C7A38", "#8FD694", "#FFD45C", "#FF8A3D"]
ACCENTS = [TANG, BUTTER, SAGE, BLUSH]

# --------------------------------------------------------------------------- small helpers


def f(v) -> str:
    if isinstance(v, float):
        s = f"{v:.2f}".rstrip("0").rstrip(".")
        return "0" if s in ("-0", "") else s
    return str(v)


def attrs(**kw) -> str:
    out = []
    for k, v in kw.items():
        if v is None:
            continue
        out.append(f' {"class" if k == "cls" else k.replace("_", "-")}="{f(v)}"')
    return "".join(out)


def esc(s) -> str:
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def rect(x, y, w, h, rx=None, **kw):
    return f'<rect x="{f(x)}" y="{f(y)}" width="{f(w)}" height="{f(h)}"' + (f' rx="{f(rx)}"' if rx else "") + attrs(**kw) + "/>"


def circle(cx, cy, r, **kw):
    return f'<circle cx="{f(cx)}" cy="{f(cy)}" r="{f(r)}"' + attrs(**kw) + "/>"


def ellipse(cx, cy, rx, ry, **kw):
    return f'<ellipse cx="{f(cx)}" cy="{f(cy)}" rx="{f(rx)}" ry="{f(ry)}"' + attrs(**kw) + "/>"


def path(d, **kw):
    return f'<path d="{d}"' + attrs(**kw) + "/>"


def line(x1, y1, x2, y2, **kw):
    return f'<line x1="{f(x1)}" y1="{f(y1)}" x2="{f(x2)}" y2="{f(y2)}"' + attrs(**kw) + "/>"


def g(content, **kw):
    return "<g" + attrs(**kw) + ">" + (content if isinstance(content, str) else "".join(content)) + "</g>"


def poly(points, **kw):
    return '<polygon points="' + " ".join(f"{f(x)},{f(y)}" for x, y in points) + '"' + attrs(**kw) + "/>"


def stop(off, color, op=None):
    return f'<stop offset="{f(off)}" stop-color="{color}"' + (f' stop-opacity="{f(op)}"' if op is not None else "") + "/>"


def lin_grad(id_, stops, x1=0, y1=0, x2=0, y2=1, user=False, extra=""):
    units = ' gradientUnits="userSpaceOnUse"' if user else ""
    return (f'<linearGradient id="{id_}" x1="{f(x1)}" y1="{f(y1)}" x2="{f(x2)}" y2="{f(y2)}"{units}{extra}>'
            + "".join(stop(*s) for s in stops) + "</linearGradient>")


def rad_grad(id_, stops, cx=.5, cy=.5, r=.5, fx=None, fy=None, user=False):
    units = ' gradientUnits="userSpaceOnUse"' if user else ""
    fxy = f' fx="{f(fx)}" fy="{f(fy)}"' if fx is not None else ""
    return (f'<radialGradient id="{id_}" cx="{f(cx)}" cy="{f(cy)}" r="{f(r)}"{fxy}{units}>'
            + "".join(stop(*s) for s in stops) + "</radialGradient>")


def kf(name, stops):
    """stops: list of (percent|'a%,b%', declarations[, timing-function])"""
    out = [f"@keyframes {name}{{"]
    for st in stops:
        p, decl = st[0], st[1]
        p = p if isinstance(p, str) else f"{f(float(p))}%"
        if len(st) > 2:
            decl += f";animation-timing-function:{st[2]}"
        out.append(f"{p}{{{decl}}}")
    out.append("}")
    return "".join(out)


def rgb(c):
    c = c.lstrip("#")
    return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))


def hx(r, g_, b):
    return "#%02X%02X%02X" % tuple(max(0, min(255, round(v))) for v in (r, g_, b))


def mix(a, b, t):
    ra, rb = rgb(a), rgb(b)
    return hx(*[ra[i] + (rb[i] - ra[i]) * t for i in range(3)])


def shade(c, k):
    r, g_, b = rgb(c)
    return hx(r * k, g_ * k, b * k)


def lum(c):
    r, g_, b = [v / 255 for v in rgb(c)]
    return .2126 * r + .7152 * g_ + .0722 * b


def lerp(a, b, t):
    return a + (b - a) * t


def smooth(t):
    return t * t * (3 - 2 * t)


def fmt_num(n) -> str:
    n = int(round(n))
    if n >= 100000:
        return f"{n / 1000:.0f}k"
    if n >= 10000:
        return f"{n / 1000:.1f}k".replace(".0k", "k")
    return f"{n:,}"


def fmt_date(d: dt.date, year=True) -> str:
    return d.strftime("%b %-d, %Y") if year else d.strftime("%b %-d")


def log(*a):
    print("[render]", *a, file=sys.stderr)


# --------------------------------------------------------------------------- fonts
FONT_KEYS = ["f5", "f7", "f8", "fm"]
# key -> (fontsource package, weight, stand-in file used only when fontsource is unreachable)
FONT_SPECS = {
    "f5": ("bricolage-grotesque", 500, "BricolageGrotesque-Regular.ttf"),
    "f7": ("bricolage-grotesque", 700, "BricolageGrotesque-Bold.ttf"),
    "f8": ("bricolage-grotesque", 800, "BricolageGrotesque-Bold.ttf"),
    "fm": ("fragment-mono", 400, "JetBrainsMono-Regular.ttf"),
}
STANDIN_DIRS = [os.environ.get("FONT_FALLBACK_DIR", ""), "/mnt/skills/examples/canvas-design/canvas-fonts",
                "/usr/share/fonts/truetype/dejavu"]
STANDIN_LAST = {"f5": "DejaVuSans.ttf", "f7": "DejaVuSans-Bold.ttf", "f8": "DejaVuSans-Bold.ttf", "fm": "DejaVuSansMono.ttf"}


class Font:
    def __init__(self, path_: Path, standin=False):
        self.path = path_
        self.standin = standin
        tt = TTFont(str(path_))
        self.upm = tt["head"].unitsPerEm
        self.cmap = tt.getBestCmap()
        self.hmtx = tt["hmtx"]
        self.missing = set()
        tt.close()

    def adv(self, ch):
        gname = self.cmap.get(ord(ch))
        if gname is None:
            self.missing.add(ch)
            gname = self.cmap.get(ord(" "))
        return self.hmtx[gname][0]

    def width(self, text, size):
        return sum(self.adv(c) for c in text) * size / self.upm


def fetch_fontsource(pkg: str):
    """Download @fontsource/<pkg> from the npm registry and unpack the latin .woff files."""
    meta = json.loads(http_get(f"https://registry.npmjs.org/@fontsource/{pkg}/latest", timeout=30))
    tarball = http_get(meta["dist"]["tarball"], timeout=60)
    FONT_DIR.mkdir(exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(tarball), mode="r:gz") as tf:
        for m in tf.getmembers():
            name = Path(m.name).name
            if m.isfile() and re.fullmatch(rf"{pkg}-latin-\d+-normal\.woff", name):
                (FONT_DIR / name).write_bytes(tf.extractfile(m).read())


def load_fonts():
    fonts, standins, tried = {}, [], set()
    for key, (pkg, weight, standin) in FONT_SPECS.items():
        p = FONT_DIR / f"{pkg}-latin-{weight}-normal.woff"
        if not p.exists() and pkg not in tried and not OFFLINE:
            tried.add(pkg)
            try:
                fetch_fontsource(pkg)
            except Exception as e:  # noqa: BLE001
                log(f"fontsource {pkg} unavailable ({e.__class__.__name__}: {e})")
        if p.exists():
            fonts[key] = Font(p)
            continue
        for d in STANDIN_DIRS:
            for cand in (standin, STANDIN_LAST[key]):
                q = Path(d) / cand if d else None
                if q and q.exists():
                    fonts[key] = Font(q, standin=True)
                    standins.append(key)
                    break
            if key in fonts:
                break
        if key not in fonts:
            raise SystemExit(f"no font available for {key}")
    if standins:
        log("WARNING: fontsource fonts not found, layout measured with stand-in fonts for " + ", ".join(standins))
    return fonts


FONTS: dict[str, Font] = {}


def tw(fk, text, size):
    return FONTS[fk].width(text, size)


def wrap(fk, text, size, maxw):
    lines, cur = [], ""
    for w in text.split(" "):
        t = f"{cur} {w}" if cur else w
        if cur and tw(fk, t, size) > maxw:
            lines.append(cur)
            cur = w
        else:
            cur = t
    if cur:
        lines.append(cur)
    return lines


def fit(fk, text, size, maxw, minsize=14):
    while size > minsize and tw(fk, text, size) > maxw:
        size -= .5
    return size


_SUBSET_CACHE: dict = {}


def subset_b64(fk, chars) -> str:
    chars = "".join(sorted(set(chars) | {" "}))
    key = (fk, chars)
    if key in _SUBSET_CACHE:
        return _SUBSET_CACHE[key]
    opts = ftsubset.Options()
    opts.layout_features = []
    opts.name_IDs = []
    opts.hinting = False
    opts.glyph_names = False
    opts.notdef_outline = False
    opts.drop_tables += ["DSIG", "GDEF", "GPOS", "GSUB", "kern", "STAT", "MVAR", "HVAR", "avar", "fvar", "gvar"]
    tt = TTFont(str(FONTS[fk].path))
    sub = ftsubset.Subsetter(opts)
    sub.populate(text=chars)
    sub.subset(tt)
    tt.flavor = "woff"
    buf = io.BytesIO()
    tt.save(buf)
    _SUBSET_CACHE[key] = base64.b64encode(buf.getvalue()).decode()
    return _SUBSET_CACHE[key]


# --------------------------------------------------------------------------- icons
ICONS = json.loads((HERE / "icons.json").read_text())


def brand(slug) -> str:
    c = "#" + ICONS[slug]["h"]
    L = lum(c)
    if L > .8:
        return mix(c, "#000000", .55)
    if L > .5:
        return mix(c, "#000000", .36)
    return c


def logo(slug, x, y, size, fill=None, **kw):
    """Draw an icon in a size x size box whose top-left corner is (x, y)."""
    i = ICONS[slug]
    vb = i.get("vb", [24, 24])
    s = size / max(vb)
    ox, oy = (size - vb[0] * s) / 2, (size - vb[1] * s) / 2
    return (f'<path transform="translate({f(x + ox)} {f(y + oy)}) scale({s:.4f})" d="{i["d"]}" fill="{fill or brand(slug)}"'
            + attrs(**kw) + "/>")


# --------------------------------------------------------------------------- card base
BASE_CSS = (
    ".f5{font-family:BG,'Bricolage Grotesque',system-ui,sans-serif;font-weight:500}"
    ".f7{font-family:BG,'Bricolage Grotesque',system-ui,sans-serif;font-weight:700}"
    ".f8{font-family:BG,'Bricolage Grotesque',system-ui,sans-serif;font-weight:800}"
    ".fm{font-family:FM,'Fragment Mono',ui-monospace,Menlo,monospace;font-weight:400}"
    "text{font-kerning:none;font-variant-ligatures:none;text-rendering:geometricPrecision}"
    ".tb{transform-box:fill-box;transform-origin:center}"
    ".rm{display:none}"
    "@media (prefers-reduced-motion:reduce){*{animation:none!important}.mo{display:none}.rm{display:inline}}"
)
STATIC_CSS = "*{animation:none!important}"


class Card:
    def __init__(self, name, w, h, title, bg=BG0, border=BORDER, radius=18):
        self.name, self.w, self.h, self.title = name, w, h, title
        self.bg, self.border, self.radius = bg, border, radius
        self.defs: list[str] = []
        self.css: list[str] = []
        self.body: list[str] = []
        self.used = {k: set() for k in FONT_KEYS}

    def add(self, *x):
        self.body.extend(x)

    def T(self, x, y, text, fk="f5", size=16, fill=TEXT, anchor=None, **kw):
        """Return a <text> element (and register its characters for font subsetting)."""
        self.used[fk].update(text)
        cls = (fk + " " + kw.pop("cls")) if "cls" in kw else fk
        return (f'<text x="{f(x)}" y="{f(y)}" class="{cls}" font-size="{f(size)}" fill="{fill}"'
                + (f' text-anchor="{anchor}"' if anchor else "") + attrs(**kw) + f">{esc(text)}</text>")

    def t(self, *a, **kw):
        s = self.T(*a, **kw)
        self.body.append(s)
        return s

    def motion(self, build):
        """build(animated: bool) -> markup. Animated copy hidden under prefers-reduced-motion,
        where a still copy takes over. STATIC renders only the still copy."""
        if STATIC:
            return build(False)
        return f'<g class="mo">{build(True)}</g><g class="rm">{build(False)}</g>'

    def sample_tag(self, D, key, x=None, y=36):
        if key not in D["sample"]:
            return ""
        label = "SAMPLE DATA"
        wd = tw("fm", label, 13) + 22
        x = self.w - 28 - wd if x is None else x
        return (rect(x, y - 17, wd, 26, 13, fill="none", stroke=BLUSH, stroke_opacity=.55)
                + self.T(x + wd / 2, y, label, "fm", 13, BLUSH, "middle"))

    def svg(self) -> str:
        ff = ""
        for fk in FONT_KEYS:
            if self.used[fk]:
                fam, wt = ("FM", 400) if fk == "fm" else ("BG", FONT_SPECS[fk][1])
                ff += (f"@font-face{{font-family:{fam};font-weight:{wt};"
                       f"src:url(data:font/woff;base64,{subset_b64(fk, self.used[fk])}) format('woff')}}")
        css = ff + BASE_CSS + "".join(self.css) + (STATIC_CSS if STATIC else "")
        w, h = self.w, self.h
        parts = [
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" role="img" aria-label="{esc(self.title)}">',
            f"<title>{esc(self.title)}</title>",
            "<defs>", f'<clipPath id="cc"><rect width="{w}" height="{h}" rx="{self.radius}"/></clipPath>', *self.defs, "</defs>",
            f"<style>{css}</style>",
            f'<rect width="{w}" height="{h}" rx="{self.radius}" fill="{self.bg}"/>',
            '<g clip-path="url(#cc)">', *self.body, "</g>",
            (f'<rect x=".5" y=".5" width="{w - 1}" height="{h - 1}" rx="{self.radius - .5}" fill="none" stroke="{self.border}"/>' if self.border else ""),
            "</svg>",
        ]
        return "".join(parts)


def validate(name, svg):
    minidom.parseString(svg.encode())  # well-formed XML (every & escaped)
    bad = re.findall(r"<script|<foreignObject|\son[a-z]+=|javascript:|@import|<image[^>]+href=\"http", svg)
    ext = re.findall(r'(?<!xmlns)="https?://', svg)
    ext += re.findall(r"url\((?!#|data:)", svg)
    if bad or ext:
        raise SystemExit(f"{name}: sandbox violation {bad + ext}")


# --------------------------------------------------------------------------- data
def utc_today() -> dt.date:
    return dt.datetime.now(dt.timezone.utc).date()


def http_get(url, headers=None, timeout=20, data=None):
    if OFFLINE:
        raise RuntimeError("offline")
    req = urllib.request.Request(url, data=data, headers={"User-Agent": "profile-cards/1.0 (+github)", **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def gql(query):
    if not TOKEN:
        raise RuntimeError("no GITHUB_TOKEN")
    raw = http_get("https://api.github.com/graphql", data=json.dumps({"query": query}).encode(),
                   headers={"Authorization": f"bearer {TOKEN}", "Content-Type": "application/json"}, timeout=40)
    j = json.loads(raw)
    if not j.get("data") or j.get("errors") and not j["data"].get("user"):
        raise RuntimeError(f"graphql: {j.get('errors')}")
    return j["data"]


def fetch_github(login):
    q = ('query{user(login:"%s"){name login createdAt avatarUrl followers{totalCount} pullRequests{totalCount} '
         'issues{totalCount} repositoriesContributedTo(first:1,contributionTypes:[COMMIT,ISSUE,PULL_REQUEST,REPOSITORY]){totalCount} '
         'repositories(ownerAffiliations:OWNER,isFork:false,first:100,orderBy:{field:STARGAZERS,direction:DESC}){totalCount '
         'pageInfo{hasNextPage endCursor} nodes{stargazerCount languages(first:12,orderBy:{field:SIZE,direction:DESC}){edges{size node{name color}}}}}}}' % login)
    u = gql(q)["user"]
    nodes = list(u["repositories"]["nodes"])
    page = u["repositories"]["pageInfo"]
    for _ in range(4):
        if not page["hasNextPage"]:
            break
        q2 = ('query{user(login:"%s"){repositories(ownerAffiliations:OWNER,isFork:false,first:100,after:"%s",orderBy:{field:STARGAZERS,direction:DESC})'
              '{pageInfo{hasNextPage endCursor} nodes{stargazerCount languages(first:12,orderBy:{field:SIZE,direction:DESC}){edges{size node{name color}}}}}}}'
              % (login, page["endCursor"]))
        r = gql(q2)["user"]["repositories"]
        nodes += r["nodes"]
        page = r["pageInfo"]
    created = dt.date.fromisoformat(u["createdAt"][:10])
    today = utc_today()
    parts = []
    for y in range(created.year, today.year + 1):
        to = f"{y}-12-31T23:59:59Z" if y < today.year else dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        parts.append(f'y{y}:contributionsCollection(from:"{y}-01-01T00:00:00Z",to:"{to}"){{totalCommitContributions '
                     f'totalPullRequestReviewContributions contributionCalendar{{totalContributions weeks{{contributionDays{{date contributionCount}}}}}}}}')
    yd = gql('query{user(login:"%s"){%s}}' % (login, " ".join(parts)))["user"]
    days, commits, reviews = {}, 0, 0
    for k, v in yd.items():
        commits += v["totalCommitContributions"]
        reviews += v["totalPullRequestReviewContributions"]
        for wk in v["contributionCalendar"]["weeks"]:
            for d in wk["contributionDays"]:
                days[dt.date.fromisoformat(d["date"])] = d["contributionCount"]
    langs = {}
    for n in nodes:
        for e in n["languages"]["edges"]:
            nm = e["node"]["name"]
            cur = langs.get(nm, [0, e["node"]["color"] or "#888888"])
            cur[0] += e["size"]
            langs[nm] = cur
    return dict(
        name=u["name"] or login, created=created, avatar_url=u["avatarUrl"], followers=u["followers"]["totalCount"],
        stars=sum(n["stargazerCount"] for n in nodes), repos=u["repositories"]["totalCount"],
        contributed=u["repositoriesContributedTo"]["totalCount"], prs=u["pullRequests"]["totalCount"],
        issues=u["issues"]["totalCount"], commits=commits, reviews=reviews, days=days,
        langs=sorted(((k, v[0], v[1]) for k, v in langs.items()), key=lambda t: -t[1]),
    )


def sample_days(created: dt.date, today: dt.date, seed=11):
    rnd = random.Random(seed)
    days, d = {}, created
    while d <= today:
        wd = d.weekday()
        p = .66 if wd < 5 else .3
        burst = 1 + 1.7 * max(0, math.sin(d.toordinal() / 90 * math.pi * 2))
        n = 0
        if rnd.random() < p:
            n = max(1, int(rnd.expovariate(1 / (2.1 * burst))))
        days[d] = min(n, 28)
        d += dt.timedelta(days=1)
    for i in range(23):
        k = today - dt.timedelta(days=i)
        days[k] = max(days.get(k, 0), rnd.randint(1, 8))
    days[today - dt.timedelta(days=27)] = 19
    return days


def fetch_avatar(url):
    raw = http_get(url, timeout=20)
    im = Image.open(io.BytesIO(raw)).convert("RGB")
    s = min(im.size)
    im = im.crop(((im.width - s) // 2, (im.height - s) // 2, (im.width - s) // 2 + s, (im.height - s) // 2 + s))
    return im.resize((240, 240), Image.LANCZOS)


def placeholder_avatar(initials):
    im = Image.new("RGB", (240, 240))
    px = im.load()
    a, b = rgb(TANG), rgb(BLUSH)
    for y in range(240):
        for x in range(240):
            t = (x + y) / 478
            px[x, y] = tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3))
    dr = ImageDraw.Draw(im)
    for r in (110, 82, 54):
        dr.ellipse((120 - r, 120 - r, 120 + r, 120 + r), outline=(255, 255, 255), width=2)
    try:
        from PIL import ImageFont
        ft = ImageFont.truetype(str(FONTS["f8"].path), 104)
        dr.text((120, 124), initials, font=ft, fill=(23, 18, 12), anchor="mm")
    except Exception:  # noqa: BLE001
        dr.rectangle((80, 80, 160, 160), fill=(23, 18, 12))
    return im


def fetch_achievements(login):
    html = http_get(f"https://github.com/{login}?tab=achievements", timeout=25).decode("utf8", "replace")
    chunks = html.split("achievement=")[1:]
    out, seen = [], set()
    for ch in chunks:
        m = re.match(r"([a-z0-9\-]+)", ch)
        if not m or m.group(1) in seen:
            continue
        slug = m.group(1)
        seen.add(slug)
        body = ch[:2500]
        nm = re.search(r'alt="Achievement: ([^"]+)"', body) or re.search(r"<h3[^>]*>\s*([^<]+?)\s*</h3>", body)
        name = nm.group(1).strip() if nm else slug.replace("-", " ").title()
        tier = re.search(r">\s*x(\d+)\s*<", body)
        out.append({"slug": slug, "name": name.replace("&amp;", "&").replace("&#39;", "'"),
                    "tier": int(tier.group(1)) if tier else 1})
    if not out:
        raise RuntimeError("no achievements parsed")
    return out


SAMPLE_ACH = [
    {"slug": "pull-shark", "name": "Pull Shark", "tier": 2}, {"slug": "quickdraw", "name": "Quickdraw", "tier": 1},
    {"slug": "yolo", "name": "YOLO", "tier": 1}, {"slug": "starstruck", "name": "Starstruck", "tier": 1},
    {"slug": "pair-extraordinaire", "name": "Pair Extraordinaire", "tier": 3},
    {"slug": "arctic-code-vault-contributor", "name": "Arctic Code Vault Contributor", "tier": 1},
]


def platform_info(key, cfg):
    """Return dict(main, unit, sub, frac, goal) for one competitive programming site."""
    u = cfg["user"].strip()
    if not u:
        raise RuntimeError("no username")
    if key == "leetcode":
        q = ('query{matchedUser(username:"%s"){submitStats{acSubmissionNum{difficulty count}}} '
             'userContestRanking(username:"%s"){rating attendedContestsCount topPercentage}}' % (u, u))
        j = json.loads(http_get("https://leetcode.com/graphql", data=json.dumps({"query": q}).encode(),
                                headers={"Content-Type": "application/json", "Referer": "https://leetcode.com"}))["data"]
        solved = next(x["count"] for x in j["matchedUser"]["submitStats"]["acSubmissionNum"] if x["difficulty"] == "All")
        cr = j.get("userContestRanking")
        sub = f"Rating {round(cr['rating'])} · top {cr['topPercentage']:.1f}%" if cr else "No contest rating yet"
        return dict(main=solved, unit="solved", sub=sub)
    if key == "codechef":
        h = http_get(f"https://www.codechef.com/users/{u}").decode("utf8", "replace")
        solved = int(re.search(r"Total Problems Solved:\s*(\d+)", h).group(1))
        rt = re.search(r'rating-number[^>]*>\s*(\d+)', h)
        st = re.search(r'rating-star[^>]*>\s*(?:<span>)?\s*(\d)', h)
        sub = (f"{st.group(1)}-star · " if st else "") + (f"Rating {rt.group(1)}" if rt else "Unrated")
        return dict(main=solved, unit="solved", sub=sub)
    if key == "geeksforgeeks":
        h = http_get(f"https://www.geeksforgeeks.org/user/{u}/").decode("utf8", "replace")
        solved = int(re.search(r'"total_problems_solved":\s*(\d+)', h).group(1))
        sc = re.search(r'"score":\s*(\d+)', h)
        return dict(main=solved, unit="solved", sub=f"Coding score {sc.group(1)}" if sc else "Practice profile")
    if key == "hackerrank":
        j = json.loads(http_get(f"https://www.hackerrank.com/rest/hackers/{u}/badges"))["models"]
        stars = sum(int(b.get("stars") or 0) for b in j)
        solved = sum(int(b.get("solved") or 0) for b in j)
        return dict(main=solved, unit="solved", sub=f"{len(j)} badges · {stars} stars")
    raise RuntimeError(key)


SAMPLE_PLAT = {
    "leetcode": dict(main=164, unit="solved", sub="Rating 1520 · top 18%"),
    "codechef": dict(main=118, unit="solved", sub="3-star · Rating 1642"),
    "geeksforgeeks": dict(main=212, unit="solved", sub="Coding score 640"),
    "hackerrank": dict(main=76, unit="solved", sub="7 badges · 21 stars"),
}


def build_streaks(days: dict, today: dt.date):
    """-> (current_len, (start, end), longest_len, (start, end))"""
    if not days:
        return 0, (today, today), 0, (today, today)
    first = min(days)
    best, best_rng, run, start = 0, (today, today), 0, None
    d = first
    while d <= today:
        if days.get(d, 0) > 0:
            if run == 0:
                start = d
            run += 1
            if run > best:
                best, best_rng = run, (start, d)
        else:
            run = 0
        d += dt.timedelta(days=1)
    d = today if days.get(today, 0) > 0 else today - dt.timedelta(days=1)
    cur, end = 0, d
    while days.get(d, 0) > 0:
        cur += 1
        d -= dt.timedelta(days=1)
    cur_rng = (d + dt.timedelta(days=1), end) if cur else (today, today)
    return cur, cur_rng, best, best_rng


def rank_level(commits, prs, issues, reviews, stars, followers):
    """Same weighted-percentile idea as github-readme-stats."""
    def expo(x):
        return 1 - 2 ** -x

    def logn(x):
        return x / (1 + x)
    w = dict(c=2, p=3, i=1, r=1, s=4, f=1)
    score = (w["c"] * expo(commits / 250) + w["p"] * expo(prs / 50) + w["i"] * expo(issues / 25)
             + w["r"] * expo(reviews / 2) + w["s"] * logn(stars / 50) + w["f"] * logn(followers / 10))
    pct = (1 - score / sum(w.values())) * 100
    for lim, lv in [(1, "S"), (12.5, "A+"), (25, "A"), (37.5, "A-"), (50, "B+"), (62.5, "B"), (75, "B-"), (87.5, "C+")]:
        if pct <= lim:
            return lv, pct
    return "C", pct


def load_data():
    login = CONFIG["login"]
    today = utc_today()
    D = {"login": login, "today": today, "sample": set()}
    try:
        gh = fetch_github(login)
        D.update(gh)
        log("GitHub GraphQL ok")
    except Exception as e:  # noqa: BLE001
        log(f"GitHub data unavailable -> sample data ({e})")
        D["sample"].update({"profile", "calendar", "langs"})
        created = dt.date(today.year - 4, 6, 12)
        D.update(name=CONFIG["name"], created=created, avatar_url=None, followers=18, stars=12, repos=14,
                 contributed=6, prs=23, issues=5, commits=640, reviews=3, days=sample_days(created, today),
                 langs=[("Python", 524, "#FF8A3D"), ("JavaScript", 211, "#FFD45C"), ("HTML", 128, "#8FD694"),
                        ("CSS", 82, "#FF9EB1"), ("Java", 35, "#C96A2B"), ("Shell", 20, "#4C7A38")])
    D["name"] = CONFIG["name"] or D["name"]
    # avatar
    try:
        if D["avatar_url"] is None:
            raise RuntimeError("no url")
        D["avatar"] = fetch_avatar(f"https://avatars.githubusercontent.com/{login}?s=240")
    except Exception as e:  # noqa: BLE001
        log(f"avatar unavailable -> placeholder ({e})")
        D["sample"].add("avatar")
        D["avatar"] = placeholder_avatar("".join(w[0] for w in CONFIG["name"].split()[:2]).upper())
    # achievements
    try:
        D["achievements"] = fetch_achievements(login)
    except Exception as e:  # noqa: BLE001
        log(f"achievements unavailable -> sample ({e})")
        D["sample"].add("achievements")
        D["achievements"] = SAMPLE_ACH
    # competitive programming
    D["plat"] = {}
    for key, cfg in CONFIG["platforms"].items():
        try:
            D["plat"][key] = platform_info(key, cfg)
        except Exception as e:  # noqa: BLE001
            log(f"{key} unavailable -> sample ({e})")
            D["sample"].add("plat")
            D["plat"][key] = dict(SAMPLE_PLAT[key])
        D["plat"][key]["frac"] = min(1.0, D["plat"][key]["main"] / max(1, cfg["goal"]))
        D["plat"][key]["goal"] = cfg["goal"]
    # derived
    days = D["days"]
    D["total"] = sum(days.values())
    D["cur"], D["cur_rng"], D["best"], D["best_rng"] = build_streaks(days, today)
    D["years"] = (today - D["created"]).days / 365.25
    last = sorted(days)[-365:]
    D["year_total"] = sum(days[k] for k in last)
    D["rank"], D["rank_pct"] = rank_level(D["commits"], D["prs"], D["issues"], D["reviews"], D["stars"], D["followers"])
    return D


def calendar_grid(D, weeks=53):
    """Return list of columns; each column is a list of 7 entries (date, count) or None (Sun..Sat)."""
    today = D["today"]
    start = today - dt.timedelta(days=(today.weekday() + 1) % 7) - dt.timedelta(weeks=weeks - 1)
    cols = []
    for w in range(weeks):
        col = []
        for d in range(7):
            day = start + dt.timedelta(weeks=w, days=d)
            col.append((day, D["days"].get(day, 0)) if day <= today else None)
        cols.append(col)
    return cols


def heat_thresholds(counts):
    nz = sorted(c for c in counts if c > 0)
    if not nz:
        return [1, 2, 3, 4]
    q = lambda p: nz[min(len(nz) - 1, int(p * len(nz)))]  # noqa: E731
    return [q(.25), q(.5), q(.75), q(.92)]


def heat_level(c, th):
    return 0 if c <= 0 else 1 + sum(c > t for t in th)


# =========================================================================== cards
def jpeg_b64(im, size, q=82):
    buf = io.BytesIO()
    im.resize((size, size), Image.LANCZOS).save(buf, "JPEG", quality=q, optimize=True)
    return base64.b64encode(buf.getvalue()).decode()


def mosaic(D, n=24):
    small = D["avatar"].resize((n, n), Image.BOX)
    px = small.load()
    return [(gx, gy, hx(*px[gx, gy])) for gy in range(n) for gx in range(n)
            if math.hypot(gx + .5 - n / 2, gy + .5 - n / 2) <= n / 2]


def weekly_totals(D, n=52):
    today = D["today"]
    out = []
    for i in range(n):
        end = today - dt.timedelta(days=7 * (n - 1 - i))
        out.append(sum(D["days"].get(end - dt.timedelta(days=k), 0) for k in range(7)))
    return out


ICON_STROKE = dict(fill="none", stroke_width=2.2, stroke_linecap="round", stroke_linejoin="round")


def mini_icon(kind, x, y, color, delay=0.0):
    """Small hand-drawn 22px icons that draw themselves in."""
    P = {
        "pin": ["M11 20.5C11 20.5 3.8 14.3 3.8 9.2a7.2 7.2 0 0 1 14.4 0C18.2 14.3 11 20.5 11 20.5Z", "M11 11.8a2.7 2.7 0 1 0 0-5.4a2.7 2.7 0 0 0 0 5.4Z"],
        "cap": ["M11 3.5 20.5 8.2 11 12.9 1.5 8.2Z", "M5.2 10.8v4.4c0 1.9 11.6 1.9 11.6 0v-4.4", "M20.5 8.2v5.6"],
        "book": ["M2 4.6c3-1 6-.8 9 .9 3-1.7 6-1.9 9-.9v12.8c-3-1-6-.8-9 .9-3-1.7-6-1.9-9-.9Z", "M11 5.5v12.8"],
    }[kind]
    body = "".join(path(d, pathLength=1, cls="dw", style=f"animation-delay:{delay:.2f}s", stroke=color, **ICON_STROKE) for d in P)
    return f'<g transform="translate({f(x)} {f(y)})">{body}</g>'


def card_header(D):
    W, H = 1280, 490
    c = Card("header", W, H, f"{D['name']} — GitHub profile header")
    cx, cy, R = 250, H / 2, 96
    rnd = random.Random(5)
    x0 = 520

    # ---- defs
    c.defs += [
        lin_grad("rg", [(0, TANG), (.33, BUTTER), (.66, SAGE), (1, TANG)], cx - 112, cy - 112, cx + 112, cy + 112, user=True),
        f'<clipPath id="av"><circle cx="{cx}" cy="{cy}" r="{R}"/></clipPath>',
        lin_grad("sw", [(0, "#FFFFFF", 0), (.5, "#FFFFFF", .42), (1, "#FFFFFF", 0)], 0, 0, 1, 0),
        rad_grad("avg", [(0, "#FFFFFF", .0), (.82, "#FFFFFF", 0), (1, "#FFFFFF", .16)]),
    ]

    # ---- css
    c.css += [
        ".tl{transform-box:fill-box;transform-origin:center;opacity:0;animation:tile 14s infinite}",
        kf("tile", [
            (0, "transform:translate(var(--dx),var(--dy)) rotate(var(--r)) scale(.3);opacity:0", "cubic-bezier(.16,.84,.3,1)"),
            (21.4, "transform:none;opacity:1"), (35.7, "transform:none;opacity:1"), (38.6, "transform:none;opacity:0"),
            (67, "transform:none;opacity:0"), (70, "transform:none;opacity:1"), (77, "transform:none;opacity:1", "cubic-bezier(.5,0,.9,.4)"),
            (92.9, "transform:translate(var(--dx),var(--dy)) rotate(var(--r)) scale(.3);opacity:0"),
            (100, "transform:translate(var(--dx),var(--dy)) rotate(var(--r)) scale(.3);opacity:0")]),
        ".ph{animation:ph 14s infinite}",
        kf("ph", [("0%,28.6%", "opacity:0"), ("35.7%,70%", "opacity:1"), ("77%,100%", "opacity:0")]),
        ".swp{opacity:0;animation:swp 14s linear infinite}",
        kf("swp", [("0%,36%", "opacity:0;transform:translateX(0)"), (37, "opacity:1;transform:translateX(0)"),
                   (46, f"opacity:1;transform:translateX({2 * R + 120}px)"), ("47%,100%", f"opacity:0;transform:translateX({2 * R + 120}px)")]),
        ".hb{stroke-dasharray:var(--l);animation:hbg 1.5s cubic-bezier(.2,.8,.2,1) both,hbw 5s ease-in-out infinite;"
        "animation-delay:calc(var(--i)*.035s),calc(var(--i)*-.09s)}",
        kf("hbg", [(0, "stroke-dashoffset:var(--l)"), (100, "stroke-dashoffset:0")]),
        kf("hbw", [("0%,100%", "opacity:.62"), (50, "opacity:1")]),
        ".fu{animation:fu .9s cubic-bezier(.2,.8,.2,1) both}",
        kf("fu", [(0, "opacity:0;transform:translateY(14px)"), (100, "opacity:1;transform:none")]),
        ".dw{stroke-dasharray:1;animation:dw 1.6s ease-out both}",
        kf("dw", [(0, "stroke-dashoffset:1"), (100, "stroke-dashoffset:0")]),
        ".pls{transform-box:fill-box;transform-origin:center;animation:pls 2.4s ease-out infinite}",
        kf("pls", [(0, "transform:scale(1);opacity:.7"), (100, "transform:scale(2.6);opacity:0")]),
        ".bob{animation:bob 4s ease-in-out infinite}",
        kf("bob", [("0%,100%", "transform:translateY(0)"), (50, "transform:translateY(-5px)")]),
        kf("blink", [("0%,50%", "opacity:1"), ("50.01%,100%", "opacity:0")]),
    ]

    # ---- avatar: halo of weekly contribution bars (back layer)
    wk = weekly_totals(D)
    mx = max(wk) or 1
    th = heat_thresholds(wk)
    bars = []
    for i, v in enumerate(wk):
        a = -math.pi / 2 + i * 2 * math.pi / len(wk)
        ln = 5 + 31 * (v / mx) ** .8
        r0 = 124
        col = HEAT[heat_level(v, th)] if v > 0 else "#2A2D33"
        bars.append(line(cx + r0 * math.cos(a), cy + r0 * math.sin(a), cx + (r0 + ln) * math.cos(a), cy + (r0 + ln) * math.sin(a),
                         cls="hb", stroke=col, stroke_width=5.6, stroke_linecap="round", style=f"--l:{ln:.1f};--i:{i}"))
    c.add(g(bars))
    c.add(circle(cx, cy, 178, fill="none", stroke=BORDER, stroke_width=1.6, stroke_dasharray="2 9", stroke_linecap="round"))

    # ---- avatar: spinning ring, tiles, photo, sweep
    def ring(anim):
        a = (f'<animateTransform attributeName="transform" type="rotate" from="0 {cx} {cy}" to="360 {cx} {cy}" dur="9s" repeatCount="indefinite"/>' if anim else "")
        return f'<g>{circle(cx, cy, R + 9, fill="none", stroke="url(#rg)", stroke_width=6)}{a}</g>'
    c.add(c.motion(ring))
    c.add(circle(cx, cy, R, fill=PANEL))
    tiles = []
    for gx, gy, col in mosaic(D):
        ang = rnd.uniform(0, 2 * math.pi)
        dist = rnd.uniform(150, 330)
        tiles.append(rect(cx - R + gx * 8, cy - R + gy * 8, 8.35, 8.35, 1.6, fill=col,
                          cls="tl", style=f"--dx:{dist * math.cos(ang):.0f}px;--dy:{dist * math.sin(ang):.0f}px;--r:{rnd.uniform(-300, 300):.0f}deg;animation-delay:{rnd.uniform(0, 1.0):.2f}s"))
    c.add(g(tiles))
    c.add(f'<g clip-path="url(#av)"><image class="ph" href="data:image/jpeg;base64,{jpeg_b64(D["avatar"], 240)}" x="{cx - R}" y="{cy - R}" width="{2 * R}" height="{2 * R}" preserveAspectRatio="xMidYMid slice"/>'
          f'{circle(cx, cy, R, fill="url(#avg)")}'
          f'<g transform="rotate(14 {cx} {cy})"><rect class="swp" x="{cx - R - 100}" y="{cy - R - 40}" width="64" height="{2 * R + 80}" fill="url(#sw)"/></g></g>')

    # ---- orbiting logos
    orbit = CONFIG["orbit"]

    def orb(anim):
        r_, dur, out = 178, 64, []
        for i, slug in enumerate(orbit):
            frac = i / len(orbit)
            chip = circle(0, 0, 22, fill=TEXT) + circle(0, 0, 21.5, fill="none", stroke="#000000", stroke_opacity=.14) + logo(slug, -12.5, -12.5, 25)
            if anim:
                d = f"M{cx + r_},{cy} A{r_},{r_} 0 1 1 {cx - r_},{cy} A{r_},{r_} 0 1 1 {cx + r_},{cy}"
                out.append(f'<g>{chip}<animateMotion dur="{dur}s" begin="{-frac * dur:.2f}s" repeatCount="indefinite" path="{d}"/></g>')
            else:
                a = 2 * math.pi * frac
                out.append(f'<g transform="translate({cx + r_ * math.cos(a):.1f} {cy + r_ * math.sin(a):.1f})">{chip}</g>')
        return "".join(out)
    c.add(c.motion(orb))

    # ---- status bubble
    sx, sy = cx + 105 * math.cos(math.pi / 4), cy + 105 * math.sin(math.pi / 4)
    sw_ = tw("f7", CONFIG["status"], 16) + 46
    c.add(f'<g class="bob">{rect(sx + 14, sy - 18, sw_, 36, 18, fill=PANEL, stroke=BORDER)}'
          f'{circle(sx + 34, sy, 5.5, fill=SAGE)}{circle(sx + 34, sy, 5.5, fill=SAGE, cls="pls")}'
          f'{c.T(sx + 48, sy + 5.5, CONFIG["status"], "f7", 16, TEXT)}'
          f'{circle(sx, sy, 10, fill=SAGE, stroke=BG0, stroke_width=4)}</g>')

    # ---- right side
    fu = lambda i: f"animation-delay:{.15 + i * .12:.2f}s"  # noqa: E731
    w1 = tw("fm", "~/github ", 22)
    w2 = tw("fm", "$ ", 22)
    c.add(g(c.T(x0, 76, "~/github", "fm", 22, SAGE) + c.T(x0 + w1, 76, "$", "fm", 22, TANG) + c.T(x0 + w1 + w2, 76, "whoami", "fm", 22, TEXT),
            cls="fu", style=fu(0)))
    nsz = fit("f8", D["name"], 70, W - 50 - x0, 40)
    c.add(g(c.T(x0 - 3, 160, D["name"], "f8", nsz, TEXT), cls="fu", style=fu(1)))

    # typewriter
    roles, T_, ty, tsz = CONFIG["roles"], 4.6, 224, 28
    L = T_ * len(roles)
    ws = [tw("fm", r, tsz) for r in roles]
    pc = lambda t: t / L * 100  # noqa: E731
    stops = []
    for i, r in enumerate(roles):
        s, n, w_ = i * T_, len(r), ws[i]
        stops += [(pc(s), "transform:translateX(0px)", f"steps({n},end)"), (pc(s + 1.7), f"transform:translateX({w_:.1f}px)", "linear"),
                  (pc(s + 3.0), f"transform:translateX({w_:.1f}px)", f"steps({n},end)"), (pc(s + 3.9), "transform:translateX(0px)", "linear")]
    stops.append((100, "transform:translateX(0px)"))
    c.css += [kf("twx", stops), f".tcv,.tcr{{transform:translateX({ws[0]:.1f}px)}}",
              f".tcv{{animation:twx {L}s infinite}}", f".tcr{{animation:twx {L}s infinite,blink 1s infinite}}"]
    rt = []
    for i, r in enumerate(roles):
        p0, p1 = pc(i * T_), pc((i + 1) * T_)
        st = ([("0%", "opacity:1")] if i == 0 else [(f"0%,{p0 - .01:.2f}%", "opacity:0"), (f"{p0:.2f}%,{p1 - .01:.2f}%", "opacity:1")])
        if i == 0:
            st.append((f"{p1 - .01:.2f}%", "opacity:1"))
        if p1 < 100:
            st.append((f"{p1:.2f}%,100%", "opacity:0"))
        c.css += [kf(f"ro{i}", st), f".ro{i}{{opacity:{1 if i == 0 else 0};animation:ro{i} {L}s infinite}}"]
        rt.append(c.T(x0, ty, r, "fm", tsz, BUTTER if i % 2 == 0 else TEXT, cls=f"ro{i}"))
    c.add(g("".join(rt) + rect(x0 - 3, ty - tsz, max(ws) + 90, tsz * 1.45, fill=BG0, cls="tcv")
            + rect(x0, ty - tsz + 3, tsz * .6, tsz * .95, 2, fill=TANG, cls="tcr"), cls="fu", style=fu(2)))

    rows = [("pin", CONFIG["location"], None), ("cap", CONFIG["college"], CONFIG["college_years"]),
            ("book", "Learning · " + CONFIG["learning"], None)]
    for i, (ic, txt, extra) in enumerate(rows):
        y = 288 + i * 40
        full = txt + (f"   {extra}" if extra else "")
        sz = fit("f5", full, 22, W - 44 - (x0 + 40), 17)
        body = mini_icon(ic, x0, y - 18, [TANG, BUTTER, SAGE][i], .3 + i * .25) + c.T(x0 + 40, y, txt, "f5", sz, TEXT)
        if extra:
            body += c.T(x0 + 40 + tw("f5", txt + "   ", sz), y, extra, "fm", sz * .86, MUTED)
        c.add(g(body, cls="fu", style=fu(3 + i)))

    stats = [(D["followers"], "FOLLOWERS", TANG), (D["stars"], "STARS", BUTTER), (D["repos"], "REPOS", SAGE),
             (D["year_total"], "CONTRIBUTIONS / YR", BLUSH)]
    colw = (W - 44 - x0) / 4
    for i, (v, lb, col) in enumerate(stats):
        x = x0 + i * colw
        if i:
            c.add(line(x - 14, 396, x - 14, 462, stroke=BORDER, stroke_width=1.5))
        c.add(g(c.T(x, 432, fmt_num(v), "f8", 46, col) + c.T(x, 460, lb, "fm", 15, MUTED), cls="fu", style=fu(6 + i * .5)))
    c.add(c.sample_tag(D, "profile") if "profile" in D["sample"] else c.sample_tag(D, "avatar"))
    return c


# --------------------------------------------------------------------------- about (chat)
def bubble_path(x, y, w, h, r=22, sm=6, tail="bl"):
    rbl = sm if tail == "bl" else r
    rbr = sm if tail == "br" else r
    return (f"M{f(x + r)},{f(y)}H{f(x + w - r)}A{r},{r} 0 0 1 {f(x + w)},{f(y + r)}V{f(y + h - rbr)}A{rbr},{rbr} 0 0 1 {f(x + w - rbr)},{f(y + h)}"
            f"H{f(x + rbl)}A{rbl},{rbl} 0 0 1 {f(x)},{f(y + h - rbl)}V{f(y + r)}A{r},{r} 0 0 1 {f(x + r)},{f(y)}Z")


def card_about(D):
    W = 1280
    fs, lh, px_, py_, gap = 22, 30, 24, 12, 14
    msgs = []
    for q, a in CONFIG["chat"]:
        msgs.append(("q", q))
        msgs.append(("a", a))
    y = 118
    lay = []
    for kind, text in msgs:
        lines = wrap("f5", text, fs, 830 - 2 * px_)
        bw = max(tw("f5", ln, fs) for ln in lines) + 2 * px_
        bh = len(lines) * lh + 2 * py_
        x = 44 if kind == "q" else W - 44 - bw
        lay.append((kind, lines, x, y, bw, bh))
        y += bh + gap
    H = int(y + 14)
    c = Card("about", W, H, "About — chat with " + D["name"])
    LOOP, T0, STEP, TYPE = 22, .5, 2.4, .95
    p = lambda t: t / LOOP * 100  # noqa: E731
    c.defs.append(f'<clipPath id="ma"><circle cx="70" cy="48" r="28"/></clipPath>')
    c.css += [
        ".dt{transform-box:fill-box;transform-origin:center;animation:dtb .9s ease-in-out infinite}",
        kf("dtb", [("0%,60%,100%", "transform:translateY(0)"), (30, "transform:translateY(-7px)")]),
        ".pls{transform-box:fill-box;transform-origin:center;animation:pls 2.4s ease-out infinite}",
        kf("pls", [(0, "transform:scale(1);opacity:.7"), (100, "transform:scale(2.6);opacity:0")]),
        ".ind{opacity:0}", ".bb{transform-box:fill-box}",
    ]
    # header
    c.add(f'<g clip-path="url(#ma)"><image href="data:image/jpeg;base64,{jpeg_b64(D["avatar"], 64, 86)}" x="42" y="20" width="56" height="56"/></g>',
          circle(70, 48, 28.5, fill="none", stroke=BORDER),
          circle(92, 70, 8, fill=SAGE, stroke=BG0, stroke_width=3.5), circle(92, 70, 8, fill=SAGE, cls="pls"),
          c.T(118, 44, D["name"], "f8", 26, TEXT), c.T(118, 72, "online · usually replies in a commit", "fm", 16, SAGE),
          line(0, 96, W, 96, stroke=BORDER, stroke_width=1.5))
    # fixed-size tick marks on the right of header
    c.add(c.T(W - 44, 56, "today", "fm", 15, MUTED, "end"))
    for k, (kind, lines, x, y_, bw, bh) in enumerate(lay):
        s = T0 + k * STEP
        a, mid = s + TYPE, s + TYPE + .45
        org = "0% 100%" if kind == "q" else "100% 100%"
        c.css += [
            kf(f"b{k}", [(0, "opacity:0;transform:translateY(14px) scale(.9)"),
                         (p(a), "opacity:0;transform:translateY(14px) scale(.9)", "cubic-bezier(.2,1.25,.4,1)"),
                         (p(mid), "opacity:1;transform:none"), (p(20.7), "opacity:1;transform:none"),
                         (p(21.5), "opacity:0;transform:none"), (100, "opacity:0;transform:none")]),
            f".b{k}{{animation:b{k} {LOOP}s infinite;transform-origin:{org}}}",
            kf(f"i{k}", [(0, "opacity:0"), (p(s), "opacity:0"), (p(s + .12), "opacity:1"), (p(a - .05), "opacity:1"),
                         (p(a + .08), "opacity:0"), (100, "opacity:0")]),
            f".i{k}{{animation:i{k} {LOOP}s infinite}}",
        ]
        fill, tcol = (PANEL, TEXT) if kind == "q" else (TANG, INK)
        stroke = BORDER if kind == "q" else "none"
        tail = "bl" if kind == "q" else "br"
        txt = "".join(c.T(x + px_, y_ + py_ + (j + 1) * lh - 8, ln, "f5", fs, tcol) for j, ln in enumerate(lines))
        c.add(f'<g class="bb b{k}">{path(bubble_path(x, y_, bw, bh, tail=tail), fill=fill, stroke=stroke)}{txt}</g>')
        iw, ih = 78, 44
        ix = x if kind == "q" else x + bw - iw
        dots = "".join(circle(ix + 25 + j * 14, y_ + ih / 2, 4.6, fill=MUTED if kind == "q" else INK, cls="dt", style=f"animation-delay:{j * .14:.2f}s") for j in range(3))
        c.add(f'<g class="ind i{k}">{path(bubble_path(ix, y_, iw, ih, 22, 6, tail), fill=fill, stroke=stroke)}{dots}</g>')
    return c


# --------------------------------------------------------------------------- tech stack (3D rings)
def card_stack(D):
    W, H = 1280, 450
    c = Card("stack", W, H, "Tech stack — 36 tools on three spinning rings")
    cy, Rr, flat, N, dur = 276, 160, .55, 40, 46
    centers = [213, 640, 1067]
    rolls = [-9, 0, 9]
    dirs = [1, -1, 1]
    c.defs += [
        rad_grad("bg", [(0, "#FFFFFF"), (.5, "#EFE8DD"), (1, "#B7AD9E")], .36, .3, .85),
        lin_grad("brim", [(0, "#FFFFFF", .7), (.5, "#FFFFFF", 0), (1, "#3C3228", .5)], 0, 0, 0, 1),
        rad_grad("bhl", [(0, "#FFFFFF", .95), (1, "#FFFFFF", 0)]),
        rad_grad("bsh", [(0, "#000000", .5), (1, "#000000", 0)]),
    ]
    allslugs = [s for _, _, ss in CONFIG["rings"] for s in ss]
    for slug in allslugs:
        r = 28
        c.defs.append(g(ellipse(0, r + 7, r * .8, 6, fill="url(#bsh)") + circle(0, 0, r, fill="url(#bg)")
                        + circle(0, 0, r - 1, fill="none", stroke="url(#brim)", stroke_width=2)
                        + logo(slug, -r * .47, -r * .47, r * .94)
                        + ellipse(-9, -14, 11.5, 6.5, fill="url(#bhl)", transform="rotate(-28 -9 -14)"), id=f"ball-{slug}"))
    c.add(c.T(44, 62, "Tech Stack", "f8", 34, TEXT), c.T(44, 90, "36 tools · 3 rings · always spinning", "fm", 16, MUTED))

    def proj(k, th):
        x, y = Rr * math.cos(th), Rr * math.sin(th) * flat
        b = math.radians(rolls[k])
        xr, yr = x * math.cos(b) - y * math.sin(b), x * math.sin(b) + y * math.cos(b)
        d = math.sin(th)
        return centers[k] + xr, cy + yr, .9 + .25 * d, .5 + .5 * (d + 1) / 2

    back, front, still_back, still_front = [], [], [], []
    for k, (title, col, slugs) in enumerate(CONFIG["rings"]):
        cxk, b = centers[k], rolls[k]
        c.defs += [f'<clipPath id="cb{k}"><rect x="{cxk - 320}" y="{cy - 260}" width="640" height="260" transform="rotate({b} {cxk} {cy})"/></clipPath>',
                   f'<clipPath id="cf{k}"><rect x="{cxk - 320}" y="{cy}" width="640" height="260" transform="rotate({b} {cxk} {cy})"/></clipPath>']
        c.defs.append(rad_grad(f"gl{k}", [(0, col, .16), (1, col, 0)]))
        ring_el = lambda sw_, op: ellipse(cxk, cy, Rr, Rr * flat, fill="none", stroke=col, stroke_width=sw_, stroke_opacity=op, transform=f"rotate({b} {cxk} {cy})")  # noqa: E731
        glow = ellipse(cxk, cy + 8, Rr + 52, Rr * flat + 46, fill=f"url(#gl{k})", transform=f"rotate({b} {cxk} {cy})")
        c.add(glow)
        c.add(c.T(cxk, 128, title, "fm", 16, col, "middle"), circle(cxk - tw("fm", title, 16) / 2 - 14, 123, 4, fill=col))
        bk = f'<g clip-path="url(#cb{k})">{ring_el(2, .22)}</g>'
        fr = f'<g clip-path="url(#cf{k})">{ring_el(2.4, .6)}</g>'
        # animated items (defined once, used in both clipped layers)
        n = len(slugs)
        if not STATIC:
            tr = ";".join(f"{proj(k, dirs[k] * 2 * math.pi * j / N)[0]:.1f} {proj(k, dirs[k] * 2 * math.pi * j / N)[1]:.1f}" for j in range(N + 1))
            sc = ";".join(f"{proj(k, dirs[k] * 2 * math.pi * j / N)[2]:.3f}" for j in range(N + 1))
            op = ";".join(f"{proj(k, dirs[k] * 2 * math.pi * j / N)[3]:.2f}" for j in range(N + 1))
            for i, slug in enumerate(slugs):
                begin = f"{-i / n * dur:.2f}s"
                common = f'dur="{dur}s" begin="{begin}" repeatCount="indefinite"'
                c.defs.append(f'<g id="it{k}-{i}"><use href="#ball-{slug}"/>'
                              f'<animateTransform attributeName="transform" type="translate" values="{tr}" {common}/>'
                              f'<animateTransform attributeName="transform" type="scale" additive="sum" values="{sc}" {common}/>'
                              f'<animate attributeName="opacity" values="{op}" {common}/></g>')
            uses = "".join(f'<use href="#it{k}-{i}"/>' for i in range(n))
            back.append(bk + f'<g clip-path="url(#cb{k})">{uses}</g>')
            front.append(fr + f'<g clip-path="url(#cf{k})">{uses}</g>')
        # still items
        sb, sf = [], []
        for i, slug in enumerate(slugs):
            x, y, s_, o_ = proj(k, dirs[k] * 2 * math.pi * (i / n))
            sb.append(f'<use href="#ball-{slug}" transform="translate({x:.1f} {y:.1f}) scale({s_:.3f})" opacity="{o_:.2f}"/>')
        still_back.append(bk + f'<g clip-path="url(#cb{k})">{"".join(sb)}</g>')
        still_front.append(fr + f'<g clip-path="url(#cf{k})">{"".join(sb)}</g>')
    if STATIC:
        c.add("".join(still_back), "".join(still_front))
    else:
        c.add(f'<g class="mo">{"".join(back)}{"".join(front)}</g><g class="rm">{"".join(still_back)}{"".join(still_front)}</g>')
    return c


# --------------------------------------------------------------------------- stats (iso bars + coin)
C30, S30 = math.cos(math.pi / 6), .5


def card_stats(D):
    W, H = 630, 440
    c = Card("stats", W, H, f"GitHub stats — {D['commits']} commits, {D['stars']} stars, rank {D['rank']}")
    bw, step, ox, oy, REF = 30, 64, 82, 362, 10000
    P = lambda x, y, z=0: (ox + (x - y) * C30, oy + (x + y) * S30 - z)  # noqa: E731
    items = [("COMMITS", D["commits"], TANG), ("PRS", D["prs"], BUTTER), ("ISSUES", D["issues"], SAGE),
             ("STARS", D["stars"], BLUSH), ("REPOS", D["repos"], TANG), ("CONTRIB", D["contributed"], BUTTER)]
    c.css += [
        ".gr{transform-box:fill-box;transform-origin:50% 100%;animation:gr 10s infinite}",
        kf("gr", [(0, "transform:scaleY(0)", "cubic-bezier(.2,.9,.25,1.04)"), (15, "transform:scaleY(1)"), (88, "transform:scaleY(1)", "ease-in"),
                  (96, "transform:scaleY(0)"), (100, "transform:scaleY(0)")]),
        ".rs{animation:rs 10s infinite}",
        kf("rs", [(0, "transform:translateY(var(--h))", "cubic-bezier(.2,.9,.25,1.04)"), (15, "transform:translateY(0)"),
                  (88, "transform:translateY(0)", "ease-in"), (96, "transform:translateY(var(--h))"), (100, "transform:translateY(var(--h))")]),
        ".pp{transform-box:fill-box;transform-origin:50% 100%;animation:pp 10s infinite}",
        kf("pp", [("0%,12%", "opacity:0;transform:translateY(10px) scale(.5)", "cubic-bezier(.2,1.5,.4,1)"), (19, "opacity:1;transform:none"),
                  (88, "opacity:1;transform:none"), ("94%,100%", "opacity:0;transform:translateY(10px) scale(.5)")]),
        ".cf{animation:cf 12s infinite}.cb{transform:scaleX(0);animation:cb 12s infinite}.ce{transform:scaleX(0);animation:ce 12s infinite}",
        kf("cf", [("0%,41.67%", "transform:scaleX(1)", "ease-in"), ("45.83%,95.83%", "transform:scaleX(0)", "ease-out"), (100, "transform:scaleX(1)")]),
        kf("cb", [("0%,45.83%", "transform:scaleX(0)", "ease-out"), ("50%,91.67%", "transform:scaleX(1)", "ease-in"), ("95.83%,100%", "transform:scaleX(0)")]),
        kf("ce", [("0%,41.67%", "transform:scaleX(0)", "ease-out"), (45.83, "transform:scaleX(1)", "ease-in"), ("50%,91.67%", "transform:scaleX(0)", "ease-out"),
                  (95.83, "transform:scaleX(1)", "ease-in"), (100, "transform:scaleX(0)")]),
        ".bobc{animation:bobc 5s ease-in-out infinite}",
        kf("bobc", [("0%,100%", "transform:translateY(0)"), (50, "transform:translateY(-5px)")]),
        ".csw{opacity:0;animation:csw 6s linear infinite}",
        kf("csw", [("0%,55%", "opacity:1;transform:translateX(-120px)"), (80, "opacity:1;transform:translateX(120px)"), ("100%", "opacity:1;transform:translateX(120px)")]),
    ]
    c.add(c.T(36, 56, "GitHub Stats", "f8", 32, TEXT), c.T(36, 82, "log-scaled · all time", "fm", 15, MUTED), c.sample_tag(D, "profile"))
    # floor
    x0, x1, y0, y1 = -30, bw + 30, -5 * step - 30, bw + 30
    cor = [P(x0, y0), P(x1, y0), P(x1, y1), P(x0, y1)]
    th = 12
    c.add(poly([cor[3], cor[2], (cor[2][0], cor[2][1] + th), (cor[3][0], cor[3][1] + th)], fill="#101113", stroke=BORDER),
          poly([cor[2], cor[1], (cor[1][0], cor[1][1] + th), (cor[2][0], cor[2][1] + th)], fill="#0C0D0F", stroke=BORDER),
          poly(cor, fill=PANEL, stroke=BORDER))
    gl = []
    for k in range(0, 10):
        xx = x0 + k * (x1 - x0) / 9
        gl.append(line(*P(xx, y0), *P(xx, y1), stroke=BORDER, stroke_opacity=.7))
    for k in range(0, 12):
        yy = y0 + k * (y1 - y0) / 11
        gl.append(line(*P(x0, yy), *P(x1, yy), stroke=BORDER, stroke_opacity=.7))
    c.add(g(gl))
    # bars, far to near
    bars, pops, labels = [], [], []
    for i in reversed(range(len(items))):
        name, v, col = items[i]
        h = 14 + 150 * min(1, math.log10(1 + v) / math.log10(1 + REF))
        x, y = 0, -i * step
        top, left, right = col, shade(col, .74), shade(col, .52)
        A, B, Cc, Dd = P(x, y, h), P(x + bw, y, h), P(x + bw, y + bw, h), P(x, y + bw, h)
        D0, C0, B0 = P(x, y + bw), P(x + bw, y + bw), P(x + bw, y)
        dly = f"animation-delay:{i * .12:.2f}s"
        wd = bw * C30
        sk = bw * S30 / wd
        lf = (f'<g transform="matrix(1 {sk:.4f} 0 1 {D0[0]:.2f} {D0[1]:.2f})">{rect(0, -h, wd, h, fill=left, cls="gr", style=dly)}</g>')
        rt = (f'<g transform="matrix(1 {-sk:.4f} 0 1 {C0[0]:.2f} {C0[1]:.2f})">{rect(0, -h, wd, h, fill=right, cls="gr", style=dly)}</g>')
        tp = f'<g class="rs" style="--h:{h:.1f}px;{dly}">{poly([A, B, Cc, Dd], fill=top)}{poly([A, B, Cc, Dd], fill="none", stroke="#FFFFFF", stroke_opacity=.25)}</g>'
        bars.append(lf + rt + tp)
        cxp, cyp = (A[0] + Cc[0]) / 2, (A[1] + Cc[1]) / 2
        pops.append(f'<g class="pp" style="animation-delay:{i * .12:.2f}s">'
                    + c.T(cxp, cyp - 12, fmt_num(v), "f8", 21, TEXT, "middle", stroke=BG0, stroke_width=5, paint_order="stroke", stroke_linejoin="round") + "</g>")
        labels.append(c.T(C0[0], C0[1] + 24, name, "fm", 14, MUTED, "middle"))
    c.add(g(bars), g(pops), g(labels))
    # coin
    R, ccx, ccy = 62, 520, 188
    rk = D["rank"]
    c.defs += [rad_grad("cg", [(0, "#FFF4C2"), (.5, "#FFD45C"), (1, "#C98A1B")], .35, .3, .9),
               lin_grad("cr", [(0, "#FFEFA8"), (1, "#9C6510")], 0, 0, 1, 1),
               lin_grad("ce", [(0, "#8A5A0C"), (.5, "#E7B33A"), (1, "#8A5A0C")], 0, 0, 1, 0),
               lin_grad("csw", [(0, "#FFFFFF", 0), (.5, "#FFFFFF", .6), (1, "#FFFFFF", 0)], 0, 0, 1, 0),
               f'<clipPath id="ccl"><circle r="{R}"/></clipPath>']
    dark, light = "#7A4C06", "#FFF2B8"
    base = circle(0, 0, R, fill="url(#cg)") + circle(0, 0, R - 1.5, fill="none", stroke="url(#cr)", stroke_width=3) \
        + circle(0, 0, R - 10, fill="none", stroke="#A8700F", stroke_opacity=.55, stroke_width=2.5)
    rsz = 70 if len(rk) == 1 else 56
    front = (base + c.T(0, -33, "RANK", "fm", 14, dark, "middle", letter_spacing=2)
             + c.T(1.5, 22.5 - (0 if len(rk) == 1 else 2), rk, "f8", rsz, light, "middle") + c.T(0, 20.5 - (0 if len(rk) == 1 else 2), rk, "f8", rsz, dark, "middle")
             + f'<g clip-path="url(#ccl)">{rect(-30, -R, 60, 2 * R, fill="url(#csw)", cls="csw", transform="skewX(-18)")}</g>')
    pct = f"{max(1, round(D['rank_pct']))}%"
    back = (base + c.T(0, -26, "TOP", "fm", 15, dark, "middle", letter_spacing=2) + c.T(1.5, 25.5, pct, "f8", 44, light, "middle")
            + c.T(0, 23.5, pct, "f8", 44, dark, "middle") + c.T(0, 44, "OF GITHUB", "fm", 13, dark, "middle"))
    c.add(ellipse(ccx, ccy + R + 30, R * .85, 9, fill="#000000", fill_opacity=.4),
          f'<g transform="translate({ccx} {ccy})"><g class="bobc"><g class="cf">{front}</g><g class="cb">{back}</g>'
          f'<g class="ce">{rect(-7, -R, 14, 2 * R, 7, fill="url(#ce)")}</g></g></g>')
    c.add(c.T(ccx, ccy + R + 64, "flips every 6s", "fm", 14, MUTED, "middle"))
    return c


# --------------------------------------------------------------------------- languages (3D donut)
def span_in(a0, a1, lo, hi):
    out = []
    for k in (-2, -1, 0, 1, 2):
        s, e = max(a0, lo + k * 2 * math.pi), min(a1, hi + k * 2 * math.pi)
        if e - s > 1e-4:
            out.append((s, e))
    return out


def card_langs(D):
    W, H = 630, 440
    c = Card("langs", W, H, "Most used languages by bytes")
    cx, cy, rx, ry, irx, iry, dep = 190, 262, 134, 84, 66, 41, 30
    palette = [TANG, BUTTER, SAGE, BLUSH, "#E0702B", "#6FAF74", "#8A857D"]
    langs = D["langs"]
    total = sum(b for _, b, _ in langs) or 1
    items = [(n, b) for n, b, _ in langs[:6]]
    rest = sum(b for _, b, _ in langs[6:])
    if rest:
        items.append(("Other", rest))
    c.css += [
        ".sl{animation:sl 12s infinite}",
        kf("sl", [(0, "opacity:0;transform:translateY(-110px)", "cubic-bezier(.3,1.3,.5,1)"), (14, "opacity:1;transform:none"), (91, "opacity:1;transform:none", "ease-in"),
                  (96, "opacity:0;transform:translateY(-30px)"), (100, "opacity:0;transform:translateY(-110px)")]),
        ".lf{animation:lf 6s ease-in-out infinite}",
        kf("lf", [("0%,20%,100%", "transform:translateY(0)"), (50, "transform:translateY(-20px)")]),
        ".lg{animation:lg 12s infinite}",
        kf("lg", [(0, "opacity:0;transform:translateX(14px)"), (8, "opacity:0;transform:translateX(14px)", "ease-out"), (16, "opacity:1;transform:none"),
                  (91, "opacity:1;transform:none"), (96, "opacity:0"), (100, "opacity:0")]),
    ]
    c.add(c.T(36, 56, "Most Used Languages", "f8", 32, TEXT), c.T(36, 82, "by bytes across your repos", "fm", 15, MUTED), c.sample_tag(D, "langs"))
    pt = lambda r1, r2, a: (cx + r1 * math.cos(a), cy + r2 * math.sin(a))  # noqa: E731
    c.add(ellipse(cx, cy + dep + 10, rx + 24, ry * .55, fill="#000000", fill_opacity=.35))
    inner, outer, tops = [], [], []
    a = -math.pi / 2
    for k, (name, b) in enumerate(items):
        span = b / total * 2 * math.pi
        a0, a1 = a + .004, a + span - .004
        a += span
        col = palette[min(k, len(palette) - 1)] if name != "Other" else palette[-1]
        wrap_ = (lambda s: f'<g class="lf">{s}</g>') if k == 0 else (lambda s: s)
        dly = f"animation-delay:{k * .13:.2f}s"
        for s, e in span_in(a0, a1, math.pi, 2 * math.pi):  # hole's far wall
            (x1, y1), (x2, y2) = pt(irx, iry, s), pt(irx, iry, e)
            laf = 1 if e - s > math.pi else 0
            inner.append(f'<g class="sl" style="{dly}">' + wrap_(path(f"M{x1:.2f},{y1:.2f}A{irx},{iry} 0 {laf} 1 {x2:.2f},{y2:.2f}V{y2 + dep:.2f}A{irx},{iry} 0 {laf} 0 {x1:.2f},{y1 + dep:.2f}Z", fill=shade(col, .38))) + "</g>")
        for s, e in span_in(a0, a1, 0, math.pi):  # front wall
            (x1, y1), (x2, y2) = pt(rx, ry, s), pt(rx, ry, e)
            laf = 1 if e - s > math.pi else 0
            outer.append(f'<g class="sl" style="{dly}">' + wrap_(path(f"M{x1:.2f},{y1:.2f}A{rx},{ry} 0 {laf} 1 {x2:.2f},{y2:.2f}V{y2 + dep:.2f}A{rx},{ry} 0 {laf} 0 {x1:.2f},{y1 + dep:.2f}Z", fill=shade(col, .62))) + "</g>")
        (x1, y1), (x2, y2), (x3, y3), (x4, y4) = pt(rx, ry, a0), pt(rx, ry, a1), pt(irx, iry, a1), pt(irx, iry, a0)
        laf = 1 if a1 - a0 > math.pi else 0
        tops.append(f'<g class="sl" style="{dly}">' + wrap_(path(f"M{x1:.2f},{y1:.2f}A{rx},{ry} 0 {laf} 1 {x2:.2f},{y2:.2f}L{x3:.2f},{y3:.2f}A{irx},{iry} 0 {laf} 0 {x4:.2f},{y4:.2f}Z",
                                                                  fill=col, stroke=BG0, stroke_width=1.5, stroke_linejoin="round")) + "</g>")
    c.add(g(inner), g(outer), g(tops))
    # legend
    lx, ly = 372, 138
    rows = []
    for k, (name, b) in enumerate(items):
        col = palette[min(k, len(palette) - 1)] if name != "Other" else palette[-1]
        y = ly + k * 36
        pc = f"{b / total * 100:.1f}%"
        nm = name if tw("f7", name, 19) < 128 else name[:12] + "…"
        rows.append(f'<g class="lg" style="animation-delay:{k * .1:.2f}s">' + rect(lx, y - 14, 15, 15, 4, fill=col)
                    + c.T(lx + 26, y, nm, "f7" if k == 0 else "f5", 19, TEXT) + c.T(W - 36, y, pc, "fm", 18, col if k == 0 else MUTED, "end") + "</g>")
    c.add(g(rows))
    return c


# --------------------------------------------------------------------------- streak
def range_label(rng, today):
    a, b = rng
    if b >= today - dt.timedelta(days=1) and b.year == today.year:
        pass
    ta = fmt_date(a, a.year != b.year or a.year != today.year)
    tb = "Present" if b == today else fmt_date(b, a.year != b.year or b.year != today.year)
    return f"{ta} – {tb}"


def card_streak(D):
    W, H = 1280, 290
    c = Card("streak", W, H, f"Streak — {D['total']} contributions, current {D['cur']} days, longest {D['best']} days")
    cols = [213, 640, 1067]
    R_, rcy = 64, 124
    circ = 2 * math.pi * R_
    frac = min(1, D["cur"] / D["best"]) if D["best"] else 0
    tgt = circ * (1 - frac)
    c.defs += [lin_grad("sg", [(0, BUTTER), (1, TANG)], 0, 0, 1, 1),
               lin_grad("fo", [(0, BUTTER), (1, TANG)], 0, 0, 0, 1)]
    c.css += [
        f".rp{{stroke-dasharray:{circ:.2f};stroke-dashoffset:{tgt:.2f};animation:rp 8s ease-out infinite}}",
        kf("rp", [(0, f"stroke-dashoffset:{circ:.2f}"), (22, f"stroke-dashoffset:{tgt:.2f}"), (100, f"stroke-dashoffset:{tgt:.2f}")]),
        ".fl{animation:fl 1.1s ease-in-out infinite alternate}",
        kf("fl", [(0, "transform:scale(1,1) skewX(0)"), (50, "transform:scale(1.05,.95) skewX(2deg)"), (100, "transform:scale(.95,1.07) skewX(-2deg)")]),
        ".fi{animation:fi .8s ease-in-out infinite alternate}",
        kf("fi", [(0, "transform:scale(1)"), (100, "transform:scale(.88,.94)")]),
        ".sf{animation:sf .9s cubic-bezier(.2,.8,.2,1) both}",
        kf("sf", [(0, "opacity:0;transform:translateY(16px)"), (100, "opacity:1;transform:none")]),
    ]
    for x in (426, 853):
        c.add(line(x, 48, x, 246, stroke=BORDER, stroke_width=1.5))
    c.add(c.sample_tag(D, "calendar"))
    today = D["today"]
    # column 1
    c.add(g(c.T(cols[0], 148, fmt_num(D["total"]), "f8", 76, TANG, "middle") + c.T(cols[0], 222, "Total Contributions", "f7", 24, TEXT, "middle")
            + c.T(cols[0], 254, f"{fmt_date(D['created'])} – Present", "fm", 16, MUTED, "middle"), cls="sf", style="animation-delay:.1s"))
    # column 2: ring + flame
    c.add(g(circle(cols[1], rcy, R_, fill="none", stroke=BORDER, stroke_width=9)
            + circle(cols[1], rcy, R_, fill="none", stroke="url(#sg)", stroke_width=9, stroke_linecap="round", cls="rp", transform=f"rotate(-90 {cols[1]} {rcy})")
            + rect(cols[1] - 34, rcy - R_ - 8, 68, 20, fill=BG0)
            + c.T(cols[1], rcy + 22, str(D["cur"]), "f8", 64, TEXT, "middle")
            + c.T(cols[1], 222, "Current Streak", "f7", 24, BUTTER, "middle") + c.T(cols[1], 254, range_label(D["cur_rng"], today) if D["cur"] else "no active streak", "fm", 16, MUTED, "middle"),
            cls="sf", style="animation-delay:.25s"))
    flame = (path("M0,0C-17,0 -26,-13 -23,-27C-21,-37 -12,-41 -10,-56C-2,-49 3,-43 4,-34C8,-38 9,-45 7,-51C20,-42 26,-27 21,-15C18,-5 10,0 0,0Z", fill="url(#fo)")
             + f'<g class="fi">{path("M0,-2C-9,-2 -13,-9 -11,-17C-9,-23 -3,-26 -2,-34C4,-29 11,-23 10,-14C9,-7 5,-2 0,-2Z", fill=BG0, fill_opacity=.55)}</g>'
             + path("M0,-2C-6,-2 -8,-7 -7,-12C-5,-9 -1,-9 0,-14C3,-11 7,-8 5,-5C3,-2 2,-2 0,-2Z", fill=BUTTER))
    c.add(f'<g transform="translate({cols[1]} {rcy - R_ + 20})"><g class="fl">{flame}</g></g>')
    # column 3
    c.add(g(c.T(cols[2], 148, str(D["best"]), "f8", 76, SAGE, "middle") + c.T(cols[2], 222, "Longest Streak", "f7", 24, TEXT, "middle")
            + c.T(cols[2], 254, range_label(D["best_rng"], today), "fm", 16, MUTED, "middle"), cls="sf", style="animation-delay:.4s"))
    return c


# --------------------------------------------------------------------------- contribution tetris
def card_tetris(D):
    cols = calendar_grid(D, 53)
    ncol = len(cols)
    W, H = 1280, 470
    c = Card("tetris", W, H, f"Contribution Tetris — {D['year_total']} contributions in the last year")
    pitch, cs = 22, 18
    gx, gy = 60, 214
    travel = (ncol - 1) * pitch
    LOOP, T0, DT = 16, .3, .1
    counts = [d[1] for col in cols for d in col if d]
    th = heat_thresholds(counts)
    best = max(((d[1], d[0], ci, ri) for ci, col in enumerate(cols) for ri, d in enumerate(col) if d), key=lambda t: (t[0], t[1]))
    floor_y = gy + 7 * pitch + 28
    pc = lambda t: t / LOOP * 100  # noqa: E731
    # css
    c.css += [
        ".cl{animation:cl 16s infinite;animation-delay:calc(var(--cd) + var(--rd));transform-box:fill-box;transform-origin:center}",
        kf("cl", [(0, "opacity:0;transform:translateY(var(--sy)) scale(.7)", "cubic-bezier(.5,0,1,.6)"), (1.2, "opacity:1;transform:translateY(calc(var(--sy)*.7)) scale(.9)"),
                  (3.4, "opacity:1;transform:translateY(0) scale(1)", "cubic-bezier(.2,.6,.4,1)"), (4.7, "transform:translateY(-7px) scale(1)", "cubic-bezier(.6,0,.8,.4)"),
                  (5.9, "transform:translateY(0) scale(1)"), (57.5, "opacity:1;transform:scale(1)", "ease-out"), (61, "opacity:1;transform:scale(1.4)", "ease-in"),
                  (66, "opacity:0;transform:scale(0)"), (100, "opacity:0;transform:scale(0)")]),
        ".trol{transform:translateX(%dpx);animation:trol 16s infinite}" % travel,
        kf("trol", [(0, "transform:translateX(0)"), (pc(T0), "transform:translateX(0)", "linear"), (pc(T0 + (ncol - 1) * DT), f"transform:translateX({travel}px)", "ease-in-out"),
                    (pc(7.4), "transform:translateX(0)"), (100, "transform:translateX(0)")]),
        ".claw{animation:claw 16s infinite}",
        kf("claw", [(0, "opacity:0"), (pc(T0 - .1), "opacity:0"), (pc(T0 + .15), "opacity:1"), (pc(T0 + (ncol - 1) * DT + .25), "opacity:1"),
                    (pc(T0 + (ncol - 1) * DT + .6), "opacity:0"), (100, "opacity:0")]),
        ".hold{animation:hold .1s ease-in-out infinite}",
        kf("hold", [("0%,100%", "transform:translateY(0)"), (50, "transform:translateY(3px)")]),
        ".swp2{animation:swp2 16s linear infinite;opacity:0}",
        kf("swp2", [("0%,42%", f"opacity:0;transform:translateX(-200px)"), (43, "opacity:1;transform:translateX(-200px)"),
                    (pc(9.5), f"opacity:1;transform:translateX({travel + 260}px)"), ("60%,100%", f"opacity:0;transform:translateX({travel + 260}px)")]),
        ".tip{opacity:1;animation:tip 16s infinite}",
        kf("tip", [("0%,42%", "opacity:0;transform:translateY(8px)"), (46, "opacity:1;transform:none"), (pc(9.3), "opacity:1;transform:none"), ("60%,100%", "opacity:0;transform:translateY(8px)")]),
        ".tod{animation:tod 1.4s ease-in-out infinite}",
        kf("tod", [("0%,100%", "opacity:.25"), (50, "opacity:1")]),
    ]
    for r in range(7):
        c.css.append(f".r{r}{{--sy:-{gy + r * pitch - 168}px;--rd:{(6 - r) * .025:.3f}s}}")
    for ci in range(ncol):
        c.css.append(f".c{ci}{{--cd:{T0 + ci * DT:.2f}s}}")
    # title
    tt = "Contribution Tetris"
    c.add(c.T(44, 58, tt, "f8", 32, TEXT), c.T(44 + tw("f8", tt, 32) + 18, 56, f"{fmt_num(D['year_total'])} contributions in the last year", "fm", 16, MUTED), c.sample_tag(D, "calendar"))
    # gantry
    c.add(rect(12, 84, 9, floor_y - 84, 3, fill="#8A7436"), rect(W - 21, 84, 9, floor_y - 84, 3, fill="#8A7436"),
          rect(0, floor_y, W, 4, fill=BORDER),
          rect(8, 80, W - 16, 14, 4, fill=BUTTER), rect(8, 90, W - 16, 4, 2, fill="#B8942F"),
          g("".join(rect(30 + k * 40, 84, 14, 6, 1, fill=INK, fill_opacity=.55, transform=f"skewX(-30)") for k in range(-2, 31)), transform="translate(52 0)"))
    # trolley (x at col 0 centre)
    tx = gx + cs / 2
    block = rect(tx - 9, 158, 18, 18, 4, fill=TANG) + rect(tx - 9, 158, 18, 6, 3, fill="#FFFFFF", fill_opacity=.25)
    claw = (line(tx, 96, tx, 148, stroke="#D8D2C8", stroke_width=2.2) + rect(tx - 16, 146, 32, 7, 3, fill="#D8D2C8")
            + path(f"M{tx - 14},152V168Q{tx - 14},175 {tx - 7},175", fill="none", stroke="#D8D2C8", stroke_width=3.6, stroke_linecap="round")
            + path(f"M{tx + 14},152V168Q{tx + 14},175 {tx + 7},175", fill="none", stroke="#D8D2C8", stroke_width=3.6, stroke_linecap="round")
            + f'<g class="hold">{block}</g>')
    c.add(f'<g class="trol">{rect(tx - 24, 72, 48, 26, 5, fill=BUTTER, stroke="#B8942F", stroke_width=2)}{rect(tx - 14, 78, 28, 11, 3, fill=INK, fill_opacity=.8)}'
          f'{circle(tx - 14, 98, 4.5, fill="#4A4234")}{circle(tx + 14, 98, 4.5, fill="#4A4234")}<g class="claw">{claw}</g></g>')
    # month + weekday labels
    prev_m, last_x = None, -99
    lab = []
    for ci, col in enumerate(cols):
        d0 = next((d for d in col if d), None)
        if not d0:
            continue
        m = d0[0].month
        if m != prev_m and gx + ci * pitch - last_x > 52:
            lab.append(c.T(gx + ci * pitch, gy - 14, d0[0].strftime("%b"), "fm", 14, MUTED))
            last_x = gx + ci * pitch
        prev_m = m
    for r, nm in ((1, "Mon"), (3, "Wed"), (5, "Fri")):
        lab.append(c.T(gx - 12, gy + r * pitch + 14, nm, "fm", 14, MUTED, "end"))
    c.add(g(lab))
    # cells + static copy for the sweep mask
    cells, shapes = [], []
    for ci, col in enumerate(cols):
        for ri, d in enumerate(col):
            if not d:
                continue
            lv = heat_level(d[1], th)
            x, y = gx + ci * pitch, gy + ri * pitch
            cells.append(rect(x, y, cs, cs, 4, fill=HEAT[lv], cls=f"cl c{ci} r{ri}"))
            shapes.append(rect(x, y, cs, cs, 4, fill="#FFFFFF"))
    c.defs += [f'<g id="cellshape">{"".join(shapes)}</g>',
               f'<mask id="tm" maskUnits="userSpaceOnUse" x="0" y="0" width="{W}" height="{H}"><use href="#cellshape"/></mask>',
               lin_grad("tsw", [(0, "#FFFFFF", 0), (.5, "#FFFFFF", .55), (1, "#FFFFFF", 0)], 0, 0, 1, 0)]
    c.add(g("".join(cells)))
    c.add(f'<g mask="url(#tm)"><rect class="swp2" x="{gx - 120}" y="{gy - 6}" width="110" height="{7 * pitch + 8}" fill="url(#tsw)"/></g>')
    # tooltip for busiest day + today ring
    bx, by = gx + best[2] * pitch + cs / 2, gy + best[3] * pitch
    tip_t = f"{fmt_date(best[1], best[1].year != D['today'].year)} · {best[0]} contributions"
    tw_ = tw("fm", tip_t, 15) + 28
    tx0 = min(max(bx - tw_ / 2, gx), gx + travel + cs - tw_)
    ty0 = gy - 74
    c.add(f'<g class="tip">{line(bx, ty0 + 34, bx, by - 3, stroke=BUTTER, stroke_width=1.5, stroke_dasharray="3 3")}'
          f'{rect(tx0, ty0, tw_, 34, 9, fill=PANEL, stroke=BUTTER)}{c.T(tx0 + tw_ / 2, ty0 + 22.5, tip_t, "fm", 15, BUTTER, "middle")}'
          f'{rect(bx - 1, by - 1, cs + 2, cs + 2, 5, fill="none", stroke=BUTTER, stroke_width=2) if False else ""}</g>')
    tc_i = max(ci for ci, col in enumerate(cols) if any(col))
    tr_i = max(ri for ri, d in enumerate(cols[tc_i]) if d)
    c.add(f'<g class="tod">{rect(gx + tc_i * pitch - 3, gy + tr_i * pitch - 3, cs + 6, cs + 6, 7, fill="none", stroke=TEXT, stroke_width=2)}</g>')
    # legend
    lgx = gx + travel + cs
    lg = [c.T(lgx, 438, "More", "fm", 14, MUTED, "end")]
    x = lgx - tw("fm", "More", 14) - 10
    for lv in reversed(range(6)):
        x -= 18
        lg.append(rect(x, 425, 14, 14, 4, fill=HEAT[lv]))
        x -= 4
    lg.append(c.T(x - 6, 438, "Less", "fm", 14, MUTED, "end"))
    c.add(g(lg), c.T(gx, 438, f"One block = one day · current streak {D['cur']} days", "fm", 14, MUTED))
    return c


# --------------------------------------------------------------------------- activity ribbon (60 days)
def card_activity(D):
    W, H = 1280, 490
    c = Card("activity", W, H, "Contribution activity — last 60 days as a 3D ribbon")
    days = sorted(D["days"])[-60:]
    vals = [D["days"][d] for d in days]
    n, mx = len(vals), max(vals) or 1
    X0, Y0, pitch = 128, 396, 16.4
    dxD, dyD, Hmax = 32, -18, 205
    fdx, fdy = dxD * 3, dyD * 3
    z = [8 + (Hmax - 8) * (v / mx) for v in vals]
    xs = [X0 + i * pitch for i in range(n)]
    c.defs += [lin_grad("rfc", [(0, TANG, .96), (.6, "#B5541B", .96), (1, "#3A1B09", .98)], 0, -Hmax, 0, 0, user=True),
               lin_grad("rleg", [(0, BUTTER), (1, TANG)], 0, 0, 1, 0),
               rad_grad("dotg", [(0, TEXT, .55), (1, TEXT, 0)])]
    c.css += [
        ".rib{animation:rib 14s infinite}",
        kf("rib", [(0, "transform:scaleY(.001)", "cubic-bezier(.2,.9,.25,1.04)"), (15, "transform:scaleY(1)"), (86, "transform:scaleY(1)", "ease-in"),
                   (94, "transform:scaleY(.001)"), (100, "transform:scaleY(.001)")]),
        ".dotv{animation:dotv 14s infinite}",
        kf("dotv", [("0%,16%", "opacity:0"), (19, "opacity:1"), (84, "opacity:1"), ("90%,100%", "opacity:0")]),
        ".pk{animation:pk 14s infinite}",
        kf("pk", [("0%,15%", "opacity:0;transform:translateY(10px) scale(.8)", "cubic-bezier(.2,1.4,.4,1)"), (21, "opacity:1;transform:none"),
                  (86, "opacity:1;transform:none"), ("92%,100%", "opacity:0;transform:translateY(10px) scale(.8)")]),
    ]
    tot = sum(vals)
    c.add(c.T(44, 58, "Contribution Activity", "f8", 32, TEXT), c.T(44 + tw("f8", "Contribution Activity", 32) + 18, 56, "last 60 days", "fm", 16, MUTED),
          c.T(W - 44, 82, f"{tot} contributions · avg {tot / n:.1f}/day · peak {mx}", "fm", 16, MUTED, "end"), c.sample_tag(D, "calendar"))
    # floor
    P1, P2 = (X0 - 44, Y0), (xs[-1] + 56, Y0)
    P3, P4 = (P2[0] + fdx, P2[1] + fdy), (P1[0] + fdx, P1[1] + fdy)
    fl = [poly([P1, P2, (P2[0], P2[1] + 10), (P1[0], P1[1] + 10)], fill="#0C0D0F", stroke=BORDER), poly([P1, P2, P3, P4], fill=PANEL, stroke=BORDER)]
    for k in range(0, 13):
        t = k / 12
        a = (P1[0] + (P2[0] - P1[0]) * t, Y0)
        fl.append(line(*a, a[0] + fdx, a[1] + fdy, stroke=BORDER, stroke_opacity=.8))
    for k in range(1, 6):
        t = k / 6
        fl.append(line(P1[0] + fdx * t, P1[1] + fdy * t, P2[0] + fdx * t, P2[1] + fdy * t, stroke=BORDER, stroke_opacity=.8))
    c.add(g(fl))

    # ribbon (drawn relative to the floor line so it can scale up from it)
    F = [(xs[i], -z[i]) for i in range(n)]
    rb = [poly(F + [(xs[-1], 0), (xs[0], 0)], fill="url(#rfc)")]
    for i in range(n):
        rb.append(line(xs[i], -z[i], xs[i], 0, stroke=BG0, stroke_opacity=.28, stroke_width=1))
    for i in range(n - 1):
        t = ((vals[i] + vals[i + 1]) / 2) / mx
        col = mix(BUTTER, TANG, min(1, t ** .8))
        rb.append(poly([F[i], F[i + 1], (F[i + 1][0] + dxD, F[i + 1][1] + dyD), (F[i][0] + dxD, F[i][1] + dyD)], fill=col, stroke=col, stroke_width=.8, stroke_linejoin="round"))
    rb.append(poly([F[-1], (F[-1][0] + dxD, F[-1][1] + dyD), (xs[-1] + dxD, dyD), (xs[-1], 0)], fill="#8A3E12"))
    c.add(f'<g transform="translate(0 {Y0})"><g class="rib">{"".join(rb)}</g></g>')
    # x axis
    ax = []
    for i in sorted(set(list(range(0, n, 10)) + [n - 1])):
        ax.append(line(xs[i], Y0 + 2, xs[i], Y0 + 9, stroke=MUTED, stroke_opacity=.6))
        ax.append(c.T(xs[i], Y0 + 34, fmt_date(days[i], False), "fm", 14, MUTED, "middle"))
    c.add(g(ax))
    # dot riding the ridge + peak tag
    pts = [(xs[i] + dxD / 2, Y0 - z[i] + dyD / 2) for i in range(n)]
    pi_ = max(range(n), key=lambda i: (vals[i], i))

    def dot(anim):
        body = circle(0, 0, 14, fill="url(#dotg)") + circle(0, 0, 6, fill=TEXT, stroke=INK, stroke_width=2)
        if anim:
            d = "M" + " L".join(f"{x:.1f},{y:.1f}" for x, y in pts)
            return f'<g class="dotv"><g>{body}<animateMotion dur="7s" repeatCount="indefinite" path="{d}"/></g></g>'
        return f'<g transform="translate({pts[pi_][0]:.1f} {pts[pi_][1]:.1f})">{body}</g>'
    c.add(c.motion(dot))
    label = f"Peak · {fmt_date(days[pi_], False)} · {vals[pi_]}"
    wl = tw("fm", label, 16) + 32
    px, py = pts[pi_]
    tx0 = min(max(px - wl / 2, 20), W - 20 - wl)
    c.add(f'<g class="pk">{line(px, py - 22, px, py - 4, stroke=BUTTER, stroke_width=1.6)}{rect(tx0, py - 58, wl, 36, 10, fill=PANEL, stroke=BUTTER)}'
          f'{c.T(tx0 + wl / 2, py - 34, label, "fm", 16, BUTTER, "middle")}</g>')
    # legend
    c.add(c.T(W - 44 - 214, 456, "low", "fm", 14, MUTED, "end"), rect(W - 44 - 204, 446, 160, 10, 5, fill="url(#rleg)"), c.T(W - 44 - 34, 456, "high", "fm", 14, MUTED))
    return c


# --------------------------------------------------------------------------- trophy cabinet
METALS = {
    "gold": ("#FFD45C", "#8F5C0A", "#FFF3C4", "I"),
    "silver": ("#D9D4CB", "#6A655D", "#FFFFFF", "II"),
    "bronze": ("#D58E55", "#69391A", "#F6CFA6", "III"),
}


def card_trophies(D):
    W, H = 1280, 574
    c = Card("trophies", W, H, "Trophy cabinet — auto-ranked gold, silver and bronze")
    cats = [("COMMITS", D["commits"], (50, 250, 1000)), ("STARS", D["stars"], (3, 20, 100)), ("PULL REQUESTS", D["prs"], (5, 25, 100)),
            ("REPOS", D["repos"], (5, 20, 50)), ("FOLLOWERS", D["followers"], (5, 25, 100)), ("ISSUES", D["issues"], (3, 15, 50)),
            ("YEARS", int(D["years"]), (1, 3, 5))]
    c.add(c.T(44, 58, "Trophy Cabinet", "f8", 32, TEXT), c.T(44 + tw("f8", "Trophy Cabinet", 32) + 18, 56, "auto-ranked by thresholds", "fm", 16, MUTED), c.sample_tag(D, "profile"))
    # shared defs
    c.defs += [
        lin_grad("cyl", [(0, "#000000", .62), (.2, "#000000", .16), (.5, "#FFFFFF", .16), (.8, "#000000", .16), (1, "#000000", .66)], -46, 0, 46, 0, user=True),
        lin_grad("pbody", [(0, "#0E0F11"), (.35, "#2A2D33"), (.65, "#23262B"), (1, "#0C0D0F")], 0, 0, 1, 0),
        lin_grad("cone", [(0, TEXT, .26), (1, TEXT, .02)], 0, 0, 0, 1),
        rad_grad("ptop", [(0, "#4A4F58"), (1, "#25282D")], .5, .4, .7),
        rad_grad("pglow", [(0, TEXT, .5), (1, TEXT, 0)]),
    ]
    used = sorted({("gold" if v >= t[2] else "silver" if v >= t[1] else "bronze") for _, v, t in cats})
    for tier in METALS:
        base, dark, light, _ = METALS[tier]
        stops = [(0, dark), (.25, base), (.45, light), (.6, base), (.85, dark), (1, dark)]
        c.defs.append(lin_grad(f"ms-{tier}", stops, -30, 0, 30, 0, user=True, extra=' spreadMethod="repeat"'))
        if not STATIC:
            anim = '<animateTransform attributeName="gradientTransform" type="translate" from="0 0" to="60 0" dur="5s" repeatCount="indefinite"/>'
            c.defs.append(lin_grad(f"ma-{tier}", stops, -30, 0, 30, 0, user=True, extra=' spreadMethod="repeat"').replace("</linearGradient>", anim + "</linearGradient>"))
    shape = (path("M-36,0L36,0L31,-13L-31,-13Z") + path("M-23,-13L23,-13L20,-24L-20,-24Z")
             + path("M-6.5,-24L6.5,-24L4,-56L-4,-56Z") + path("M-14,-57A14,5 0 1 0 14,-57A14,5 0 1 0 -14,-57Z")
             + path("M-44,-124C-44,-86 -28,-60 0,-60C28,-60 44,-86 44,-124Z")
             + path("M-44,-124A44,9 0 1 0 44,-124A44,9 0 1 0 -44,-124Z")
             + path("M-43,-113C-72,-113 -72,-80 -36,-73", fill="none", stroke_width=7, stroke_linecap="round")
             + path("M43,-113C72,-113 72,-80 36,-73", fill="none", stroke_width=7, stroke_linecap="round"))
    c.defs.append(g(shape, id="trophy"))
    c.css += [
        ".fl{animation:flt 4.4s ease-in-out infinite}",
        kf("flt", [("0%,100%", "transform:translateY(0)"), (50, "transform:translateY(-9px)")]),
        ".sd{animation:sdw 4.4s ease-in-out infinite}",
        kf("sdw", [("0%,100%", "transform:scale(1);opacity:.5"), (50, "transform:scale(.8);opacity:.3")]),
        ".sp{animation:spl 6s ease-in-out infinite}",
        kf("spl", [("0%,100%", "opacity:.7"), (50, "opacity:1")]),
        ".pg{transform-box:fill-box;transform-origin:0 50%;animation:pgw 10s infinite}",
        kf("pgw", [(0, "transform:scaleX(0)", "cubic-bezier(.2,.8,.2,1)"), (14, "transform:scaleX(1)"), (90, "transform:scaleX(1)"), (96, "transform:scaleX(0)"), (100, "transform:scaleX(0)")]),
    ]
    slot = W / len(cats)
    for i, (name, v, th) in enumerate(cats):
        tier = "gold" if v >= th[2] else "silver" if v >= th[1] else "bronze"
        base, dark, light, rn = METALS[tier]
        xc = slot * (i + .5)
        top_y, ped_y = 112, 398
        dly = f"animation-delay:{-i * .55:.2f}s"
        # lamp + cone
        c.add(f'<g class="sp" style="{dly}">{poly([(xc - 7, top_y + 12), (xc + 7, top_y + 12), (xc + 78, ped_y), (xc - 78, ped_y)], fill="url(#cone)")}</g>',
              path(f"M{xc - 16},{top_y}H{xc + 16}L{xc + 10},{top_y + 14}H{xc - 10}Z", fill="#2A2D33", stroke=BORDER), rect(xc - 26, top_y - 8, 52, 9, 3, fill="#1C1E22", stroke=BORDER))
        # pedestal
        pr, pry, bh = 68, 16, 90
        c.add(path(f"M{xc - pr},{ped_y}V{ped_y + bh}A{pr},{pry} 0 0 0 {xc + pr},{ped_y + bh}V{ped_y}Z", fill="url(#pbody)", stroke=BORDER),
              ellipse(xc, ped_y, pr, pry, fill="url(#ptop)", stroke="#3A3E46"), ellipse(xc, ped_y, pr - 14, pry - 4, fill="none", stroke="#555A63", stroke_opacity=.5),
              ellipse(xc, ped_y, 46, 10, fill="url(#pglow)", cls="sp", style=dly),
              c.T(xc, ped_y + 46, fmt_num(v), "f8", 34, light, "middle"), c.T(xc, ped_y + 72, name, "fm", 14, MUTED, "middle"))
        # shadow + trophy
        c.add(ellipse(xc, ped_y + 2, 36, 7, fill="#000000", cls="sd", style=dly + ";transform-box:fill-box;transform-origin:center"))

        def build(anim, xc=xc, tier=tier, light=light, dark=dark, rn=rn):
            gid = f"{'ma' if anim else 'ms'}-{tier}"
            body = (f'<use href="#trophy" fill="url(#{gid})" stroke="url(#{gid})"/><use href="#trophy" fill="url(#cyl)" stroke="none"/>'
                    + ellipse(0, -124, 39, 6, fill=dark, fill_opacity=.9) + ellipse(-22, -97, 4.5, 17, fill="#FFFFFF", fill_opacity=.3, transform="rotate(14 -22 -97)")
                    + c.T(1.2, -84.6, rn, "f8", 30, light, "middle", fill_opacity=.75) + c.T(0, -86, rn, "f8", 30, dark, "middle"))
            return body
        c.add(f'<g transform="translate({xc} {ped_y - 24})"><g class="fl" style="{dly}">{c.motion(build)}</g></g>')
        # progress
        if tier == "gold":
            frac, cap = 1.0, "MAX · top tier"
        elif tier == "silver":
            frac, cap = min(1, v / th[2]), f"{fmt_num(v)} / {fmt_num(th[2])} to Gold"
        else:
            frac, cap = min(1, v / th[1]), f"{fmt_num(v)} / {fmt_num(th[1])} to Silver"
        bw_, by = 120, ped_y + bh + 26
        c.add(rect(xc - bw_ / 2, by, bw_, 8, 4, fill=BORDER), rect(xc - bw_ / 2, by, max(6, bw_ * frac), 8, 4, fill=base, cls="pg", style=f"animation-delay:{i * .1:.1f}s"),
              c.T(xc, by + 28, cap, "fm", 14, MUTED, "middle"))
    return c


# --------------------------------------------------------------------------- achievements
GLYPHS = {
    "pull-shark": ["F:M10 36C14 20 24 10 36 8C34 18 36 28 40 36Z", "M5 41C9 38 13 38 17 41C21 44 25 44 29 41C33 38 37 38 43 41"],
    "quickdraw": ["F:M28 5L11 28H22L19 43L37 19H26Z"],
    "yolo": ["M11 13L23 24L11 35", "M25 13L37 24L25 35"],
    "galaxy-brain": ["M24 9C16 7 9 13 11 20C7 23 8 30 14 32C15 38 22 40 24 37C26 40 33 38 34 32C40 30 41 23 37 20C39 13 32 7 24 9Z", "M24 11V36", "M17 19C20 19 21 22 24 22", "M31 19C28 19 27 22 24 22"],
    "starstruck": ["F:M24 6L29.3 18.2L42.5 19.4L32.5 28.1L35.6 41L24 34.2L12.4 41L15.5 28.1L5.5 19.4L18.7 18.2Z"],
    "pair-extraordinaire": ["M17 13A11 11 0 1 0 17 35A11 11 0 1 0 17 13Z", "M31 13A11 11 0 1 0 31 35A11 11 0 1 0 31 13Z"],
    "arctic-code-vault-contributor": ["M24 6V42", "M8.4 15L39.6 33", "M8.4 33L39.6 15", "M20 9L24 13L28 9", "M20 39L24 35L28 39"],
    "open-sourcerer": ["M9 39L29 19", "F:M35 5L37 11.5L43 13.5L37 15.5L35 22L33 15.5L27 13.5L33 11.5Z", "M12 11V17", "M9 14H15"],
    "heart-on-your-sleeve": ["F:M24 41C8 29 8 17 16 13C21 11 24 15 24 15C24 15 27 11 32 13C40 17 40 29 24 41Z"],
    "public-sponsor": ["F:M24 28C14 21 14 13 19 11C22 10 24 12.5 24 12.5C24 12.5 26 10 29 11C34 13 34 21 24 28Z", "M6 34H16L26 38H35C38 38 38 43 35 43H22L14 41H6Z"],
    "mars-2020-contributor": ["M24 13A11 11 0 1 0 24 35A11 11 0 1 0 24 13Z", "M4 29C2 22 13 16 28 14C40 13 46 17 43 22", "M20 22A2.5 2.5 0 1 0 20 27A2.5 2.5 0 1 0 20 22Z"],
    "developer-program-member": ["M18 12L6 24L18 36", "M30 12L42 24L30 36", "M27 8L21 40"],
    "security-advisory-credit": ["M24 5L39 11V23C39 32 32 39 24 43C16 39 9 32 9 23V11Z", "M17 24L22 29L32 18"],
    "github-pro": ["M24 8A16 16 0 1 0 24 40A16 16 0 1 0 24 8Z", "F:M24 15L26.6 21.4L33.5 22L28.3 26.5L29.9 33.2L24 29.6L18.1 33.2L19.7 26.5L14.5 22L21.4 21.4Z"],
}
GLYPH_DEFAULT = ["M24 8A14 14 0 1 0 24 36A14 14 0 1 0 24 8Z", "M17 34L14 45L24 40L34 45L31 34", "F:M24 15L26 20.5L31.5 21L27.3 24.8L28.6 30.3L24 27.3L19.4 30.3L20.7 24.8L16.5 21L22 20.5Z"]


def card_achievements(D):
    ach = D["achievements"]
    per = 8
    rows = [ach[i:i + per] for i in range(0, len(ach), per)]
    R = 56
    top = 118
    rowh = 206
    W, H = 1280, int(top + len(rows) * rowh + 6)
    c = Card("achievements", W, H, "GitHub achievements")
    c.css += [
        ".si{animation:si 1s cubic-bezier(.2,1.2,.4,1) both;animation-delay:calc(var(--i)*.12s)}",
        kf("si", [(0, "opacity:0;transform:rotate(-200deg) scale(0)"), (100, "opacity:1;transform:none")]),
        ".fp{animation:fp 9s ease-in-out infinite;animation-delay:calc(var(--i)*.9s + 2s)}",
        kf("fp", [("0%,84%", "transform:scaleX(1)"), (90, "transform:scaleX(.03)"), ("96%,100%", "transform:scaleX(1)")]),
        ".nm{animation:fu .8s ease-out both;animation-delay:calc(var(--i)*.12s + .5s)}",
        kf("fu", [(0, "opacity:0;transform:translateY(8px)"), (100, "opacity:1;transform:none")]),
    ]
    c.add(c.T(44, 58, "GitHub Achievements", "f8", 32, TEXT), c.T(44 + tw("f8", "GitHub Achievements", 32) + 18, 56, f"{len(ach)} badge{'s' if len(ach) != 1 else ''} earned", "fm", 16, MUTED),
          c.sample_tag(D, "achievements"))
    hx_ = [(0, -R), (R * .866, -R / 2), (R * .866, R / 2), (0, R), (-R * .866, R / 2), (-R * .866, -R / 2)]
    idx = 0
    for ri, row in enumerate(rows):
        slot = min(190, (W - 120) / max(len(row), 1))
        total_w = slot * len(row)
        x_start = (W - total_w) / 2 + slot / 2
        yc = top + 62 + ri * rowh
        for k, a in enumerate(row):
            col = ACCENTS[idx % 4]
            xc = x_start + k * slot
            glyph = []
            for gd in GLYPHS.get(a["slug"], GLYPH_DEFAULT):
                fill = gd.startswith("F:")
                d = gd[2:] if fill else gd
                glyph.append(path(d, fill=INK if fill else "none", stroke=INK, stroke_width=3.4, stroke_linecap="round", stroke_linejoin="round"))
            gid = f"hx{idx}"
            c.defs.append(lin_grad(gid, [(0, mix(col, "#FFFFFF", .3)), (.55, col), (1, shade(col, .8))], 0, 0, 0, 1))
            hexbody = (poly(hx_, fill=f"url(#{gid})", stroke=col, stroke_width=6, stroke_linejoin="round")
                       + poly([(x * .82, y * .82) for x, y in hx_], fill="none", stroke=INK, stroke_opacity=.28, stroke_width=2, stroke_linejoin="round")
                       + f'<g transform="translate(-24 -24)">{"".join(glyph)}</g>')
            chip = ""
            if a["tier"] > 1:
                lab = f"x{a['tier']}"
                cw = tw("fm", lab, 15) + 18
                chip = rect(R * .62 - cw / 2 + 8, -R * .84, cw, 26, 13, fill=TEXT, stroke=BG0, stroke_width=3) + c.T(R * .62 + 8, -R * .84 + 18, lab, "fm", 15, INK, "middle")
            nm_lines = wrap("f7", a["name"], 18, slot - 24)[:2]
            nm = "".join(c.T(0, R + 36 + j * 22, ln, "f7", 18, TEXT, "middle") for j, ln in enumerate(nm_lines))
            c.add(f'<g transform="translate({xc:.1f} {yc})">{ellipse(0, R + 8, R * .8, 8, fill="#000000", fill_opacity=.4)}'
                  f'<g class="si" style="--i:{idx}"><g class="fp" style="--i:{idx}">{hexbody}</g>{chip}</g><g class="nm" style="--i:{idx}">{nm}</g></g>')
            idx += 1
    return c


# --------------------------------------------------------------------------- competitive programming
PLAT_META = [("leetcode", "LeetCode", TANG), ("codechef", "CodeChef", BLUSH), ("geeksforgeeks", "GeeksforGeeks", SAGE), ("hackerrank", "HackerRank", BUTTER)]


def card_cp(D):
    W, H = 1280, 392
    c = Card("cp", W, H, "Competitive programming — LeetCode, CodeChef, GeeksforGeeks, HackerRank")
    c.css += [
        ".ft{animation:ftt 5.4s ease-in-out infinite}",
        kf("ftt", [("0%,100%", "transform:translateY(0)"), (50, "transform:translateY(-7px)")]),
        ".shn{opacity:0;animation:shn 6s ease-in-out infinite}",
        kf("shn", [("0%,55%", "opacity:1;transform:translateX(-160px)"), (85, "opacity:1;transform:translateX(420px)"), ("100%", "opacity:1;transform:translateX(420px)")]),
        ".bar{transform-box:fill-box;transform-origin:0 50%;animation:bar 9s infinite}",
        kf("bar", [(0, "transform:scaleX(0)", "cubic-bezier(.2,.8,.2,1)"), (16, "transform:scaleX(1)"), (92, "transform:scaleX(1)"), (97, "transform:scaleX(0)"), (100, "transform:scaleX(0)")]),
    ]
    sub = " · ".join(n for _, n, _ in PLAT_META)
    c.add(c.T(44, 58, "Competitive Programming", "f8", 32, TEXT), c.T(44 + tw("f8", "Competitive Programming", 32) + 18, 56, "problem solving", "fm", 16, MUTED), c.sample_tag(D, "plat"))
    gap, tw_ = 20, (W - 88 - 60) / 4
    c.defs.append(lin_grad("shg", [(0, "#FFFFFF", 0), (.5, "#FFFFFF", .5), (1, "#FFFFFF", 0)], 0, 0, 1, 0))
    for i, (key, nm, col) in enumerate(PLAT_META):
        info = D["plat"][key]
        x, y, w_, h_ = 44 + i * (tw_ + gap), 96, tw_, 250
        c.defs.append(f'<clipPath id="tl{i}"><rect x="{x}" y="{y}" width="{w_}" height="{h_}" rx="22"/></clipPath>')
        main = fmt_num(info["main"])
        msz = 76
        nsz = fit("f8", nm, 29, w_ - 48, 20)
        subs = info["sub"]
        ssz = min(16, fit("fm", subs, 16, w_ - 48, 12))
        goal_t = f"{fmt_num(info['main'])} / {fmt_num(info['goal'])} goal"
        body = (f'<g clip-path="url(#tl{i})">{rect(x, y, w_, h_, 22, fill=col)}'
                + logo(key, x + w_ - 150, y + h_ - 168, 190, fill=INK, opacity=.11)
                + f'<g transform="skewX(-16)">{rect(x + 30, y - 10, 70, h_ + 20, fill="url(#shg)", cls="shn", style=f"animation-delay:{i * .5:.1f}s")}</g>'
                + c.T(x + 24, y + 48, nm, "f8", nsz, INK)
                + c.T(x + 24, y + 150, main, "f8", msz, INK)
                + c.T(x + 24 + tw("f8", main, msz) + 10, y + 150, info["unit"], "f7", 22, INK, fill_opacity=.8)
                + c.T(x + 24, y + 186, subs, "fm", ssz, INK, fill_opacity=.85)
                + rect(x + 24, y + 204, w_ - 48, 10, 5, fill=INK, fill_opacity=.18)
                + rect(x + 24, y + 204, max(10, (w_ - 48) * info["frac"]), 10, 5, fill=INK, cls="bar", style=f"animation-delay:{i * .12:.2f}s")
                + c.T(x + 24, y + 238, goal_t, "fm", 14, INK, fill_opacity=.8) + "</g>")
        c.add(f'<g class="ft" style="animation-delay:{-i * .7:.1f}s">{body}</g>')
    return c


# --------------------------------------------------------------------------- projects
def card_projects(D):
    out = []
    for i, p in enumerate(CONFIG["projects"]):
        col = ACCENTS[i % 4]
        W, H = 630, 262
        c = Card(f"project-{i + 1}", W, H, f"Project — {p['repo']}", bg=col, border=None)
        c.css += [
            ".shn{opacity:0;animation:shn 7s ease-in-out infinite}",
            kf("shn", [("0%,50%", "opacity:1;transform:translateX(-160px)"), (82, "opacity:1;transform:translateX(780px)"), ("100%", "opacity:1;transform:translateX(780px)")]),
            ".bob{animation:bob 4.6s ease-in-out infinite}",
            kf("bob", [("0%,100%", "transform:translateY(0)"), (50, "transform:translateY(-4px)")]),
        ]
        c.defs.append(lin_grad("shg", [(0, "#FFFFFF", 0), (.5, "#FFFFFF", .45), (1, "#FFFFFF", 0)], 0, 0, 1, 0))
        pill_w = tw("fm", "Public", 14) + 26
        name_sz = fit("f8", p["repo"], 28, W - 70 - pill_w - 70, 18)
        lines, dsz = None, 21
        while True:
            lines = wrap("f5", p["desc"], dsz, W - 60)
            if len(lines) <= 2 or dsz <= 17:
                break
            dsz -= 1
        repo_icon = path("M7 5.5A2.5 2.5 0 0 1 9.5 3H21v15H9.5A2.5 2.5 0 0 0 7 20.5ZM7 20.5A2.5 2.5 0 0 0 9.5 23H21", fill="none", stroke=INK, stroke_width=2, stroke_linejoin="round", stroke_linecap="round")
        c.add(rect(0, 0, W, H, 18, fill=col),
              f'<g transform="translate(28 26)">{repo_icon}</g>',
              c.T(66, 53, p["repo"], "f8", name_sz, INK),
              rect(W - 28 - pill_w, 30, pill_w, 30, 15, fill="none", stroke=INK, stroke_opacity=.55, stroke_width=1.6),
              c.T(W - 28 - pill_w / 2, 51, "Public", "fm", 14, INK, "middle", fill_opacity=.85))
        for j, ln in enumerate(lines):
            c.add(c.T(30, 108 + j * 30, ln, "f5", dsz, INK, fill_opacity=.88))
        # language pill + tech chips
        lang_w = tw("f7", p["lang"], 17) + 52
        c.add(rect(30, 192, lang_w, 40, 20, fill=INK, fill_opacity=.9), circle(52, 212, 6, fill=col), c.T(66, 218, p["lang"], "f7", 17, TEXT))
        chips = []
        for k, slug in enumerate(reversed(p["tech"])):
            cx_ = W - 30 - 22 - k * 54
            chips.append(f'<g class="bob" style="animation-delay:{-k * .6:.1f}s">{circle(cx_, 212, 22, fill=TEXT)}{circle(cx_, 212, 21.5, fill="none", stroke="#000000", stroke_opacity=.14)}{logo(slug, cx_ - 12, 200, 24)}</g>')
        c.add(g("".join(chips)),
              f'<g transform="skewX(-16)">{rect(40, -10, 90, H + 20, fill="url(#shg)", cls="shn", style=f"animation-delay:{i * .6:.1f}s")}</g>')
        out.append(c)
    return out


# --------------------------------------------------------------------------- link buttons + footer
def card_buttons(D):
    items = [("btn-portfolio", "Portfolio", "netlify", CONFIG["portfolio"]), ("btn-linkedin", "LinkedIn", "linkedin", CONFIG["linkedin"]),
             ("btn-email", "Email", "gmail", "mailto:" + CONFIG["email"]), ("btn-leetcode", "LeetCode", "leetcode", ""),
             ("btn-codechef", "CodeChef", "codechef", ""), ("btn-geeksforgeeks", "GeeksforGeeks", "geeksforgeeks", ""),
             ("btn-hackerrank", "HackerRank", "hackerrank", "")]
    out = []
    for i, (name, label, slug, _) in enumerate(items):
        W, H = 172, 94
        c = Card(name, W, H, label, radius=16)
        col = ACCENTS[i % 4]
        c.defs += [lin_grad("ug", [(0, TANG), (.5, BUTTER), (1, SAGE)], 22, 0, W - 22, 0, user=True),
                   '<filter id="gl" x="-30%" y="-300%" width="160%" height="700%"><feGaussianBlur stdDeviation="3.2"/></filter>']
        c.css += [
            ".gw{animation:gw 3.2s ease-in-out infinite}", kf("gw", [("0%,100%", "opacity:.35"), (50, "opacity:.95")]),
            ".sh{opacity:0;stroke-dasharray:46 200;animation:sh 3.2s linear infinite}", kf("sh", [(0, "opacity:1;stroke-dashoffset:46"), (100, "opacity:1;stroke-dashoffset:-124")]),
            ".bb{animation:bb 4s ease-in-out infinite}", kf("bb", [("0%,100%", "transform:translateY(0)"), (50, "transform:translateY(-2px)")]),
        ]
        lsz = fit("f7", label, 18, W - 24, 13)
        c.add(f'<g class="bb" style="animation-delay:{-i * .4:.1f}s">{circle(W / 2, 34, 21, fill=TEXT)}{circle(W / 2, 34, 20.5, fill="none", stroke="#000000", stroke_opacity=.14)}'
              f'{logo(slug, W / 2 - 13, 21, 26)}</g>',
              c.T(W / 2, 77, label, "f7", lsz, TEXT, "middle"),
              line(22, 87, W - 22, 87, stroke="url(#ug)", stroke_width=3, stroke_linecap="round", stroke_opacity=.5),
              line(22, 87, W - 22, 87, stroke="url(#ug)", stroke_width=6, stroke_linecap="round", filter="url(#gl)", cls="gw"),
              line(22, 87, W - 22, 87, stroke="#FFFFFF", stroke_width=2.4, stroke_linecap="round", stroke_opacity=.9, cls="sh", pathLength=None))
        out.append(c)
    return out


def card_footer(D):
    W, H = 1280, 110
    c = Card("footer", W, H, "Footer")
    text = CONFIG["footer"]
    prompt = "$ "
    sz = 27
    w_all, w_p = tw("fm", prompt + text, sz), tw("fm", prompt, sz)
    wt = tw("fm", text, sz)
    x0 = (W - w_all) / 2
    xt = x0 + w_p
    n = len(text)
    LOOP = 15
    pc = lambda t: t / LOOP * 100  # noqa: E731
    c.css += [
        kf("twf", [(0, "transform:translateX(0px)", "linear"), (pc(.6), "transform:translateX(0px)", f"steps({n},end)"), (pc(6.2), f"transform:translateX({wt:.1f}px)", "linear"),
                   (pc(12.8), f"transform:translateX({wt:.1f}px)", f"steps({n},end)"), (pc(14.0), "transform:translateX(0px)"), (100, "transform:translateX(0px)")]),
        f".tfv,.tfr{{transform:translateX({wt:.1f}px)}}",
        f".tfv{{animation:twf {LOOP}s infinite}}", f".tfr{{animation:twf {LOOP}s infinite,blink 1s infinite}}",
        kf("blink", [("0%,50%", "opacity:1"), ("50.01%,100%", "opacity:0")]),
    ]
    c.add(c.T(x0, 66, prompt, "fm", sz, SAGE), c.T(xt, 66, text, "fm", sz, TEXT),
          rect(xt - 3, 66 - sz - 4, wt + 90, sz * 1.5, fill=BG0, cls="tfv"),
          rect(xt, 66 - sz + 2, sz * .6, sz * .95, 2, fill=TANG, cls="tfr"),
          line(W / 2 - 60, 96, W / 2 + 60, 96, stroke=BORDER, stroke_width=2, stroke_linecap="round"))
    return c


# @@CARDS2@@


# =========================================================================== main
def main():
    only = None
    if "--only" in sys.argv:
        only = set(sys.argv[sys.argv.index("--only") + 1].split(","))
    FONTS.update(load_fonts())
    builders = [(n, globals()[f"card_{n.replace('-', '_')}"]) for n in
                ["header", "about", "stack", "stats", "langs", "streak", "tetris", "activity", "trophies",
                 "achievements", "cp", "projects", "buttons", "footer"] if f"card_{n.replace('-', '_')}" in globals()]
    D = load_data()
    OUT.mkdir(parents=True, exist_ok=True)
    total = 0
    for name, fn in builders:
        if only and name not in only:
            continue
        res = fn(D)
        for c in (res if isinstance(res, list) else [res]):
            svg = c.svg()
            validate(c.name, svg)
            (OUT / f"{c.name}.svg").write_text(svg, encoding="utf8")
            total += len(svg)
            log(f"{c.name:<14} {c.w}x{c.h}  {len(svg) / 1024:6.1f} KB")
    for k, fnt in FONTS.items():
        if fnt.missing:
            log(f"WARNING font {k} lacks glyphs for {sorted(fnt.missing)}")
    log(f"done, {total / 1024:.0f} KB total, static={STATIC}, sample sections={sorted(D['sample'])}")


if __name__ == "__main__":
    main()
