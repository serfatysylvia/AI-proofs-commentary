#!/usr/bin/env python3
"""Build the static website in docs/ from AI-proofs-commentary.tex and site/content.json.

Usage:  python3 site/build.py

The LaTeX file is the source of every commentary and of the introduction:
each \\section{<Name> on <topic>} becomes one page, and the italic paragraph
{\\it ...} that opens a section is shown as the editor's note.  site/content.json
adds what the LaTeX file does not contain: display titles, the commentators'
homepages, links to the AI-generated proofs, and the statements of the results.
A new section without an entry in content.json still gets a page.

Only the Python standard library is needed.
"""
import datetime
import html
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata

ROOT = pathlib.Path(__file__).resolve().parent.parent
TEX = ROOT / "AI-proofs-commentary.tex"
CONTENT = ROOT / "site" / "content.json"
ASSETS = ROOT / "site" / "assets"
OUT = ROOT / "docs"

WARNINGS = []
FIGURES = {}  # LaTeX macro name -> {"src": ..., "alt": ...}, from the "figures" of content.json entries
PDF = None  # file name of the PDF version in docs/, if it could be built


def warn(msg):
    WARNINGS.append(msg)


# --------------------------------------------------------------------------
# LaTeX reading
# --------------------------------------------------------------------------

def strip_comments(s):
    return re.sub(r"(?<!\\)%[^\n]*", "", s)


def group_at(s, i):
    """s[i] == '{'; return (content, index after the closing brace)."""
    assert s[i] == "{", s[i:i + 20]
    depth = 0
    for j in range(i, len(s)):
        c = s[j]
        if c == "\\":
            continue
        if c == "{" and (j == 0 or s[j - 1] != "\\"):
            depth += 1
        elif c == "}" and s[j - 1] != "\\":
            depth -= 1
            if depth == 0:
                return s[i + 1:j], j + 1
    raise ValueError("unbalanced braces near: " + s[i:i + 60])


def command_arg(s, cmd):
    k = s.find(cmd + "{")
    if k < 0:
        return None
    return group_at(s, k + len(cmd))[0]


def read_tex():
    src = strip_comments(TEX.read_text(encoding="utf-8"))
    m = re.search(r"\\begin\{document\}(.*?)\\end\{document\}(.*)", src, re.S)
    if not m:
        sys.exit("no document environment in " + str(TEX))
    body, tail = m.group(1), m.group(2)
    doc = {
        "title": (command_arg(body, "\\title") or "").strip(),
        "author": (command_arg(body, "\\author") or "").strip(),
        "tail": tail.strip(),
    }
    first = re.search(r"\\section\*?\{", body)
    head = body[:first.start()] if first else body
    head = head.split("\\maketitle", 1)[-1]
    head = head.replace("\\tableofcontents", "")
    doc["intro"] = head.strip()
    sections = []
    starts = [mm for mm in re.finditer(r"\\section\*?\{", body)]
    for n, mm in enumerate(starts):
        title, after = group_at(body, mm.end() - 1)
        end = starts[n + 1].start() if n + 1 < len(starts) else len(body)
        text = body[after:end].strip()
        note = ""
        lead = re.match(r"\{\s*\\(it|em|itshape)\b", text)
        if lead:
            note, k = group_at(text, 0)
            note = re.sub(r"^\s*\\(it|em|itshape)\b", "", note).strip()
            text = text[k:].strip()
        sections.append({"tex_title": title.strip(), "note": note, "body": text})
    doc["sections"] = sections
    return doc


# --------------------------------------------------------------------------
# LaTeX -> HTML (the small subset used in the file)
# --------------------------------------------------------------------------

ACCENTS = {'"': "\u0308", "'": "\u0301", "`": "\u0300", "^": "\u0302", "~": "\u0303",
           "=": "\u0304", ".": "\u0307", "c": "\u0327", "u": "\u0306", "v": "\u030C", "H": "\u030B"}


def protect_math(s, store):
    def keep(display):
        def f(m):
            store.append((display, m.group(1)))
            return "\x00%d\x00" % (len(store) - 1)
        return f
    s = re.sub(r"\$\$(.+?)\$\$", keep(True), s, flags=re.S)
    s = re.sub(r"\\\[(.+?)\\\]", keep(True), s, flags=re.S)
    s = re.sub(r"(?<!\\)\$(.+?)(?<!\\)\$", keep(False), s, flags=re.S)
    s = re.sub(r"\\\((.+?)\\\)", keep(False), s, flags=re.S)
    return s


