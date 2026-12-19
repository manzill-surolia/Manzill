# AGENTS.md

Orientation for AI agents (and humans) working in this repository. Start here.

## Project overview

**`www.manzill.com`** — the personal site of Manzill Surolia. It is a **static website served
directly from this repo by GitHub Pages** (custom domain via `CNAME`). There is **no server, no
build framework, and no runtime secrets in any page**: the `.html` files in the repo *are* the
site.

Everything is hand-authored HTML/CSS, plus a few helper scripts (sitemap, article links, OG
images). The live Hindi Jaipur breaking-news page that used to be generated here (`/breaking`,
a Python + Groq pipeline) **moved to news.manzill.com/breaking** — the `manzill-surolia/News`
repo — in Dec 2026, with its code, workflows, state and archive. `breaking/` here now holds only
redirect stubs; work on /breaking happens in the News repo.

## Repository layout

| Path | Route | What it is |
|------|-------|-----------|
| `index.html` | `/` | Homepage — cybersecurity portfolio ("Regulatory Controls, Decoded"), links to the research series. |
| `choosing-a-security-framework/` | `/choosing-a-security-framework` | Article: "Choosing a Security Framework: 10 Frameworks, One Decision". |
| `iso-27001-2022/` | `/iso-27001-2022` | Article: "ISO 27001:2022 Controls, Audited" — the first of the **Regulations series** (below): what ISO 27001 is, its 123 controls counted, and (section `#from-2013`) what changed from the 2013 edition. The separate "ISO 27001:2013 → 2022, Quantified" article was folded into that section on 25 Nov 2026 and deleted; `/iso-27001-2013-2022` is a 404 by the owner's choice. `iso-27001-2022-controls/` is a redirect stub to `/iso-27001-2022`. |
| `cybersecurity-tooling-landscape/` | `/cybersecurity-tooling-landscape` | Article: "Cybersecurity Tooling Landscape, Mapped". |
| `azure/`, `aws/`, `gcp/` | `/azure`, `/aws`, `/gcp` | Cloud articles "Azure Architecture", "AWS Architecture", "Google Cloud Architecture" (Dec 2026): **one diagram with every service** (10 families as bands, Security and DevOps as side rails on desktop) and **nine flows moving through it at once** (four start from a customer action: website, app, assistant chat, phone call; five behind the scenes), built on load with no delay from the page's `#arch-data` JSON; then every service's one-liner, a who-runs-what grid and a three-cloud equivalents table. Every service must sit on at least one flow. The three pages share the same CSS and script (`/* CLOUD-ARCH */`, plus `/* CLOUD-ARCH-WIDE */` after the ARTICLE-LINKS block); change all three together. Without JavaScript the flow and service lists show. |
| `<slug>/` (37 more folders, e.g. `grc-decoded/`, `ai-glossary/`, `dpdp-gdpr-iso-27701/`) | `/<slug>` | The other cyber-security and AI articles. The authoritative list, with titles, descriptions and nav groups, is `PAGES` / `NAV_GROUPS` in `scripts/build_article_links.py`. |
| `jaipur-news/` | `/jaipur-news` | Static Jaipur/Rajasthan news landing page (SEO). |
| `jaipur-properties/` | `/jaipur-properties` | Static Jaipur real-estate landing page (SEO). |
| `breaking/` | `/breaking` | **Redirect stubs only** (Dec 2026): /breaking moved to `news.manzill.com/breaking` (News repo). The live page, `archive/` and every dated `2026/MM/DD/` page are ~1 KB stubs (noindex + canonical + meta refresh + `location.replace`, keeping `?query#hash`) to the same path there; `rss.xml` is a one-item feed pointing at the new feed. Don't add pages here. |
| `scripts/` | — | `build_sitemap.py` (the sitemap generator), `build_article_links.py` (the shared top bar, "All pages" sidebar and "Related pages" cards on the cyber-security pages), `check_internal_links.py` (the links between articles: checks every internal link and `#section`, the per-article floors, and lists topic mentions not yet linked), `build_og_images.py` + `og/card.html` (the per-article link-preview card generator), `regulation_stats.py` (the numbers for a Regulations-series article, read from a checkout of the Compliance data repo), `tests/` (unit tests for `build_sitemap.py`), and `requirements.txt` (stdlib only; just `tzdata`). |
| `.github/workflows/` | — | `sitemap.yml` (also checks pull requests: sitemap tests + determinism), `links.yml`. |
| `sitemap/` | `/sitemap` | The HTML sitemap: every page's title, linked, with its one-line description and last-updated date, grouped like the nav (nothing else: no Jaipur pages, no AI sites). **Generated** by `build_sitemap.py` (CI keeps it current); never edit by hand. Linked from every page's top bar; it has **no top bar of its own** (the owner had it removed, Dec 2026: the page is itself the list of pages). |
| `CNAME`, `robots.txt`, `sitemap.xml`, `favicon.svg`, `icon.png`, `manzill-og.png` | — | Domain, crawler rules, sitemap (auto-generated), assets. |

