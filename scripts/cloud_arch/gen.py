#!/usr/bin/env python3
"""Builder for /azure, /aws, /gcp (run: python scripts/cloud_arch/gen.py). Takes the shell (base CSS, generated blocks)
from azure-storage-redundancy/index.html; build_article_links.py then refreshes the blocks."""
import json, re, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from assets import CSS
from topo import TOPO
import build_arch
from spec import SPEC
from data import CATS, ATLAS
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


def unique_services(slug):
    seen = set()
    for key, *_ in CATS:
        for short, full, desc in ATLAS[slug][key]:
            if "retired" in full or "Partner" in full:
                continue
            seen.add(full)
    return len(seen)


CLOUDN = {"azure": "Azure", "aws": "AWS", "gcp": "Google Cloud"}


def prose(slug, P):
    T, c = TOPO[slug], CLOUDN[slug]
    n = unique_services(slug)
    ex = T["company"].split(" on ")[0]
    exl = ex[0].lower() + ex[1:]
    P = dict(P)
    P["sub"] = f"{n} {c} services in one network diagram of {exl}, drawn the way Microsoft Learn draws reference architectures"
    P["desc"] = f"{T['company']}: a top-to-bottom network diagram of {n} {c} services, from customers and the global edge through the hub and spoke networks, private endpoints, data, IoT, AI and analytics to security, monitoring and a second Indian region, with every connection drawn."
    P["ogdesc"] = f"{n} {c} services in one network diagram of {exl}, every connection drawn, in an Indian region."
    P["twdesc"] = f"{T['company']}: {n} services in one network diagram, every connection drawn. By Manzill Surolia."
    # desktop: two lines above the diagram; the rest of the explanation sits in the note under it
    P["lede"] = f"{T['fact']} The diagram below imagines how a {T['short']} like it could use {n} {c} services in {P['where']}."
    P["note"] = (f"Illustrative only: how an app like this could use these services, not the company&rsquo;s actual architecture. "
                 f"Drawn top to bottom like a Microsoft Learn reference architecture: {P['hub']}. "
                 "{n_links} connections, each drawn once, with " + c + "&rsquo;s official architecture icons; on a computer, hover over a service to see what it does. "
                 "The same kind of diagram, for a different app, is on the pages for " + " and ".join(f'<a href="/{o}">{CLOUDN[o]}</a>' for o in CLOUDN if o != slug) + ".")
    links = json.load(open(Path(__file__).parent / "learn_links.json"))[slug]
    P["sources"] += " Checked against Microsoft Learn: " + ", ".join(f'<a href="{u}">{t}</a>' for t, u in links) + "."
    return P


def page(slug):
    P = prose(slug, PAGES[slug])
    svgs, n_links = build_arch.build(slug)
    title = P["title"]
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
        "about": [P["cloud"], "Cloud architecture", "Network diagram", "Hub and spoke network", "Private endpoints", "Disaster recovery"],
    }
    def ld(o):
        return "    <script type=\"application/ld+json\">\n    " + json.dumps(o, indent=2, ensure_ascii=False).replace("\n", "\n    ") + "\n    </script>"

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
        <a class="tab" href="#sources">Sources</a>
      </nav>

      <div class="layout">
        <article class="content">

          <section id="overview">
            <p class="lede">{P['lede']}</p>
          </section>

          <section id="architecture">
            <figure class="ar-svg">{svgs['wide']}{svgs['narrow']}</figure>
            <p class="ar-note">{P['note'].replace('{n_links}', str(n_links))}</p>
            <p class="ar-region">{P['why_region']}</p>
          </section>

          <section id="sources">
            <div class="section-head"><h2>Sources</h2></div>
            <p class="method">{P['sources']}</p>
          </section>

          {related}
        </article>

        {allpages}
      </div>
    </main>

    {animate_js}
</body>
</html>
"""
    return html


for slug in ("azure", "aws", "gcp"):
    d = ROOT / slug
    d.mkdir(exist_ok=True)
    (d / "index.html").write_text(page(slug))
    print("wrote", d / "index.html", unique_services(slug))