def restore_math(s, store):
    def f(m):
        display, tex = store[int(m.group(1))]
        tex = html.escape(" ".join(tex.split()), quote=False)
        return ("\\[" + tex + "\\]") if display else ("\\(" + tex + "\\)")
    return re.sub(r"\x00(\d+)\x00", f, s)


def replace_braced(s, opener, tag):
    """Replace every '{\\it ...}'-style or '\\emph{...}'-style group by <tag>...</tag>."""
    while True:
        k = s.find(opener)
        if k < 0:
            return s
        if opener.startswith("{"):
            inner, end = group_at(s, k)
            inner = inner[len(opener) - 1:].lstrip()
        else:
            inner, end = group_at(s, k + len(opener) - 1)
        s = s[:k] + "<%s>%s</%s>" % (tag, inner, tag) + s[end:]


def smart_quotes(s):
    s = s.replace("``", "\u201c").replace("''", "\u201d")
    s = re.sub(r"(^|[\s(\[\u2014\u2013/])`", "\\1\u2018", s)
    s = s.replace("`", "\u2018")
    s = re.sub(r'(^|[\s(\[\u2014\u2013/>])"', "\\1\u201c", s)
    s = s.replace('"', "\u201d")
    s = re.sub(r"(^|[\s(\[\u2014\u2013/>])'", "\\1\u2018", s)
    s = s.replace("'", "\u2019")
    return s


def inline(s):
    store = []
    s = protect_math(s, store)
    # accents first (they use ' and " characters)
    s = re.sub(r"\\i\b\s?", "\u0131", s)
    s = re.sub(r"\\([\"'`^~=.])\{?([A-Za-z\u0131])\}?",
               lambda m: unicodedata.normalize("NFC", m.group(2) + ACCENTS[m.group(1)]), s)
    s = re.sub(r"\\([cuvH])\{([A-Za-z])\}|\\([cuvH]) ([A-Za-z])",
               lambda m: unicodedata.normalize("NFC", (m.group(2) or m.group(4)) + ACCENTS[m.group(1) or m.group(3)]), s)
    for lig, rep in (("\ufb00", "ff"), ("\ufb01", "fi"), ("\ufb02", "fl"), ("\ufb03", "ffi"), ("\ufb04", "ffl")):
        s = s.replace(lig, rep)
    # links before escaping
    links = []

    def keep_link(url, text):
        url = re.sub(r"\\([#%_&$])", r"\1", url)
        links.append((url, text))
        return "\x01%d\x01" % (len(links) - 1)
    s = re.sub(r"\\href\{([^}]*)\}\{([^}]*)\}", lambda m: keep_link(m.group(1), m.group(2)), s)
    s = re.sub(r"\\url\{([^}]*)\}", lambda m: keep_link(m.group(1), m.group(1)), s)
    s = html.escape(s, quote=False)
    s = s.replace("\\&amp;", "&amp;")
    for a, b in (("\\#", "#"), ("\\%", "%"), ("\\_", "_"), ("\\$", "$"), ("\\{", "&#123;"), ("\\}", "&#125;")):
        s = s.replace(a, b)
    s = re.sub(r"\\(ldots|dots)\b\s?", "\u2026", s)
    s = re.sub(r"\\S\b\s?", "\u00a7", s)
    s = re.sub(r"\\LaTeX\b", "LaTeX", s)
    s = re.sub(r"\\TeX\b", "TeX", s)
    s = s.replace("\\,", "\u2009").replace("\\-", "").replace("\\ ", " ")
    s = re.sub(r"\\\\(\[[^\]]*\])?", "<br>", s)
    s = re.sub(r"\\(small|med|big)skip\b", "", s)
    s = re.sub(r"\\(noindent|par|newline)\b", "", s)
    for opener, tag in (("{\\it ", "em"), ("{\\em ", "em"), ("{\\bf ", "strong"), ("{\\sl ", "em"),
                        ("\\emph{", "em"), ("\\textit{", "em"), ("\\textbf{", "strong"), ("\\textsl{", "em"),
                        ("\\textsc{", "span"), ("\\textrm{", "span"), ("\\mbox{", "span")):
        s = replace_braced(s, opener, tag)
    s = s.replace("---", "\u2014").replace("--", "\u2013")
    s = s.replace("~", "\u00a0")
    s = smart_quotes(s)
    for cmd in sorted(set(re.findall(r"\\[A-Za-z]+", s))):
        warn("unconverted LaTeX command %s" % cmd)
    s = re.sub(r"(?<!\\)[{}]", "", s)
    s = re.sub(r"\x01(\d+)\x01", lambda m: '<a href="%s">%s</a>' % (
        html.escape(links[int(m.group(1))][0]), html.escape(links[int(m.group(1))][1], quote=False)), s)
    s = " ".join(s.split())
    return restore_math(s, store)