## How it builds & deploys

- **Static pages:** no build step — GitHub Pages serves the committed files from the default
  branch (`main`) at `www.manzill.com`. Editing an `.html` file and merging to `main` publishes it.
- **The generators run in CI and commit their output:**
  - `scripts/build_sitemap.py` → `.github/workflows/sitemap.yml` (push to any `**/index.html` or
    to `build_article_links.py`, daily cron, or dispatch; on a pull request that changes the
    generator it runs `scripts/tests/` and fails if the committed `sitemap.xml` or
    `sitemap/index.html` differs from a fresh build, committing nothing). Auto-discovers routes (**any folder containing `index.html`**;
    `EXCLUDE_DIRS = {.github, scripts, docs, node_modules}`, `REDIRECT_SLUGS` — retired paths that
    now hold a redirect stub — and `UNLISTED_SLUGS`, live pages deliberately left out) and rewrites
    the root `sitemap.xml`; per-route `changefreq`/`priority` come from the `META` dict, `lastmod`
    from each page's last git commit date. The same run writes the HTML sitemap
    `sitemap/index.html` (`/sitemap`, `render_sitemap_html`): pages in `PAGES` grouped by
    `NAV_GROUPS` and nothing else (live pages outside the nav, e.g. the Jaipur landing pages,
    stay in `sitemap.xml` only; the owner had the "More pages" and "AI sites" cards removed,
    Dec 2026); it reuses the shared CSS and page zoom from `build_article_links.py`, but not the top bar. **Run it from a
    full clone** — a shallow checkout makes every `lastmod` collapse to the clone date, which is why
    the workflow uses `fetch-depth: 0`. In a PR that changes it, commit the pages first, then run it
    and commit again until a rerun on a clean tree changes nothing.
  - `scripts/build_og_images.py` — **local/manual** generator (like the sitemap; not wired into
    CI). Renders `scripts/og/card.html` per article via the pre-installed headless Chromium and
    writes `<slug>/og.png` (1200×630). Run it after adding or renaming an article, then commit the
    PNGs. See "Working on the site" below.

## Working on the site

- **Add a new page:** create `your-slug/index.html`. The sitemap picks it up automatically on the
  next `sitemap.yml` run (add an entry to `META` in `build_sitemap.py` if you want non-default
  `changefreq`/`priority`; otherwise it uses `DEFAULT_META = weekly/0.8`).
