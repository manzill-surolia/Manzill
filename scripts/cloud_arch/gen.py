#!/usr/bin/env python3
"""Builder for /azure, /aws, /gcp (run: python scripts/cloud_arch/gen.py). Takes the shell (base CSS, generated blocks)
from azure-storage-redundancy/index.html; build_article_links.py then refreshes the blocks."""
import json, re, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from assets import CSS, JS
from topo import TOPO, COLORS, GROUPS
import build_arch
from spec import SPEC
from data import CATS, ATLAS, EQUIV, NAMES
from pages import PAGES

ROOT = Path(__file__).resolve().parents[2]
TPL = (ROOT / "azure-storage-redundancy/index.html").read_text()
DATE = "2026-12-19"


def between(s, a, b, inclusive=True):
    i = s.index(a); j = s.index(b, i) + len(b)
    return s[i:j] if inclusive else s[i + len(a):j - len(b)]


base_css = TPL[TPL.index("<style>") + len("<style>"):TPL.index("/* AZ-STORAGE")]
links_css = between(TPL, "/* ARTICLE-LINKS", "/* /ARTICLE-LINKS */")
pagescale = between(TPL, "<!--PAGESCALE-->", "<!--/PAGESCALE-->")
topbar = between(TPL, "<!--TOPBAR-->", "<!--/TOPBAR-->")
related = between(TPL, "<!--RELATED-->", "<!--/RELATED-->")
allpages = between(TPL, "<!--ALLPAGES-->", "<!--/ALLPAGES-->")
m = re.search(r"</main>\s*(<script>.*?</script>)", TPL, re.S)
animate_js = m.group(1)


def esc_attr(s):
    return s.replace("&", "&amp;").replace('"', "&quot;").replace("&amp;", "&amp;", 0)


def atlas_html(slug):
    out = []
    for i, (key, name, col, icon) in enumerate(CATS):
        items = ATLAS[slug][key]
        lis = "\n".join(
            f'                  <li data-s="{short}"><b>{full}</b> &mdash; {desc}</li>' for short, full, desc in items)
        name_html = name.replace("+", "&amp;").replace("&amp;", "+") if False else name
        out.append(
            f'              <div class="al-cat" id="fam-{key}" style="--c:{col}">\n'
            f'                <h3>{name}</h3>\n                <ul>\n{lis}\n                </ul>\n              </div>')
    return "\n".join(out)


def unique_services(slug):
    seen = set()
    for key, *_ in CATS:
        for short, full, desc in ATLAS[slug][key]:
            if "retired" in full or "Partner" in full:
                continue
            seen.add(full)
    return len(seen)


ROWS = [
    ("Data &amp; who can access it", "yyyyy"),
    ("Application code", "yyyyp"),
    ("Scaling &amp; capacity", "ysspp"),
    ("Runtime &amp; middleware", "yyppp"),
    ("Operating system &amp; patches", "yyppp"),
    ("Virtualisation &amp; host network", "ypppp"),
    ("Physical servers &amp; building", "ypppp"),
]
LBL = {"y": "You", "p": "Provider", "s": "Shared"}


def models_html(P):
    ex = P["models_ex"]
    heads = [("On-premises", "your own server room"), ("IaaS", ex[0]), ("PaaS", ex[1]), ("Serverless", ex[2]), ("SaaS", ex[3])]
    cells = ['                <div class="h"></div>'] + [f'                <div class="h">{h}<small>{s}</small></div>' for h, s in heads]
    for r, (label, pat) in enumerate(ROWS):
        cells.append(f'                <div class="rl">{label}</div>')
        for c, k in enumerate(pat):
            cells.append(f'                <div class="c {k}" style="--d:{(c * 0.09 + r * 0.04):.2f}s">{LBL[k]}</div>')
    return "\n".join(cells)