def paragraphs(s, split_lines=False):
    s = re.sub(r"\\(small|med|big)skip\b", "\n\n", s)
    if split_lines:
        s = re.sub(r"\n", "\n\n", s)
    return ["<p>%s</p>" % inline(p) for p in re.split(r"\n\s*\n", s) if p.strip()]


def tex_figure(width, macro):
    """\\drawing{<fraction of the line width>}{\\<macro>} -> <figure>, using the SVG listed in content.json."""
    fig = FIGURES.get(macro)
    if fig is None:
        warn("no figure in content.json for \\drawing{...}{\\%s}" % macro)
        return ""
    try:
        pct = "%g%%" % round(100 * float(width), 1)
    except ValueError:
        pct = "100%"
    return '<figure class="drawing" style="max-width:%s"><img src="assets/%s" alt="%s"></figure>' % (
        pct, esc(fig["src"]), esc(fig.get("alt", "")))


def tex_blocks(s, split_lines=False):
    out, pos = [], 0
    pattern = r"\\begin\{(itemize|enumerate)\}(.*?)\\end\{\1\}|\\drawing\{([^}]*)\}\{\\([A-Za-z]+)\}"
    for m in re.finditer(pattern, s, re.S):
        out += paragraphs(s[pos:m.start()], split_lines)
        if m.group(1):
            out.append(tex_list(m.group(1), m.group(2)))
        else:
            out.append(tex_figure(m.group(3), m.group(4)))
        pos = m.end()
    out += paragraphs(s[pos:], split_lines)
    return "\n".join(out)


def tex_list(env, inner, cls=""):
    tag = "ul" if env == "itemize" else "ol"
    items = [i.strip() for i in re.split(r"\\item\b", inner)[1:] if i.strip()]
    c = ' class="%s"' % cls if cls else ""
    return "<%s%s>\n%s\n</%s>" % (tag, c, "\n".join("<li>%s</li>" % inline(i) for i in items), tag)


def plain(s):
    """LaTeX/Markdown title -> plain text for <title> and meta tags."""
    sup = str.maketrans("0123456789n", "\u2070\u00b9\u00b2\u00b3\u2074\u2075\u2076\u2077\u2078\u2079\u207f")
    sub = str.maketrans("0123456789", "\u2080\u2081\u2082\u2083\u2084\u2085\u2086\u2087\u2088\u2089")
    s = re.sub(r"\^\{?([0-9n]+)\}?", lambda m: m.group(1).translate(sup), s)
    s = re.sub(r"_\{?([0-9]+)\}?", lambda m: m.group(1).translate(sub), s)
    s = re.sub(r"\\mathbb\{(\w+)\}", r"\1", s)
    s = re.sub(r"\\(mathrm|operatorname|text)\{([^}]*)\}", r"\2", s)
    for macro, char in (("\\pi", "\u03c0"), ("\\zeta", "\u03b6"), ("\\nu", "\u03bd"), ("\\ge", "\u2265"),
                        ("\\le", "\u2264"), ("\\varepsilon", "\u03b5"), ("\\infty", "\u221e")):
        s = re.sub(re.escape(macro) + r"(?![A-Za-z])\s*", char, s)
    s = s.replace("$", "")
    s = re.sub(r"<[^>]+>", "", inline(s))
    s = re.sub(r"\\[()\[\]]", "", s)
    return html.unescape(s).replace("\\", "")