- **Shared blocks on the cyber-security pages** (the homepage and every article) are generated by
  `scripts/build_article_links.py`, between anchors: `<!--TOPBAR-->` (one row above the `<h1>`:
  on phones and tablets a "☰ All pages" drop-down menu, then "Cyber security analysis" linking to the
  homepage, then LinkedIn, GitHub, "About Manzill Surolia" and "Sitemap" (`/sitemap`); no date.
  On desktop (`WIDE_MQ`) the row has, its right edge lined up with the article column's, an
  animated, borderless link to the owner's **Matching Controls** tool (`SHOWCASE_URL`,
  manzill-surolia.github.io/Matching-Controls, same tab, always); it is hidden below that.
  **Under 768px only the menu and "Cyber security analysis" show** — the owner wants the phone
  header one thin row, and the full row needs about 740px. **No links to the owner's AI sites**:
  the owner had them removed from the top bar, and from `/sitemap` too),
  `<!--ALLPAGES-->` (the "All pages" **navigation**, grouped by topic per `NAV_GROUPS`, always
  placed right after `</article>` inside `.layout`, shown only on wide screens as a sticky 330px
  **left-hand column** (CSS `order: -1`); it also carries the shared script: scroll-spy that highlights the section
  tab being read, a fade-in for `.section-head` sub-headers, skipped under reduced motion, and
  **auto-centring of the list**: on load the column (and the phone ☰ menu when opened) scrolls
  itself so the current page's highlighted entry sits in its middle, with the "All pages" header
  pinned on top; only the list scrolls, never the window. Owner request, Dec 2026: a page low in
  the list used to load with its entry out of view).
  **Desktop is three columns: "All pages" | article | "On this page".** The right column is each
  page's own section tabs (`nav.tabs`, hand-written between the hero and `.layout`): on wide
  screens the shared CSS makes `main` a grid (the rest + 253px, `max-width: 1525px`), puts the tabs
  and `.layout` side by side in its second row and restyles the tabs as a sticky vertical card, so
  the markup never moves and the article stays a compact 790px. The owner first had the tabs on
  the left and swapped the two panels (Dec 2026): the short tab list left that column mostly
  blank, so the long "All pages" list goes on the left. The owner also tried the article at full
  width (tabs as a bar on top, Dec 2026) and did not
  like it: keep the middle column compact. On phones and tablets the tabs stay the horizontal bar
  that sticks to the top. There is no "About the Author" sidebar any more (removed Dec 2026; the
  profile page is one click away in the top bar). The `.hero .sub` line under the `<h1>` runs full
  width.
  On desktop (≥ 1024px with a mouse, `ZOOM_MQ`) the shared CSS renders pages at
  `zoom: var(--page-zoom)`: the window's width ÷ 1778, between .72 and 1, set before first paint by
  the `<!--PAGESCALE-->` script in `<head>` (`PAGE_SCALE_JS`, the same approach as
  compliance.manzill.com). The page therefore always lays out 1778px wide, so a 1920px screen at
  150% scaling looks the same at 100%, 90% and 80% browser zoom (zoom .72, .8 and .9). Below 1280px
  it stays at .72, so zooming in still enlarges the text, and from 1778px it is full size. Without
  JavaScript it falls back to `.8`. Viewport units that size something are divided by
  `--page-zoom`. The three-column layout (`WIDE_MQ`) starts at 1024px with a mouse and at 1280px on
  touch screens; phones and tablets are not zoomed. `<!--RELATED-->` (three "Related pages" cards at the bottom: title + the page's meta description, read from
  the page at build time, then the copyright line), and their
  CSS between `/* ARTICLE-LINKS */` markers. **Adding an article:** add it to `PAGES` in that
  script with its title, one-line description and three related slugs, add its slug to one group in
  `NAV_GROUPS` (the script refuses to run otherwise), point a few existing pages at it, then run
  `python scripts/build_article_links.py`. Edit the script, not the
  blocks. The Jaipur pages and the `breaking/` stubs are not part of it. Then link it into the text of
  other articles, as the next bullet says.