def equiv_html(slug):
    others = [s for s in ("azure", "aws", "gcp") if s != slug]
    order = [slug] + others
    head = "<th>Job</th>" + "".join(f'<th{" class=\"own\"" if s == slug else ""}>{NAMES[s]}</th>' for s in order)
    rows, last = [], None
    catname = {k: n for k, n, _, _ in CATS}
    catcol = {k: c for k, _, c, _ in CATS}
    for cat, job, names in EQUIV:
        if cat != last:
            rows.append(f'                  <tr class="grp" style="--c:{catcol[cat]}"><td colspan="4">{catname[cat]}</td></tr>')
            last = cat
        tds = "".join(f'<td{" class=\"own\"" if s == slug else ""}>{names[s]}</td>' for s in order)
        rows.append(f"                  <tr><td>{job}</td>{tds}</tr>")
    return head, "\n".join(rows)


NET_PHRASE = {"azure": "a hub and spoke virtual networks with subnets, and private endpoints to the platform services",
              "aws": "VPCs with subnets joined by a Transit Gateway hub, and gateway and interface VPC endpoints",
              "gcp": "a Shared VPC host project with service projects, private services access and Private Google Access"}
CLOUDN = {"azure": "Azure", "aws": "AWS", "gcp": "Google Cloud"}
REGN = {"azure": "Azure&rsquo;s Central India region in Pune", "aws": "the Asia Pacific (Mumbai) region", "gcp": "the asia-south1 region in Mumbai"}


def prose(slug, P):
    T, c = TOPO[slug], CLOUDN[slug]
    n = unique_services(slug)
    others = " and ".join(v for k, v in CLOUDN.items() if k != slug)
    ex = T["company"].split(" on ")[0]
    exl = ex[0].lower() + ex[1:]
    P = dict(P)
    nfl = len(SPEC[slug]["flows"])
    word = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve"][nfl]
    P["sub"] = f"Every {c} service on this page wired into one network diagram of {exl}, with its {others} names"
    P["desc"] = f"{T['company']}: a top-to-bottom network diagram of {n} {c} services, from customers and the global edge through the hub network, app, data, IoT, analytics and AI tiers to shared security and a second Indian region, with {word} animated flows and the {others} name for each service."
    P["ogdesc"] = f"{n} {c} services in one network diagram of {exl}, with {word} flows moving through it one at a time, and the {others} equivalent of each service."
    P["twdesc"] = f"{T['company']}: {n} services in one animated network diagram, who manages what, and {others} equivalents. By Manzill Surolia."
    P["lede"] = re.sub(r"This page .*$", f"This page wires {n} of them into one network diagram of {exl}, running in {REGN[slug]}, and moves {word} flows of requests and data through it.", P["lede"])
    P["scenario"] = (f"{T['fact']} The diagram below imagines how a {T['short']} like it could use every service on this page, laid out top to bottom the way architects draw a network. "
                     "Customers, partners and teams sit outside, with the global services below them. Inside the region come the hub network, the spoke networks with their subnets, the platform services reached through private endpoints, and the security, monitoring and DevOps services; a copy sits in a second Indian region. "
                     "Every service is connected. One flow at a time runs through it, starting with what a customer does: pick a flow to follow its numbered steps, click any service to see what it does, or show all connections at once.")
    for k in ("why_region", "models_intro", "sources", "atlas_read"):
        P[k] = P[k].replace("RangKart&rsquo;s choice", "the company&rsquo;s choice").replace("RangKart is fictional.", "The architecture is illustrative.").replace("RangKart has to patch", "the app team has to patch").replace("RangKart", "the company")
    P["sources"] = P["sources"].replace("nine flows", f"{word} flows") + T["sources_extra"]
    links = json.load(open(Path(__file__).parent / "learn_links.json"))[slug]
    P["sources"] += " Checked against Microsoft Learn: " + ", ".join(f'<a href="{u}">{t}</a>' for t, u in links) + "."
    P["security"] = [s.replace("used in the website order flow above", "used in the first flow above") for s in P["security"]]
    return P