# --------------------------------------------------------------------------
# Markdown -> HTML (for content.json fields)
# --------------------------------------------------------------------------

def md_inline(s):
    store = []
    s = protect_math(s, store)
    s = html.escape(s, quote=False)
    s = re.sub(r"`([^`]+)`", r"<code>\1</code>", s)
    s = re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)", lambda m: '<a href="%s">%s</a>' % (m.group(2).replace('"', "%22"), m.group(1)), s)
    s = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s)
    s = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])", r"<em>\1</em>", s)
    s = re.sub(r"(?<!\w)_(?!\s)(.+?)(?<!\s)_(?!\w)", r"<em>\1</em>", s)
    return restore_math(s, store)


def md(s):
    if not s:
        return ""
    out = []
    marker = re.compile(r"^\s*(?:[-*]|\d+[.)])\s+")
    for b in re.split(r"\n\s*\n", s.strip()):
        lines = b.strip().split("\n")
        if marker.match(lines[0]):
            tag = "ol" if re.match(r"^\s*\d", lines[0]) else "ul"
            items = []
            for l in lines:
                if marker.match(l):
                    items.append(marker.sub("", l))
                else:
                    items[-1] += "\n" + l
            out.append("<%s>%s</%s>" % (tag, "".join("<li>%s</li>" % md_inline(i) for i in items), tag))
        elif b.strip().startswith("$$") and b.strip().endswith("$$"):
            out.append(md_inline(b.strip()))
        else:
            out.append("<p>%s</p>" % md_inline("\n".join(lines)))
    return "\n".join(out)


# --------------------------------------------------------------------------
# Page templates
# --------------------------------------------------------------------------

def esc(s):
    return html.escape(s or "", quote=True)


LOCAL_LINKS = """<link rel="preload" href="assets/vendor/fonts/source-serif-4-latin-opsz-normal.woff2" as="font" type="font/woff2" crossorigin>
<link rel="stylesheet" href="assets/vendor/katex/katex.min.css">
<link rel="stylesheet" href="assets/style.css">
<script defer src="assets/vendor/katex/katex.min.js"></script>
<script defer src="assets/vendor/katex/contrib/auto-render.min.js"></script>"""
CDN_LINKS = """<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Inter:wght@100..900&family=Source+Serif+4:ital,opsz,wght@0,8..60,200..900;1,8..60,200..900&display=swap">
<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/katex@0.19.1/dist/katex.min.css">
<link rel="stylesheet" href="assets/style.css">
<script defer src="https://cdn.jsdelivr.net/npm/katex@0.19.1/dist/katex.min.js"></script>
<script defer src="https://cdn.jsdelivr.net/npm/katex@0.19.1/dist/contrib/auto-render.min.js"></script>"""
ASSET_LINKS = LOCAL_LINKS


def head(title, description):
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(title)}</title>
<meta name="description" content="{esc(description)}">
<meta property="og:title" content="{esc(title)}">
<meta property="og:description" content="{esc(description)}">
<meta property="og:type" content="website">
<meta name="theme-color" content="#121d40">
<link rel="icon" href="assets/favicon.svg" type="image/svg+xml">
{ASSET_LINKS}
<script>
document.addEventListener("DOMContentLoaded", function () {{
  if (window.renderMathInElement) renderMathInElement(document.body, {{
    delimiters: [{{left: "\\\\[", right: "\\\\]", display: true}}, {{left: "\\\\(", right: "\\\\)", display: false}}],
    throwOnError: false
  }});
}});
</script>
</head>
<body>
<a class="skip-link" href="#main">Skip to content</a>
"""


def topbar(site):
    return f"""<header class="topbar"><div class="wrap-wide">
  <a class="brand" href="index.html"><img src="assets/favicon.svg" alt="" width="22" height="22">{esc(site["short_title"])}</a>
  <nav aria-label="Site"><a href="index.html#commentaries">Commentaries</a>{f'<a href="{PDF}">PDF</a>' if PDF else ""}<a href="{esc(site["editor_url"])}">{esc(site["editor"])}</a></nav>