- **Links between articles (in the text, not just the sidebar and cards):** when an article
  mentions a topic that has its own article, the **first mention in running text** (paragraphs,
  lists, callouts) links to it. The owner's example: in `/grc-decoded`, "Every layer already has a
  standard — ISO 37000/COBIT, ISO 31000/COSO, ISO 37301, ISO 27001/NIST CSF, ISO 27701", the
  words "ISO 27001" link to `/iso-27001-2022`. This is how readers move between articles, and the
  link text tells Google what the target page is about.
  - **Section, not just page:** link to the section that covers the topic when one does
    (`/vulnerability-scoring#epss`, `/shadow-ai#places`); link to the page when the mention is
    general (a bare "ISO 27001").
  - **Text stays as written:** the existing words become the link, 2–6 descriptive words, never
    "here". A table cell or the sources note only when the topic is nowhere else in the text.
    Add a short "See …" sentence only when an article has no natural mention.
  - **Plain `<a href="…">`, no class or inline style:** the shared CSS (`build_article_links.py`)
    gives every unclassed link in the article the link colour and bold, the same look as the
    older `a.inline-link`. The pages' base CSS sets `a { color: inherit }`, so without that rule a
    link looks like plain text.
  - **One link per target article per page**, and none in headings, the tab bar, stat cards,
    table headers, existing links or the generated blocks. Never to the page itself, a redirect
    stub (`breaking/` included), the Jaipur pages or compliance.manzill.com.
  - **Floors:** every article has **≥ 3 links out** to other articles in its text and **≥ 2 links
    in** from other articles' text (`/manzill-surolia` is exempt; the homepage needs links in only).
  - **No outbound links** (owner's rule, Dec 2026: no ranking value leaves the site). An
    `<a href>` may point only at `manzill.com` / `*.manzill.com` (news., property., ai.,
    advocate. …) or at the owner's own LinkedIn/GitHub profiles and own `manzill-surolia.github.io` sites
    (`OWN_PROFILES` in `check_internal_links.py`: the top bar and `/manzill-surolia`). Cite every outside source —
    videos, papers, articles, vendors — **by title as plain text** (`<strong>“Title”</strong> by
    Author`), never linked. The check fails on any other external link in any `.html` file.
  - **Section ids are link targets.** Never rename a `<section id>` or a linked `<h3 id>` without
    updating every link to it.
  - **The check:** `python scripts/check_internal_links.py --strict` must pass, and CI runs it
    (`links.yml`). `--report [<slug> …]` prints each page's counts and the first unlinked mention
    of every topic in `TOPICS` (the topic → article map in that script). Those are suggestions,
    not failures: "SOC 2" is an audit report, not a SOC.
  - **Adding an article:** add its terms to `TOPICS`, link its own first mentions (`--report
    <slug>` lists them), and link it from at least two existing articles that mention its topic
    (`--report` on the whole site lists those mentions).
- **One author entity:** `/manzill-surolia` is the profile page (`ProfilePage` JSON-LD, in
  `PAGES` under the "About" nav group). Every page's Person node and every Article
  `author`/`publisher` carries `"@id": "https://www.manzill.com/#person"` and points `url` at
  the profile page; the homepage also holds the `WebSite` node (`#website`). A new article
  copies that author object as is, so Google keeps reading one person, not 40.
- **Article-title convention:** article titles **omit a leading or standalone "The"** — write
  "Cybersecurity Tooling Landscape, Mapped", not "The Cybersecurity Tooling Landscape". Keep the
  `<title>`, `og:title`, `twitter:title`, `<h1>`, the JSON-LD `headline`, the homepage list link,
  and any cross-link anchors in sync. Prose sentences may still use a grammatical "the".
- **Give each article its own link-preview card** so shares highlight the *title*, not a shared
  "Manzill Surolia" brand card. Run `python scripts/build_og_images.py [<slug> …]` (renders
  `<slug>/og.png`), then point that page's `og:image`, `twitter:image` and the **Article** JSON-LD
  `image` at `https://www.manzill.com/<slug>/og.png`, and set `og:image:alt` / `twitter:image:alt`
  to the article title. Leave the **Person** JSON-LD `image` and the homepage as the shared
  `manzill-og.png`.
- **Regulations series (one article per regulation):** the "All pages" nav's **"Regulations"** group
  (`NAV_GROUPS`) holds these articles first, then the older regulation pages
  (`saudi-nca-controls`, `dpdp-gdpr-iso-27701`). The owner asks for the
  next regulation by name, one fresh session each. Rules:
  - **Bare slug:** the regulation's short name and version only, lowercase and hyphenated, no
    extra words: `/iso-27001-2022`, `/pci-dss-4-0`, `/soc-2`, `/nist-csf-2-0`.
  - **Never name or link compliance.manzill.com**, and never use its own write-ups: the audit
    documents, evidence requests and walkthrough topics in the Compliance repo's
    `data/documents/` and `data/guidance/` (`regulation_stats.py` does not read them). Use the
    control titles, the standard's own wording (paraphrased, never quoted at length), ISO/IEC
    27002's attributes where they apply, and the crosswalk, described as a method, not as a site.
  - **Mandatory documents** are only what the standard's wording requires. For ISO 27001 the
    clause list is the one in `/isms-document-set`: the clause text in the data is abridged, so it
    cannot be computed. The Annex A list is the controls whose own statement says "documented".

  To add one:
  1. Clone the data: `git clone --depth 1 https://github.com/manzill-surolia/compliance ../compliance`
     (attach `manzill-surolia/Compliance` to the session first).
  2. `python scripts/regulation_stats.py --compliance ../compliance <regulation-slug>` (add `--json`
     for per-control detail; the slug is the regulation's slug in that data, e.g.
     `iso-iec-27001-2022`). **Every number in the article comes from this output**, never typed in
     by hand.
  3. Copy the shell of `iso-27001-2022/index.html` (head, CSS, JSON-LD, sidebar) to
     `<slug>/index.html` and write the sections from the numbers. Reproduce control **titles**
     only, never a standard's control text. No outbound links to compliance.manzill.com.
  4. Add the page to `PAGES` and at the top of the "Regulations" group in `NAV_GROUPS`, run
     `build_article_links.py` (twice: the second run must say "no changes"), then
     `build_og_images.py <slug>`. Bump the "All N analyses" count on `/manzill-surolia`
     (`PAGES` minus the profile page). Add the regulation's names to `TOPICS` in
     `check_internal_links.py`, link its first mentions of other topics, and link it from the
     articles that mention it ("Links between articles" above).
  5. Check: `grep -rn compliance.manzill --include=*.html .` finds nothing; for one control per
     family, the script's crosswalk picks match the "Related controls" on that control's
     compliance.manzill.com page (a check only, never a link);
     `python scripts/check_internal_links.py --strict` passes (every internal link resolves, and
     the page has ≥ 3 links out and ≥ 2 in); and the Playwright zoom and phone checks pass.
- **Renaming a slug:** `git mv <old> <new>`, update every reference (canonical, `og:url`, JSON-LD
  `url`/`mainEntityOfPage`, sibling cross-links, the homepage list, this file), then **leave a
  redirect stub** at `<old>/index.html` (canonical + `<meta http-equiv="refresh">` + `noindex` +
  `location.replace(...)`) and add `<old>` to `REDIRECT_SLUGS` in `build_sitemap.py` so the stub
  stays out of the sitemap. GitHub Pages can't server-redirect, so the stub is what preserves
  already-shared links. Then run `python scripts/check_internal_links.py`: it names every link
  still pointing at the old slug.
- **/breaking lives in the News repo now.** Don't recreate a generator or pages under
  `breaking/`; change /breaking in `manzill-surolia/News` (`scripts/breaking/`, see its
  `CLAUDE.md`). If a stub's target ever moves again, regenerate all stubs at once.

## Owner's design favorites

Design choices the owner has asked to keep across **all** their sites (this repo, News,
Compliance). Follow them on any new page or site, and don't undo them.

- **Same look at 80%, 90% and 100% browser zoom.** The owner disliked their site showing
  different font sizes and layouts on different systems (Windows display scaling, screen
  resolution and browser zoom all change the window's CSS width). So on desktop (≥ 1024px with a
  mouse) every page is drawn at **window width ÷ D**, clamped, and set before first paint and on
  every resize. The page then always lays out D px wide.
  - **The owner picks which zoom's look each site keeps**, judged on their own screen (1920px at
    150% scaling: 1280 / 1422 / 1600px wide at 100 / 90 / 80%):

    | Site | Look kept | D | Clamp | Where |
    |---|---|---|---|---|
    | www.manzill.com cyber-security pages | 90% | 1778 | .72–1 | `PAGE_SCALE_JS` in `scripts/build_article_links.py` |
    | news.manzill.com/breaking | 80% | 1600 | .8–1 | `render.PAGE_SCALE_HTML` in the News repo's `scripts/breaking/` |
    | news.manzill.com | 80% | 1600 | .8–1 | `PAGE_SCALE_TAG` in the News repo's `gen-daily.js` |
    | compliance.manzill.com | 90% | 1673 | .765–1 | `PAGE_SCALE_SCRIPT` in the Compliance repo |

  - **Always:**
    - the floor (the 100% value) means zooming in past 100% still enlarges text;
    - the ceiling of 1 means big monitors are never drawn larger than designed;
    - touch screens are left alone, and without JavaScript the page falls back to a fixed value
      (or none);
    - viewport units that size something are divided by the zoom.
  - **Verify** with Playwright emulating that screen: viewport 1280/z, DPR 1.5·z for
    z = 1, .9, .8. Text size and positions in device px must match the chosen look within 1%.