def page(slug):
    P = prose(slug, PAGES[slug])
    svgs, ajs, flist = build_arch.build(slug)
    n_serv = unique_services(slug)
    title = P["title"]
    others = [NAMES[s] for s in ("azure", "aws", "gcp") if s != slug]
    eq_tab = f"{others[0]} &amp; {others[1]} names"
    head, eqrows = equiv_html(slug)
    url = f"https://www.manzill.com/{slug}"
    person = {
        "@context": "https://schema.org", "@type": "Person", "@id": "https://www.manzill.com/#person",
        "name": "Manzill Surolia", "url": "https://www.manzill.com/manzill-surolia",
        "image": "https://www.manzill.com/manzill-og.png", "jobTitle": "Cyber Security & GRC Professional",
        "knowsAbout": ["Cyber Security", "Cloud Security", "Cloud Architecture", P["cloud"], "Governance, Risk & Compliance"],
        "sameAs": ["https://in.linkedin.com/in/manzill", "https://github.com/manzill-surolia", "https://x.com/Manzill", "https://news.manzill.com/", "https://advocate.manzill.com/"],
    }
    author = {"@type": "Person", "@id": "https://www.manzill.com/#person", "name": "Manzill Surolia", "url": "https://www.manzill.com/manzill-surolia"}
    article = {
        "@context": "https://schema.org", "@type": ["Article", "TechArticle"], "headline": title,
        "description": P["desc"], "author": author, "publisher": author,
        "datePublished": DATE, "dateModified": DATE, "articleSection": "Cloud",
        "keywords": P["keywords"], "image": f"{url}/og.png", "mainEntityOfPage": url,
        "about": [P["cloud"], "Cloud architecture", "Cloud services", "Shared responsibility model", "Autoscaling", "Disaster recovery"],
    }
    def ld(o):
        return "    <script type=\"application/ld+json\">\n    " + json.dumps(o, indent=2, ensure_ascii=False).replace("\n", "\n    ") + "\n    </script>"

    takeaways = "\n".join(f"              <li>{t}</li>" for t in P["takeaways"])
    security = "\n".join(f"            <p>{t}</p>" for t in P["security"])
    reg = P["regions"]
    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <meta name="robots" content="index, follow">
    <meta name="theme-color" content="#0e3a5f">

    <title>{title} | Manzill Surolia</title>
    <meta name="description" content="{P['desc']}">
    <meta name="keywords" content="{P['keywords']}">
    <meta name="author" content="Manzill Surolia">

    <link rel="canonical" href="{url}">
    <link rel="icon" href="/favicon.svg" type="image/svg+xml">
    <link rel="icon" type="image/png" sizes="512x512" href="/icon.png">
    <link rel="apple-touch-icon" href="/icon.png">

    <!-- Open Graph -->
    <meta property="og:type" content="article">
    <meta property="og:site_name" content="Manzill Surolia">
    <meta property="og:locale" content="en_US">
    <meta property="og:title" content="{title}">
    <meta property="og:description" content="{P['ogdesc']}">
    <meta property="og:url" content="{url}">
    <meta property="og:image" content="{url}/og.png">
    <meta property="og:image:width" content="1200">
    <meta property="og:image:height" content="630">
    <meta property="og:image:type" content="image/png">
    <meta property="og:image:alt" content="{title}">

    <!-- Twitter Card -->
    <meta name="twitter:card" content="summary_large_image">
    <meta name="twitter:title" content="{title}">
    <meta name="twitter:description" content="{P['twdesc']}">
    <meta name="twitter:image" content="{url}/og.png">
    <meta name="twitter:image:alt" content="{title}">

    <!-- Fonts: Inter (modern UI) with system fallback -->
    <link rel="preconnect" href="https://fonts.googleapis.com">
    <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
    <link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800;900&display=swap">

    <script>document.documentElement.classList.add('js');</script>

    {pagescale}

    <style>{base_css}{CSS.strip()}
{links_css}
    </style>
{ld(person)}
{ld(article)}
</head>
<body>

    <main>
      <section class="hero">
        {topbar}
        <h1>{title}</h1>
        <p class="sub">{P['sub']}</p>
      </section>

      <nav class="tabs" aria-label="Sections">
        <a class="tab" href="#overview">Overview</a>
        <a class="tab" href="#architecture">Network diagram</a>
        <a class="tab" href="#services">What each service does</a>
        <a class="tab" href="#models">Who runs what</a>
        <a class="tab" href="#equivalents">{eq_tab}</a>
        <a class="tab" href="#security">Security services</a>
        <a class="tab" href="#bottom-line">Bottom line</a>
      </nav>

      <div class="layout">
        <article class="content">

          <section id="overview">
            <div class="stat-grid animate">
              <div class="stat"><span class="num">10</span><span class="lbl">service families, from compute to integration</span></div>
              <div class="stat"><span class="num">{n_serv}</span><span class="lbl">services, all in one diagram</span></div>
              <div class="stat"><span class="num">{len(SPEC[slug]["flows"])}</span><span class="lbl">flows, played one at a time; 4 start with a customer</span></div>
              <div class="stat"><span class="num">1</span><span class="lbl">connected network: no service left unlinked</span></div>
              <div class="stat"><span class="num">2</span><span class="lbl">regions: {P['stat_regions']}</span></div>
            </div>
            <p class="lede">{P['lede']}</p>
          </section>

          <section id="architecture">
            <div class="section-head"><h2>1 &middot; Network Diagram, Every Service</h2></div>
            <p>{P['scenario']}</p>
            <div class="arch" id="arch">
              <div class="ar-ui">
                <div class="ar-bar" role="group" aria-label="Flows"></div>
                <div class="ar-cap" aria-live="polite"></div>
              </div>
              <figure class="ar-svg">{svgs['wide'][0]}{svgs['narrow'][0]}</figure>
              <p class="ar-note">Illustrative only: how an app like this could use the services on this page, not the company&rsquo;s actual architecture. Laid out like Microsoft Learn&rsquo;s reference diagrams: {NET_PHRASE[slug]}, with {CLOUDN[slug]}&rsquo;s official architecture icons.</p>
              <ol class="ar-list">
{flist}
              </ol>
              <script type="application/json" id="arch-data">{ajs}</script>
            </div>
            <p>{P['atlas_read']}</p>
            <p>{P['why_region']}</p>
          </section>

          <section id="services">
            <div class="section-head"><h2>2 &middot; What Each Service Does</h2></div>
            <p>{P['atlas_intro']}</p>
            <div class="svc-grid">
{atlas_html(slug)}
            </div>
          </section>

          <section id="models">
            <div class="section-head"><h2>3 &middot; Who Runs What</h2></div>
            <p>{P['models_intro']}</p>
            <div class="rg-wrap">
              <div class="rgrid animate" role="table" aria-label="Who manages each layer, from on-premises to SaaS">
{models_html(P)}
              </div>
            </div>
            <div class="rg-key"><span class="y">You run it</span><span class="s">Shared: you set the rules, the provider supplies it</span><span class="p">The provider runs it</span></div>
          </section>

          <section id="equivalents">
            <div class="section-head"><h2>4 &middot; The Same Jobs on {others[0]} and {others[1]}</h2></div>
            <p>{P['equiv_intro']}</p>
            <div class="table-wrap animate">
              <table class="data-table">
                <thead><tr>{head}</tr></thead>
                <tbody>
{eqrows}
                </tbody>
              </table>
            </div>
          </section>

          <section id="security">
            <div class="section-head"><h2>5 &middot; Security Services</h2></div>
{security}
          </section>

          <section id="bottom-line">
            <div class="section-head"><h2>Bottom line</h2></div>
            <ul class="takeaways">
{takeaways}
            </ul>
            <p class="method">{P['sources']}</p>
          </section>

          {related}
        </article>

        {allpages}
      </div>
    </main>

    {animate_js}
{JS.rstrip()}
</body>
</html>
"""
    return html


for slug in ("azure", "aws", "gcp"):
    d = ROOT / slug
    d.mkdir(exist_ok=True)
    (d / "index.html").write_text(page(slug))
    print("wrote", d / "index.html", unique_services(slug))