</div></header>
"""


def footer(site, updated):
    repo = ""
    if site.get("repo_url"):
        repo = f' · <a href="{esc(site["repo_url"])}">Source</a>'
    pdf = f'<p>The commentaries are also available as a <a href="{PDF}">PDF</a>.</p>' if PDF else ""
    return f"""<footer><div class="wrap-wide">
  <p>{md_inline(site["footer_credit"])}</p>
  {pdf}
  <p>{md_inline(site["footer_summaries"])}</p>
  <p>Last updated {updated}{repo}</p>
</div></footer>
</body>
</html>
"""


def link_list(links):
    rows = []
    for l in links:
        note = f' <span class="ln">({md_inline(l["note"])})</span>' if l.get("note") else ""
        kind = f'<span class="kind">{esc(l["kind"])}</span>' if l.get("kind") else ""
        rows.append(f'<li>{kind}<span><a href="{esc(l["url"])}">{md_inline(l["label"])}</a>{note}</span></li>')
    return '<ul class="links">\n' + "\n".join(rows) + "\n</ul>"


def tag_html(tags):
    return "".join(f'<span class="tag{" alt" if n else ""}">{esc(t)}</span>' for n, t in enumerate(tags))


# --------------------------------------------------------------------------
# Build
# --------------------------------------------------------------------------

def slugify(s):
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def match_entries(doc, content):
    entries = content["commentaries"]
    pages = []
    for n, sec in enumerate(doc["sections"]):
        entry = next((e for e in entries if re.search(e["match"], sec["tex_title"])), None)
        name, _, topic = sec["tex_title"].partition(" on ")
        if entry is None:
            warn("no content.json entry for section: " + sec["tex_title"])
            entry = {"slug": slugify(name), "author": inline(name), "title": topic.strip().capitalize(), "results": []}
        page = dict(entry)
        page.update(sec)
        page.setdefault("title", topic.strip())
        page["number"] = n + 1
        pages.append(page)
    return pages


def render_index(doc, content, pages, updated):
    site = content["site"]
    intro = doc["intro"]
    m = re.search(r"\\begin\{(itemize|enumerate)\}(.*?)\\end\{\1\}", intro, re.S)
    takeaways = ""
    if m:
        before = [p for p in re.split(r"\n\s*\n|\\(?:small|med|big)skip\b", intro[:m.start()]) if p.strip()]
        lead = before.pop() if before else ""
        intro_html = "\n".join("<p>%s</p>" % inline(p) for p in before)
        rest = intro[m.end():].strip()
        takeaways = f"""<section class="takeaways" aria-labelledby="takeaways-h">
  <h2 class="section-title" id="takeaways-h">{esc(site["takeaways_heading"])}</h2>
  <p>{inline(lead)}</p>
  {tex_list(m.group(1), m.group(2))}
</section>
""" + (tex_blocks(rest) if rest else "")
    else:
        intro_html = tex_blocks(intro)

    cards = []
    for p in pages:
        results = [content["results"][r] for r in p.get("results", []) if r in content["results"]]
        headline = p.get("card_text") or (results[0]["headline"] if results else "")
        cards.append(f"""<li><article class="toc-card">
  <span class="num">{p["number"]:02d}</span>
  <span class="who">{esc(p["author"])}</span>
  <h3><a href="{p["slug"]}.html">{md_inline(p["title"])}</a></h3>
  <p class="headline">{md_inline(headline)}</p>
  <div class="tags">{tag_html(p.get("tags", []))}</div>
</article></li>""")

    title = doc["title"] or site["title"]
    body = head(title, site["description"]) + topbar(site) + f"""<section class="hero hero-home"><div class="wrap-wide">
  <p class="kicker">{esc(site["kicker"])}</p>
  <h1>{inline(title)}</h1>
  <p class="lede">{md_inline(site["lede"])}</p>
  <div class="hero-actions">
    <a class="button" href="#commentaries">Read the commentaries <span aria-hidden="true">&darr;</span></a>
    {f'<a class="button secondary" href="{PDF}" download>Download the PDF</a>' if PDF else ""}
    <span class="meta">Collected by <a href="{esc(site["editor_url"])}" style="color:inherit">{esc(doc["author"] or site["editor"])}</a> · {len(pages)} commentaries</span>
  </div>