- **Decisions log** — owner requests that later work must keep (newest last; add a line for
  each new one):
  - Dec 2026: desktop is three columns, "All pages" | article | "On this page"; the article
    column stays compact (full width was tried and rejected).
  - Dec 2026: the "All pages" list auto-centres the current page's entry; its header stays pinned.
  - Dec 2026: `/sitemap` has no top bar; its "More pages" Jaipur entries link to
    news.manzill.com and property.manzill.com (no date), and "AI sites" lists only ai. and
    advocate.manzill.com (the news entry duplicated Jaipur News).
  - Dec 2026 (later): `/sitemap` lists only the nav groups; its "More pages" (Jaipur News,
    Jaipur Properties) and "AI sites" cards were removed. `sitemap.xml` is unchanged.
  - Dec 2026: no outbound links; outside sources are cited by title, unlinked (YouTube links on
    `/how-llms-work-continued` were unlinked). Own LinkedIn/GitHub links stay.
  - Dec 2026: a "Cloud" nav group (after "Networks &amp; identity") holds cloud articles, starting
    with `/azure-storage-redundancy` (LRS/ZRS/GRS/GZRS on Azure Central India, plus a failover drill).
  - Dec 2026: desktop top bar showcases Matching Controls (manzill-surolia.github.io/Matching-Controls)
    as an animated, borderless link ending where the article column ends (owner moved it there from
    above "On this page"); desktop only; same tab, always. compliance.manzill.com carries the same link.
  - Dec 2026: the three desktop columns were widened 10% ("All pages" 330px | article 790px |
    "On this page" 253px, `main` max-width 1525px); the article column stays compact.
  - Dec 2026: `/azure`, `/aws` and `/gcp` ("Azure / AWS / Google Cloud Architecture") join the "Cloud" nav
    group: animated service map, animated request flow on a fictional Jaipur store (RangKart) in Indian
    regions, who-runs-what grid, and a table of the same job's name on all three clouds.
  - Dec 2026 (later): on `/azure`, `/aws`, `/gcp` the map and the single order flow were replaced by one
    diagram showing every service at once with nine flows moving through it (flows start from what the
    customer does; the diagram appears with no wait). These three pages only drop the "On this page"
    column on desktop (`body.wide-article`) so figures get ~1,070px; paragraphs stay 790px wide. An
    owner-requested exception to the compact-column rule; other pages keep three columns.