</div></section>
<main id="main">
  <div class="wrap">
    <section class="intro" aria-labelledby="about-h">
      <h2 class="section-title" id="about-h">About this project</h2>
      {intro_html}
    </section>
    {takeaways}
  </div>
  <section class="toc" id="commentaries" aria-labelledby="toc-h">
    <h2 class="section-title" id="toc-h">The commentaries</h2>
    <ol class="toc-grid">
{chr(10).join(cards)}
    </ol>
  </section>
</main>
""" + footer(site, updated)
    (OUT / "index.html").write_text(body, encoding="utf-8")


def render_page(doc, content, pages, k, updated):
    site, p = content["site"], pages[k]
    total = len(pages)
    results = []
    for rid in p.get("results", []):
        r = content["results"].get(rid)
        if r is None:
            warn(f"{p['slug']}: unknown result id {rid}")
            continue
        results.append(r)
    author = esc(p["author"])
    if p.get("homepage"):
        author = f'<a href="{esc(p["homepage"])}">{author}</a>'
    affil = f' <span class="affil">· {esc(p["affiliation"])}</span>' if p.get("affiliation") else ""

    note = ""
    if p.get("note"):
        note_html = "".join("<p>%s</p>" % inline(x) for x in re.split(r"\n\s*\n", p["note"]) if x.strip())
        note = f"""<aside class="panel note" aria-label="Editor's note">
  <h2>Editor's note</h2>
  {note_html}
</aside>"""

    sources = ""
    if p.get("ai_proof_links"):
        jump = '<p class="jump"><a href="#result">What is proved <span aria-hidden="true">&darr;</span></a></p>' if results else ""
        sources = f"""<section class="panel" aria-labelledby="src-h">
  <h2 id="src-h">{esc(p.get("sources_heading", "The AI-generated proof"))}</h2>
  {link_list(p["ai_proof_links"])}
  {jump}
</section>"""

    original = ""
    if p.get("original_from_tail") and doc["tail"]:
        lang = p.get("original_lang", "fr")
        original = f"""<details class="original" lang="{esc(lang)}">
  <summary>{esc(p.get("original_label", "Original text"))}</summary>
  {tex_blocks(doc["tail"])}
</details>"""

    res_html = ""
    if results:
        cards = []
        for r in results:
            cards.append(f"""<article class="result">
  <h3>{md_inline(r["title"])}</h3>
  <p class="headline">{md_inline(r["headline"])}</p>
  <div class="statement">{md(r["statement_md"])}</div>
  <div class="context">{md(r.get("context_md", ""))}</div>
</article>""")
        res_html = f"""<section class="results" id="result" aria-labelledby="res-h">
  <h2 class="section-title" id="res-h">What is proved</h2>
  {chr(10).join(cards)}
  <p class="fineprint">{md_inline(site["result_fineprint"])}</p>
</section>"""

    related = ""
    if p.get("related_links"):
        related = f"""<section class="panel" aria-labelledby="rel-h">
  <h2 id="rel-h">Related reading</h2>
  {link_list(p["related_links"])}
</section>"""

    nav = []
    if k > 0:
        q = pages[k - 1]
        nav.append(f'<a class="prev" href="{q["slug"]}.html"><span class="dir">&larr; Previous</span><span class="t">{md_inline(q["title"])}</span><span class="w">{esc(q["author"])}</span></a>')
    if k + 1 < total:
        q = pages[k + 1]
        nav.append(f'<a class="next" href="{q["slug"]}.html"><span class="dir">Next &rarr;</span><span class="t">{md_inline(q["title"])}</span><span class="w">{esc(q["author"])}</span></a>')

    title_plain = f'{plain(p["author"])} · {plain(p["title"])}'
    desc = f'{plain(p["author"])} on {plain(p["title"])}. ' + (plain(results[0]["headline"]) if results else "")
    body = head(f"{title_plain} · {site['short_title']}", desc) + topbar(site) + f"""<section class="hero hero-page"><div class="wrap">
  <p class="crumbs"><a href="index.html#commentaries">&larr; All commentaries</a></p>
  <p class="kicker">Commentary {p["number"]:02d} of {total:02d}</p>
  <h1>{md_inline(p["title"])}</h1>
  <p class="byline">{author}{affil}</p>
</div></section>
<main id="main"><div class="wrap">
  {note}
  {sources}
  <h2 class="section-title">Commentary</h2>
  <article class="commentary">
    {tex_blocks(p["body"], p.get("split_lines", False))}
  </article>
  {original}
  {res_html}
  {related}
  <nav class="pager" aria-label="Commentaries">{"".join(nav)}</nav>
</div></main>
""" + footer(site, updated)
    (OUT / f'{p["slug"]}.html').write_text(body, encoding="utf-8")


def build_pdf():
    """Compile the LaTeX file into docs/.  Falls back to a PDF kept next to the .tex file."""
    name = TEX.stem + ".pdf"
    if shutil.which("pdflatex"):
        env = dict(os.environ, FORCE_SOURCE_DATE="1")
        try:  # date the PDF by the last commit of the .tex file, so rebuilding does not change it
            env["SOURCE_DATE_EPOCH"] = subprocess.run(["git", "log", "-1", "--format=%ct", "--", TEX.name], cwd=ROOT,
                                                      capture_output=True, text=True).stdout.strip() or str(int(TEX.stat().st_mtime))
        except OSError:
            env["SOURCE_DATE_EPOCH"] = str(int(TEX.stat().st_mtime))
        with tempfile.TemporaryDirectory() as tmp:
            ok = True
            for _ in range(2):  # twice, for the table of contents
                r = subprocess.run(["pdflatex", "-interaction=nonstopmode", "-halt-on-error", "-output-directory", tmp,
                                    "-jobname", TEX.stem, r"\pdftrailerid{}\input{%s}" % TEX.name],
                                   cwd=ROOT, env=env, capture_output=True, text=True)
                if r.returncode != 0:
                    ok = False
                    warn("pdflatex failed; see the log:\n" + "\n".join(l for l in r.stdout.splitlines() if l.startswith("!"))[:2000])
                    break
            if ok:
                shutil.copy(pathlib.Path(tmp) / name, OUT / name)
                return name
    if (ROOT / name).exists():
        shutil.copy(ROOT / name, OUT / name)
        return name
    warn("no PDF version: install pdflatex, or put %s next to the .tex file" % name)
    return None


FAVICON = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">
<rect width="64" height="64" rx="14" fill="#23397e"/>
<g fill="#ffffff"><circle cx="20" cy="42" r="6"/><circle cx="44" cy="42" r="6"/></g>
<circle cx="32" cy="21.2" r="6" fill="#52c3b6"/>
</svg>
"""


def main():
    """Options: --out DIR (default docs/); --cdn loads KaTeX and the fonts from public CDNs
    instead of the self-hosted copies (for previews where only the pages are uploaded)."""
    global OUT, ASSET_LINKS, PDF
    args = sys.argv[1:]
    if "--out" in args:
        OUT = pathlib.Path(args[args.index("--out") + 1]).resolve()
    cdn = "--cdn" in args
    content = json.loads(CONTENT.read_text(encoding="utf-8"))
    doc = read_tex()
    for e in content["commentaries"]:
        FIGURES.update(e.get("figures", {}))
    pages = match_entries(doc, content)
    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir()
    if cdn:
        ASSET_LINKS = CDN_LINKS
        (OUT / "assets").mkdir()
        css = (ASSETS / "style.css").read_text(encoding="utf-8")
        css = re.sub(r"@font-face \{.*?\}\n", "", css, flags=re.S)
        (OUT / "assets" / "style.css").write_text(css, encoding="utf-8")
        if (ASSETS / "figures").exists():
            shutil.copytree(ASSETS / "figures", OUT / "assets" / "figures")
    else:
        shutil.copytree(ASSETS, OUT / "assets")
    (OUT / "assets" / "favicon.svg").write_text(FAVICON, encoding="utf-8")
    (OUT / ".nojekyll").write_text("", encoding="utf-8")
    PDF = build_pdf()
    updated = datetime.date.today().strftime("%-d %B %Y")
    render_index(doc, content, pages, updated)
    for k in range(len(pages)):
        render_page(doc, content, pages, k, updated)
    print(f"built {len(pages)} commentary pages + index into {OUT}")
    for w in sorted(set(WARNINGS)):
        print("warning:", w)


if __name__ == "__main__":
    main()