## Conventions & other gotchas

- **Bot commits use `GITHUB_TOKEN`**, which does **not** trigger other workflows — that's why
  `sitemap.yml` also has a daily cron.
- `sitemap.yml` commits under a narrow `git add` path (`sitemap.xml sitemap/index.html`, in IST so
  the dates match the generator's) and only when something
  changed, so quiet runs produce no commits.

## Local dev / testing

- Install deps: `pip install -r scripts/requirements.txt` (only `tzdata`).
- Preview statically: `python -m http.server` from the repo root, then open the routes above.
- Sitemap: `python scripts/build_sitemap.py` (deterministic — no-op when nothing changed; needs a
  full, non-shallow clone for correct `lastmod` values).
- Sitemap tests: `cd scripts && python -m unittest discover -s tests -t .`
- Links between articles: `python scripts/check_internal_links.py --strict` (add `--report` for
  per-page counts and topic mentions not yet linked)

## PR workflow (owner's standing instruction)

The repo owner has asked Claude to **merge its own PRs without waiting for approval** — in this
repo and in every other repo of theirs (e.g. `manzill-surolia/News`). After pushing a change:
open the PR, run the checks above (the sitemap tests and a deterministic `build_sitemap.py`,
`check_internal_links.py --strict`, a Playwright look at the affected pages), confirm the PR is mergeable (no conflicts) and CI is
green, mark it ready for review and merge it with a **merge commit** (the repo's existing
convention). If something is red or conflicted, fix it first — never merge a broken or
conflicting PR. A change spanning repos gets one PR per repo, each merged after its own checks.
