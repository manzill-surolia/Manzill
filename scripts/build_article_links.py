#!/usr/bin/env python3
"""Keep the shared navigation blocks on the cyber-security pages in sync.

Each cyber-security page (the homepage plus every article folder) carries its CSS
inline, so the blocks every page shares would otherwise be hand-copied into each
file. This script owns six anchored blocks on every page in ``PAGES``:

* ``<!--TOPBAR-->``   one row above the ``<h1>``: the "All pages" menu (phones and
                      tablets only), "Cyber security analysis" (links to the homepage),
                      then LinkedIn, GitHub, "About Manzill Surolia" and "Sitemap" (the
                      HTML sitemap that build_sitemap.py writes). Under 768px only the
                      menu and "Cyber security analysis" show, so the row never wraps.
                      On desktop (``WIDE_MQ``) the row also has, its right edge lined up
                      with the article column's, an animated link to the owner's
                      Matching Controls tool (``SHOWCASE_URL``, same tab, no border);
                      hidden below that.
* ``<!--ALLPAGES-->`` the "All pages" navigation, right after ``</article>`` inside
                      ``.layout``: every page in ``PAGES`` grouped by ``NAV_GROUPS``, the
                      current one highlighted and unlinked. A sticky left-hand column on
                      wide screens (CSS ``order``: in the markup it still follows the
                      article); hidden on narrower ones, where the top bar's menu stands
                      in.
* ``<!--RELATED-->``  "Related pages" at the bottom of the article: three cards
                      (title + the page's meta description), picked by hand in ``PAGES``,
                      then the copyright line.
* ``/* ARTICLE-LINKS */`` the CSS for the three blocks, at the end of ``<style>``. On wide
                      screens it also turns each page's own section tabs (``nav.tabs``,
                      between the hero and ``.layout``) into a sticky right-hand "On this
                      page" column, so the page reads All pages | article | tabs. The
                      markup does not move: ``main`` becomes a grid, and the tabs and
                      ``.layout`` are both put in its second row. On narrower screens the
                      tabs stay the horizontal bar that sticks to the top.
* ``<!--OSS-->``      "Open source projects", at the end of each page's own ``nav.tabs``: the
                      owner's projects (``OSS_PROJECTS``; an entry with no URL shows as
                      "coming soon", unlinked). Shown only on wide screens, at the foot of
                      the sticky "On this page" card; hidden in the phone/tablet tab bar.
* ``<!--PAGESCALE-->`` in ``<head>``, just before ``<style>``: the script that sets
                      ``--page-zoom`` before first paint (see ``PAGE_SCALE_JS``).

On a page that has no anchors yet, the first run puts them in place (the TOPBAR
replaces the old dated ``eyebrow`` line, and the old "About the Author" sidebar is
dropped). Later runs only rewrite what sits between the anchors (the ALLPAGES block is
always moved to just after ``</article>``), so a second run changes nothing.

To add an article: add it to ``PAGES`` (slug, title, one-line description, three
related slugs), add its slug to a group in ``NAV_GROUPS``, point a few existing
pages' ``related`` at it if it fits, and run

    python scripts/build_article_links.py

Stdlib only; like ``build_og_images.py`` it is run by hand and its output committed.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SITE = "https://www.manzill.com/"

# (slug, title, description, related slugs). "" is the homepage.
PAGES: list[tuple[str, str, str, tuple[str, str, str]]] = [
    ("", "Regulatory Controls, Decoded",
     "58 security &amp; privacy frameworks, vectorised",
     ("choosing-a-security-framework", "iso-27001-2022", "cyber-crime-and-law-in-india")),
    ("iso-27001-2022", "ISO 27001:2022 Controls, Audited",
     "What it is, its 123 controls, and what changed since 2013",
     ("isms-document-set", "choosing-a-security-framework", "")),
    ("cybersecurity-tooling-landscape", "Cybersecurity Tooling Landscape, Mapped",
     "~150 tools across 17 categories, mapped to 6 jobs",
     ("soc-siem-soar", "12-pillars-of-cyber-defense", "open-source-security-stack")),
    ("choosing-a-security-framework", "Choosing a Security Framework",
     "10 frameworks, one decision",
     ("grc-decoded", "grc-platforms", "saudi-nca-controls")),
    ("12-pillars-of-cyber-defense", "12 Pillars of Cyber Defense",
     "The defense-in-depth blueprint, mapped",
     ("cybersecurity-tooling-landscape", "soc-siem-soar", "data-center-traffic-flow")),
    ("soc-siem-soar", "SOC &middot; SIEM &middot; SOAR",
     "What each layer of the detection pipeline does",
     ("cybersecurity-tooling-landscape", "cybersecurity-kpis", "12-pillars-of-cyber-defense")),
    ("cybersecurity-kpis", "Cybersecurity KPIs",
     "24 metrics, 8 domains, the two clocks that matter",
     ("soc-siem-soar", "ciso-cybersecurity-strategy", "cybersecurity-kris")),
    ("cybersecurity-certification-map", "Cybersecurity Certification Map",
     "40+ certs across 8 domains &mdash; pick a lane",
     ("choosing-a-security-framework", "12-pillars-of-cyber-defense", "red-blue-purple-teams")),
    ("cyber-crime-and-law-in-india", "Cyber Crime &amp; Law in India",
     "IT Act sections &amp; penalties, corrected",
     ("", "hacking-gadgets-india", "dpdp-gdpr-iso-27701")),
    ("evolution-of-cybersecurity", "Evolution of Cybersecurity",
     "2000 &rarr; 2035: five eras, one moving perimeter",
     ("ai-security", "12-pillars-of-cyber-defense", "cybersecurity-tooling-landscape")),
    ("ai-security", "AI Security: New Attack Surface",
     "Prompt injection, OWASP LLM Top 10, AI governance",
     ("shadow-ai", "how-llms-work", "cyber-crime-and-law-in-india")),
    ("saml-oauth-ssh", "Authentication Protocols, Decoded",
     "SAML vs OAuth vs OIDC vs SSH",
     ("osi-model-attacks", "ai-security", "12-pillars-of-cyber-defense")),
    ("grc-decoded", "GRC, Decoded",
     "Governance, risk &amp; compliance as one system",
     ("choosing-a-security-framework", "iso-27001-2022", "inherent-vs-residual-risk")),
    ("shadow-ai", "Shadow AI: 8 Places It Hides",
     "Unapproved AI, found and governed",
     ("ai-security", "how-llms-work", "grc-decoded")),
    ("osi-model-attacks", "OSI Model, Attacked Layer by Layer",
     "7 layers, their attacks and their defences",
     ("12-pillars-of-cyber-defense", "saml-oauth-ssh", "data-center-traffic-flow")),
    ("data-center-traffic-flow", "Data Center Traffic Flow, Illustrated",
     "Three journeys, hop by hop, from the edge to the server",
     ("osi-model-attacks", "12-pillars-of-cyber-defense", "azure-storage-redundancy")),
    ("ciso-cybersecurity-strategy", "CISO Playbook",
     "Building a cybersecurity strategy in 9 steps",
     ("grc-decoded", "cybersecurity-kpis", "12-pillars-of-cyber-defense")),
    ("how-llms-work", "How LLMs Work, Explained",
     "Tokens, attention, training &mdash; and where risk enters",
     ("how-llms-work-continued", "ai-security", "ai-glossary")),
    ("how-llms-work-continued", "How LLMs Work, Continued",
     "13 steps with the maths, from one weight to ChatGPT",
     ("how-llms-work", "ai-glossary", "prompt-frameworks")),
    ("cybersecurity-kris", "Cybersecurity KRIs",
     "Measuring risk, not activity: 24 KPI&ndash;KRI pairs",
     ("cybersecurity-kpis", "vulnerability-scoring", "inherent-vs-residual-risk")),
    ("inherent-vs-residual-risk", "Inherent vs Residual Risk, Quantified",
     "Residual = inherent &times; (1 &minus; control effectiveness)",
     ("grc-decoded", "cybersecurity-kris", "semi-quantitative-risk-scoring")),
    ("qualitative-risk-matrix", "Qualitative Risk Matrix, Decoded",
     "Likelihood and impact in words, combined by NIST&rsquo;s tables",
     ("semi-quantitative-risk-scoring", "owasp-risk-rating", "inherent-vs-residual-risk")),
    ("semi-quantitative-risk-scoring", "Semi-Quantitative Risk Scoring, Decoded",
     "Likelihood &times; impact = 1&ndash;25, and where it breaks",
     ("qualitative-risk-matrix", "fmea-risk-priority-number", "inherent-vs-residual-risk")),
    ("owasp-risk-rating", "OWASP Risk Rating, Worked Through",
     "16 factors, 0&ndash;9 each, Note to Critical",
     ("vulnerability-scoring", "fmea-risk-priority-number", "qualitative-risk-matrix")),
    ("fmea-risk-priority-number", "FMEA Risk Priority Number, Decoded",
     "Severity &times; occurrence &times; detection = 1&ndash;1,000",
     ("semi-quantitative-risk-scoring", "owasp-risk-rating", "inherent-vs-residual-risk")),
    ("vulnerability-scoring", "CVSS, EPSS, KEV &amp; SSVC, Compared",
     "Severity, odds, exploited now, and what to do",
     ("owasp-risk-rating", "cybersecurity-kris", "soc-siem-soar")),
    ("isms-document-set", "ISMS Document Set",
     "What ISO 27001 actually requires on paper",
     ("iso-27001-2022", "grc-decoded", "project-management-templates")),
    ("ai-glossary", "AI Glossary",
     "AI terms in plain English, with the risk angle",
     ("how-llms-work", "ai-security", "prompt-frameworks")),
    ("prompt-frameworks", "Prompt Frameworks, Compared",
     "8 acronyms, 7 elements, safe prompting at work",
     ("ai-glossary", "how-llms-work-continued", "ai-tools-landscape")),
    ("open-source-security-stack", "Open-Source Security Stack",
     "10 projects wired into a lab and a pipeline",
     ("cybersecurity-tooling-landscape", "soc-siem-soar", "osint-search-engines")),
    ("grc-platforms", "GRC Platforms Compared",
     "15 tools grouped by what each does best",
     ("grc-decoded", "isms-document-set", "choosing-a-security-framework")),
    ("osint-search-engines", "OSINT &amp; Attack-Surface Search Engines",
     "24 engines, 7 questions, a monthly self-check",
     ("open-source-security-stack", "cybersecurity-kris", "cyber-crime-and-law-in-india")),
    ("red-blue-purple-teams", "Red, Blue &amp; Purple Teams",
     "Who attacks, who defends, and careers in each",
     ("cybersecurity-certification-map", "devops-devsecops-skills", "open-source-security-stack")),
    ("dpdp-gdpr-iso-27701", "DPDP vs GDPR vs ISO 27701",
     "India&rsquo;s privacy law, the GDPR and the standard, side by side",
     ("cyber-crime-and-law-in-india", "grc-decoded", "isms-document-set")),
    ("ai-tools-landscape", "AI Tools Landscape, Mapped",
     "22 AI tools by job, with the governance question",
     ("shadow-ai", "prompt-frameworks", "llm-trading-agents")),
    ("hacking-gadgets-india", "Hacking Gadgets &amp; Indian Law",
     "7 pocket tools, their defences, and the legal line",
     ("cyber-crime-and-law-in-india", "osi-model-attacks", "red-blue-purple-teams")),
    ("devops-devsecops-skills", "DevOps vs DevSecOps Skills",
     "One wish-list, six roles, security in the pipeline",
     ("open-source-security-stack", "red-blue-purple-teams", "cybersecurity-certification-map")),
    ("project-management-templates", "Project Documents for Security Projects",
     "The dozen documents a security project needs",
     ("isms-document-set", "ciso-cybersecurity-strategy", "grc-decoded")),
    ("llm-trading-agents", "LLM Trading Agents: Risks &amp; Guardrails",
     "8 failure modes, guardrails and SEBI&rsquo;s algo rules",
     ("ai-security", "ai-tools-landscape", "shadow-ai")),
    ("saudi-nca-controls", "Saudi NCA Controls Decoded",
     "ECC baseline plus CCC, DCC, CSCC and OTCC",
     ("choosing-a-security-framework", "iso-27001-2022", "dpdp-gdpr-iso-27701")),
    ("azure-storage-redundancy", "Azure Storage Redundancy, Drilled",
     "LRS, ZRS, GRS, GZRS in Pune, and a failover drill",
     ("azure", "12-pillars-of-cyber-defense", "data-center-traffic-flow")),
    ("azure", "Azure Architecture",
     "A Flipkart-style app on Azure, as a network diagram",
     ("aws", "gcp", "azure-storage-redundancy")),
    ("aws", "AWS Architecture",
     "A Netflix-style service on AWS, as a network diagram",
     ("azure", "gcp", "cybersecurity-tooling-landscape")),
    ("gcp", "Google Cloud Architecture",
     "An Uber-style app on Google Cloud, as a network diagram",
     ("azure", "aws", "data-center-traffic-flow")),
    ("manzill-surolia", "Manzill Surolia",
     "Cyber security &amp; GRC &mdash; profile and all writing",
     ("", "grc-decoded", "ciso-cybersecurity-strategy")),
]

LINKEDIN_SVG = ('<svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true" focusable="false"><path d="M20.447 20.452h-3.554v-5.569c0-1.328-.027-3.037-1.852-3.037-1.853 0-2.136 1.445-2.136 2.939v5.667H9.351V9h3.414v1.561h.046c.477-.9 1.637-1.85 3.37-1.85 3.601 0 4.267 2.37 4.267 5.455v6.286zM5.337 7.433c-1.144 0-2.063-.926-2.063-2.065 0-1.138.92-2.063 2.063-2.063 1.14 0 2.064.925 2.064 2.063 0 1.139-.925 2.065-2.064 2.065zm1.782 13.019H3.555V9h3.564v11.452zM22.225 0H1.771C.792 0 0 .774 0 1.729v20.542C0 23.227.792 24 1.771 24h20.451C23.2 24 24 23.227 24 22.271V1.729C24 .774 23.2 0 22.222 0h.003z"/></svg>')
GITHUB_SVG = ('<svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true" focusable="false"><path d="M12 .297c-6.63 0-12 5.373-12 12 0 5.303 3.438 9.8 8.205 11.385.6.113.82-.258.82-.577 0-.285-.01-1.04-.015-2.04-3.338.724-4.042-1.61-4.042-1.61C4.422 18.07 3.633 17.7 3.633 17.7c-1.087-.744.084-.729.084-.729 1.205.084 1.838 1.236 1.838 1.236 1.07 1.835 2.809 1.305 3.495.998.108-.776.417-1.305.76-1.605-2.665-.3-5.466-1.332-5.466-5.93 0-1.31.465-2.38 1.235-3.221-.135-.303-.54-1.523.105-3.176 0 0 1.005-.322 3.3 1.23.96-.267 1.98-.399 3-.405 1.02.006 2.04.138 3 .405 2.28-1.552 3.285-1.23 3.285-1.23.645 1.653.24 2.873.12 3.176.765.84 1.23 1.91 1.23 3.221 0 4.609-2.807 5.624-5.479 5.921.43.372.823 1.102.823 2.222 0 1.606-.014 2.898-.014 3.293 0 .319.216.694.825.576C20.565 22.092 24 17.592 24 12.297c0-6.627-5.373-12-12-12"/></svg>')

PROFILE_SLUG, SITEMAP_SLUG = "manzill-surolia", "sitemap"

# Desktop (a mouse, >= 1024px): the page renders at zoom --page-zoom, the window's width / 1778
# between .72 and 1, so it always lays out 1778px wide. A 1920px screen at 150% scaling is then
# the same at 100%, 90% and 80% browser zoom (1280, 1422 and 1600px wide: zoom .72, .8 and .9).
# That is how the page looked at 90% when the zoom was a fixed .8, which is still the fallback
# without JavaScript. Below 1280px the zoom stays at .72, so zooming in still enlarges the text;
# from 1778px (1920px screens at 100% scaling) the page is full size. Media queries see the real
# viewport, so the three-column layout starts at 1024px when zoomed, 1280px otherwise. Viewport
# units are scaled by the zoom like any length, so they are divided by --page-zoom where they size
# something. Same approach as compliance.manzill.com (its PAGE_SCALE_SCRIPT).
ZOOM_MQ = "(min-width: 1024px) and (hover: hover) and (pointer: fine)"
WIDE_MQ = "(min-width: 1280px), " + ZOOM_MQ
SCALE_WIDTH, SCALE_MIN, SCALE_MAX = 1778, .72, 1

# CSS cannot divide a width by a width in every browser, hence a script. It runs in <head>,
# before first paint, and again on every resize (changing the browser zoom fires one).
PAGE_SCALE_JS = ("<script>(function(){var r=document.documentElement;function f(){"
                 "r.style.setProperty('--page-zoom',String(Math.min(" + str(SCALE_MAX) + ",Math.max("
                 + str(SCALE_MIN) + ",innerWidth/" + str(SCALE_WIDTH) + "))))}"
                 "f();addEventListener('resize',f)})();</script>")

# The owner's own tool, showcased at the right end of the top bar on desktop (Dec 2026).
SHOWCASE_URL = "https://manzill-surolia.github.io/Matching-Controls"

# "Open source projects" at the foot of the desktop "On this page" card (owner, Dec 2026):
# (URL or None, title, one-line description). None = a placeholder shown as "coming soon".
# Public sites only: the GitHub repos behind them are private.
OSS_PROJECTS: list[tuple[str | None, str, str]] = [
    (SHOWCASE_URL, "Matching Controls", "Map controls across 69 GRC frameworks"),
    ("https://manzill-surolia.github.io/Threat-Intelligence/", "Threat Intelligence",
     "Daily map of who attacks what, from CISA KEV"),
    (None, "jev", "Coming soon"),
]

CSS = """/* ARTICLE-LINKS: generated by scripts/build_article_links.py */
.topbar { display: flex; flex-direction: column; align-items: flex-start; gap: 4px; margin: 0 0 8px; }
.topbar a { color: var(--link); }
.topbar a:hover { text-decoration: underline; }
.topbar .top-socials { display: inline-flex; align-items: center; gap: 12px; font-size: .86rem; font-weight: 700; }
.topbar .top-socials a { display: inline-flex; align-items: center; gap: 5px; }
.topbar .top-socials svg { width: 15px; height: 15px; flex: none; }
.topbar .top-home { font-size: .8rem; font-weight: 700; letter-spacing: .05em; text-transform: uppercase; }
.topbar .top-row { align-self: stretch; position: relative; display: flex; flex-wrap: wrap; align-items: center; gap: 8px 14px; }
.topbar .top-socials [aria-current] { color: var(--text); }
.topbar .top-showcase { display: none; align-items: center; gap: 8px; font-size: .84rem; font-weight: 600; color: var(--muted); white-space: nowrap; transition: transform .2s ease; }
.topbar .top-showcase:hover { text-decoration: none; transform: translateY(-1px); }
.topbar .top-showcase:hover .sc-name { text-decoration: underline; text-decoration-color: var(--link); }
.topbar .top-showcase .sc-name { font-weight: 800; color: var(--link); background: linear-gradient(90deg, var(--brand), var(--accent), #8b5cf6, var(--brand)) 0 0 / 300% 100%; -webkit-background-clip: text; background-clip: text; -webkit-text-fill-color: transparent; animation: sc-flow 4s linear infinite; }
.topbar .top-showcase .sc-dot { width: 8px; height: 8px; flex: none; border-radius: 50%; background: var(--accent); animation: sc-pulse 1.8s ease-out infinite; }
.topbar .top-showcase .sc-arrow { color: var(--link); font-weight: 800; }
@keyframes sc-flow { to { background-position: 300% 0; } }
@keyframes sc-pulse { 0% { box-shadow: 0 0 0 0 rgba(18,165,184,.55); } 80%, 100% { box-shadow: 0 0 0 7px rgba(18,165,184,0); } }
@media (prefers-reduced-motion: reduce) { .topbar .top-showcase .sc-name, .topbar .top-showcase .sc-dot { animation: none; } }
.top-nav summary { cursor: pointer; list-style: none; display: inline-flex; align-items: center; gap: 6px; padding: 3px 11px; border: 1px solid var(--border); border-radius: 999px; background: var(--surface); color: var(--link); font-size: .86rem; font-weight: 800; }
.top-nav summary::-webkit-details-marker { display: none; }
.top-nav summary::before { content: "\\2630"; font-weight: 400; }
.top-nav[open] summary { background: var(--brand); border-color: var(--brand); color: #fff; }
.top-nav .tn-panel { position: absolute; left: 0; right: 0; top: calc(100% + 8px); z-index: 30; max-height: 70vh; overflow-y: auto; overscroll-behavior: contain; padding: 2px 8px 10px; font-size: .95rem; background: var(--surface); border: 1px solid var(--border); border-left: 4px solid var(--accent); border-radius: var(--radius); box-shadow: 0 12px 32px rgba(0,0,0,.22); }
@media (min-width: 640px) { .top-nav .tn-panel { columns: 2 240px; column-gap: 18px; } }
@media (max-width: 767px) { .topbar .top-socials { display: none; } }
@media (max-width: 599px) {
  .topbar .top-row { gap: 8px 10px; }
  .topbar .top-home { font-size: .72rem; letter-spacing: .03em; }
  .top-nav summary { padding: 3px 9px; }
}
.page-nav { display: none; min-width: 0; font-size: .88rem; }
.page-nav details { background: var(--surface); border: 1px solid var(--border); border-left: 4px solid var(--accent); border-radius: var(--radius); box-shadow: var(--shadow); }
.page-nav summary { cursor: pointer; list-style: none; padding: 10px 14px; font-weight: 800; color: var(--link); display: flex; align-items: center; gap: 8px; }
.page-nav summary::-webkit-details-marker { display: none; }
.page-nav summary::before { content: "\\2630"; font-weight: 400; }
.page-nav summary::after { content: "\\25BE"; margin-left: auto; color: var(--muted); transition: transform .15s ease; }
.page-nav details[open] summary::after { transform: rotate(180deg); }
.page-nav .pn-count { color: var(--muted); font-weight: 600; }
.page-nav .pn-body { padding: 0 8px 10px; }
.pn-sec { break-inside: avoid; padding-bottom: 4px; }
.pn-group { margin: 10px 6px 4px; font-size: .7rem; font-weight: 800; letter-spacing: .06em; text-transform: uppercase; color: var(--muted); }
.pn-sec ul { list-style: none; margin: 0; padding: 0; }
.pn-sec li > a, .pn-sec li[aria-current] { display: block; padding: 5px 8px 5px 10px; border-left: 3px solid transparent; border-radius: 6px; line-height: 1.3; }
.pn-sec li > a { color: var(--link); font-weight: 600; }
.pn-sec li > a:hover { background: rgba(18,165,184,.10); text-decoration: underline; }
.pn-sec li[aria-current] { color: var(--text); font-weight: 800; border-left-color: var(--accent); background: rgba(18,165,184,.12); }
.layout { grid-template-columns: minmax(0, 1fr); }
.hero .sub { max-width: none; }
.tabs .tab[aria-current="location"] { background: var(--brand); color: #fff; }
.tabs-oss { display: none; }
.tabs-oss .oss-head { margin: 0; padding: 0 6px 6px; font-weight: 800; color: var(--link); }
.tabs-oss .oss-item { display: block; padding: 5px 8px 5px 10px; border-left: 3px solid transparent; border-radius: 6px; line-height: 1.3; }
.tabs-oss a.oss-item { color: var(--link); font-weight: 700; }
.tabs-oss a.oss-item:hover { background: rgba(18,165,184,.10); }
.tabs-oss a.oss-item:hover .oss-name { text-decoration: underline; }
.tabs-oss .oss-desc { display: block; margin-top: 1px; font-size: .78rem; font-weight: 500; color: var(--muted); }
.tabs-oss .oss-soon { color: var(--muted); font-weight: 700; }
@media """ + WIDE_MQ + """ {
  main { display: grid; grid-template-columns: minmax(0, 1fr) 253px; column-gap: 28px; align-items: start; max-width: 1525px; padding-left: clamp(16px, 4vw, 48px); padding-right: clamp(16px, 4vw, 48px); }
  main > * { grid-column: 1 / -1; min-width: 0; }
  main > .tabs { grid-column: 2; grid-row: 2; flex-direction: column; gap: 1px; margin: 14px 0 0; padding: 0 8px 10px; top: 16px; max-height: calc(100vh - 32px); overflow: hidden auto; border-left: 4px solid var(--accent); border-radius: var(--radius); font-size: .88rem; }
  main > .tabs::before { content: "On this page"; padding: 10px 6px 6px; font-weight: 800; color: var(--link); }
  main > .tabs .tab { display: block; flex: none; white-space: normal; padding: 5px 8px 5px 10px; border-left: 3px solid transparent; border-radius: 6px; line-height: 1.3; font-size: inherit; color: var(--link); }
  main > .tabs .tab:hover { background: rgba(18,165,184,.10); text-decoration: underline; }
  main > .tabs .tab[aria-current="location"] { color: var(--text); font-weight: 800; border-left-color: var(--accent); background: rgba(18,165,184,.12); }
  main > .tabs ~ .layout { grid-column: 1; grid-row: 2; margin-top: 14px; }
  .layout { grid-template-columns: 330px minmax(0, 1fr); gap: 28px; }
  .top-nav { display: none; }
  /* Ends where the article column ends: skip the "On this page" column (253px) and the gap (28px). */
  .topbar .top-showcase { display: inline-flex; margin-left: auto; margin-right: 281px; }
  .page-nav { display: block; order: -1; position: sticky; top: 16px; }
  main > .tabs .tabs-oss { display: block; margin: 10px 0 0; padding: 10px 0 0; border-top: 1px solid var(--border); }
  .page-nav details { max-height: calc(100vh - 32px); overflow-y: auto; scrollbar-width: thin; }
  .page-nav summary { position: sticky; top: 0; z-index: 1; background: var(--surface); }
}
@media """ + ZOOM_MQ + """ {
  body { zoom: var(--page-zoom, .8); }
  main > .tabs, .page-nav details { max-height: calc(100vh / var(--page-zoom, .8) - 40px); }
}
article.content h3:where([id]) { scroll-margin-top: 64px; }
/* Links in the article text (see check_internal_links.py): the look of a.inline-link, at the
   lowest priority so a page's own link styles still win. */
:where(article.content) a:where(:not([class])) { color: var(--link); font-weight: 700; }
:where(article.content) a:where(:not([class])):hover { text-decoration: underline; }
@media (prefers-reduced-motion: no-preference) { html { scroll-behavior: smooth; } }
.section-head.sh-anim h2 { opacity: 0; transform: translateX(-10px); border-left-color: transparent; transition: opacity .5s ease, transform .5s ease, border-left-color .6s ease .2s; }
.section-head.sh-anim.in h2 { opacity: 1; transform: none; border-left-color: var(--brand); }
.related { margin: 36px 0 0; padding-top: 18px; border-top: 1px solid var(--border); }
.related h2 { margin: 0 0 10px; font-size: 1.05rem; font-weight: 800; color: var(--link); }
.related-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 10px; }
a.related-card { display: flex; flex-direction: column; gap: 4px; padding: 10px 12px; background: var(--surface); border: 1px solid var(--border); border-left: 3px solid var(--accent); border-radius: var(--radius); color: var(--text); text-decoration: none; }
a.related-card:hover { border-color: var(--accent); }
a.related-card:hover .rc-title { text-decoration: underline; }
.rc-title { font-size: .93rem; font-weight: 800; line-height: 1.25; color: var(--link); }
.rc-desc { font-size: .8rem; line-height: 1.45; color: var(--muted); display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 3; line-clamp: 3; overflow: hidden; }
@media (max-width: 600px) { .related-grid { grid-template-columns: minmax(0, 1fr); } }
.copyright { margin: 22px 0 0; font-size: .82rem; color: var(--muted); }
/* /ARTICLE-LINKS */"""

# The "All pages" navigation's topic groups, in display order. Every slug in PAGES must
# appear in exactly one group (check() enforces it).
NAV_GROUPS: list[tuple[str, list[str]]] = [
    ("Frameworks &amp; GRC", ["", "choosing-a-security-framework",
                              "grc-decoded", "ciso-cybersecurity-strategy", "cybersecurity-kris",
                              "isms-document-set", "grc-platforms"]),
    # One article per regulation at a bare /<name>-<version> slug (numbers from
    # scripts/regulation_stats.py), newest first, then the older regulation pages.
    ("Regulations", ["iso-27001-2022", "saudi-nca-controls", "dpdp-gdpr-iso-27701"]),
    ("Risk assessment", ["qualitative-risk-matrix", "semi-quantitative-risk-scoring", "owasp-risk-rating",
                         "fmea-risk-priority-number", "vulnerability-scoring", "inherent-vs-residual-risk"]),
    ("Security operations", ["soc-siem-soar", "cybersecurity-kpis", "cybersecurity-tooling-landscape",
                             "12-pillars-of-cyber-defense", "evolution-of-cybersecurity",
                             "open-source-security-stack", "osint-search-engines"]),
    ("Networks &amp; identity", ["osi-model-attacks", "data-center-traffic-flow", "saml-oauth-ssh"]),
    ("Cloud", ["azure-storage-redundancy", "azure", "aws", "gcp"]),
    ("AI", ["ai-security", "shadow-ai", "how-llms-work", "how-llms-work-continued", "ai-glossary",
            "prompt-frameworks", "ai-tools-landscape", "llm-trading-agents"]),
    ("Law &amp; India", ["cyber-crime-and-law-in-india", "hacking-gadgets-india"]),
    ("Careers &amp; skills", ["cybersecurity-certification-map", "red-blue-purple-teams",
                             "devops-devsecops-skills", "project-management-templates"]),
    ("About", ["manzill-surolia"]),
]

BY_SLUG = {slug: (title, desc) for slug, title, desc, _ in PAGES}


def href(slug: str) -> str:
    return "/" + slug


def nav_groups_html(current: str, indent: str) -> str:
    """The grouped page list shared by the left-hand nav and the mobile menu."""
    groups = []
    for name, slugs in NAV_GROUPS:
        items = []
        for slug in slugs:
            title, desc = BY_SLUG[slug]
            if slug == current:
                items.append(f'{indent}    <li aria-current="page" title="{desc}">{title}</li>')
            else:
                items.append(f'{indent}    <li><a href="{href(slug)}" title="{desc}">{title}</a></li>')
        groups.append(
            f'{indent}<div class="pn-sec">\n'
            f'{indent}  <p class="pn-group">{name}</p>\n'
            f"{indent}  <ul>\n" + "\n".join(items) + "\n"
            f"{indent}  </ul>\n"
            f"{indent}</div>"
        )
    return "\n".join(groups)


def own_link(slug: str, current: str, label: str) -> str:
    """A top-bar link to one of the site's own pages; plain text on that page itself."""
    if slug == current:
        return f'<span aria-current="page">{label}</span>'
    return f'<a href="{href(slug)}">{label}</a>'


def topbar(current: str) -> str:
    return (
        "<!--TOPBAR-->\n"
        '        <div class="topbar">\n'
        '          <div class="top-row">\n'
        '            <details class="top-nav">\n'
        "              <summary>All pages</summary>\n"
        '              <nav class="tn-panel" aria-label="All pages">\n'
        + nav_groups_html(current, "                ") + "\n"
        "              </nav>\n"
        "            </details>\n"
        f'            <a class="top-home" href="{SITE}">Cyber security analysis</a>\n'
        '            <span class="top-socials">\n'
        f'              <a href="https://in.linkedin.com/in/manzill" rel="me">{LINKEDIN_SVG}LinkedIn</a>\n'
        f'              <a href="https://github.com/manzill-surolia" rel="me">{GITHUB_SVG}GitHub</a>\n'
        f"              {own_link(PROFILE_SLUG, current, 'About Manzill Surolia')}\n"
        f"              {own_link(SITEMAP_SLUG, current, 'Sitemap')}\n"
        "            </span>\n"
        f'            <a class="top-showcase" href="{SHOWCASE_URL}" '
        'title="Map controls across 69 GRC frameworks by meaning, in your browser">'
        '<span class="sc-dot" aria-hidden="true"></span><span class="sc-name">Matching Controls</span>'
        ' compare 69 frameworks <span class="sc-arrow" aria-hidden="true">\u2197</span></a>\n'
        "          </div>\n"
        "        </div>\n"
        "        <!--/TOPBAR-->"
    )



def oss_block() -> str:
    """The "Open source projects" list placed at the end of the page's nav.tabs."""
    items = []
    for url, title, desc in OSS_PROJECTS:
        if url:
            items.append(f'          <a class="oss-item" href="{url}" title="{desc}">'
                         f'<span class="oss-name">{title}</span> <span aria-hidden="true">\u2197</span>'
                         f'<span class="oss-desc">{desc}</span></a>')
        else:
            items.append(f'          <span class="oss-item oss-soon">{title}'
                         f'<span class="oss-desc">{desc}</span></span>')
    return (
        "<!--OSS-->\n"
        '        <div class="tabs-oss" role="group" aria-labelledby="oss-heading">\n'
        '          <p class="oss-head" id="oss-heading">Open source projects</p>\n'
        + "\n".join(items) + "\n"
        "        </div>\n"
        "        <!--/OSS-->"
    )

# Shared behaviour, run once the page has parsed:
# * the desktop nav is open exactly while it is shown as the left-hand column (WIDE_MQ);
# * the "All pages" list (desktop column on load, mobile menu when opened) scrolls itself so
#   the current page's entry sits in its middle; only the list scrolls, never the window;
# * the mobile "All pages" menu closes on an outside tap or Esc;
# * scroll-spy: the section tab for the sub-header being read gets aria-current, and the
#   tab row slides sideways (the right-hand column: up or down) to keep it visible. "Being
#   read" is measured from the bottom of the sticky tab bar; where the tabs are the
#   right-hand column (WIDE_MQ) nothing sticks to the top, so from 120px down the window;
# * sub-headers fade and slide in as they scroll into view (skipped with reduced motion).
NAV_JS = ("<script>(function(){function go(){"
          "function ctr(b){var c=b&&b.querySelector('li[aria-current=\"page\"]');"
          "if(c)b.scrollTop=Math.max(0,c.offsetTop-(c.offsetParent===b?0:b.offsetTop)-(b.clientHeight-c.offsetHeight)/2);}"
          "var mq=window.matchMedia('" + WIDE_MQ + "'),d=document.querySelector('.page-nav details');"
          "if(d){var o=function(){d.open=mq.matches;if(d.open)ctr(d);};o();if(mq.addEventListener)mq.addEventListener('change',o);else mq.addListener(o);}"
          "var t=document.querySelector('.top-nav');"
          "if(t){t.addEventListener('toggle',function(){if(t.open)ctr(t.querySelector('.tn-panel'));});"
          "document.addEventListener('click',function(e){if(t.open&&!t.contains(e.target))t.open=false;});"
          "document.addEventListener('keydown',function(e){if(e.key==='Escape'&&t.open){t.open=false;t.querySelector('summary').focus();}});}"
          "var bar=document.querySelector('.tabs'),secs=[],cur=null,tick=false;"
          "if(bar)[].forEach.call(bar.querySelectorAll('a.tab[href^=\"#\"]'),function(a){"
          "var el=document.getElementById(a.getAttribute('href').slice(1));if(el)secs.push([el,a]);});"
          "function spy(){tick=false;var off=mq.matches?120:bar.getBoundingClientRect().bottom+24,act=secs[0][1];"
          "secs.forEach(function(p){if(p[0].getBoundingClientRect().top<=off)act=p[1];});"
          "if(window.innerHeight+window.scrollY>=document.documentElement.scrollHeight-2)act=secs[secs.length-1][1];"
          "if(act!==cur){if(cur)cur.removeAttribute('aria-current');act.setAttribute('aria-current','location');cur=act;"
          "bar.scrollTo({left:Math.max(0,act.offsetLeft-(bar.clientWidth-act.offsetWidth)/2),"
          "top:Math.max(0,act.offsetTop-(bar.clientHeight-act.offsetHeight)/2),behavior:'smooth'});}}"
          "if(secs.length){window.addEventListener('scroll',function(){if(!tick){tick=true;requestAnimationFrame(spy);}},{passive:true});spy();}"
          "if(!window.matchMedia('(prefers-reduced-motion: reduce)').matches&&'IntersectionObserver' in window){"
          "var io=new IntersectionObserver(function(es){es.forEach(function(e){if(e.isIntersecting){e.target.classList.add('in');io.unobserve(e.target);}});},"
          "{threshold:.2,rootMargin:'0px 0px -8% 0px'});"
          "[].forEach.call(document.querySelectorAll('.section-head'),function(h){h.classList.add('sh-anim');io.observe(h);});}}"
          "if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',go);else go();})();</script>")


def all_pages(current: str) -> str:
    return (
        "<!--ALLPAGES-->\n"
        '        <nav class="page-nav" aria-label="All pages">\n'
        "          <details>\n"
        f'          <summary>All pages <span class="pn-count">({len(PAGES)})</span></summary>\n'
        '          <div class="pn-body">\n'
        + nav_groups_html(current, "            ") + "\n"
        "          </div>\n"
        "          </details>\n"
        f"          {NAV_JS}\n"
        "        </nav>\n"
        "        <!--/ALLPAGES-->"
    )


META_RE = {
    name: re.compile(rf'<meta\s+(?:name|property)="{name}"\s+content="([^"]*)"', re.IGNORECASE)
    for name in ("description", "og:description")
}
# The trailing byline sentence ("By Manzill Surolia.", "A decision guide by Manzill Surolia.").
BYLINE_RE = re.compile(r"\s*(?:[A-Z][^.]*?\s)?[Bb]y Manzill Surolia\.\s*$")


def meta_description(slug: str) -> str:
    """The page's own meta description, minus its byline sentence. The homepage's
    meta description is the author bio, so it uses its og:description instead."""
    html = (ROOT / slug / "index.html").read_text(encoding="utf-8")
    m = META_RE["og:description" if slug == "" else "description"].search(html)
    if not m:
        sys.exit(f"{slug or '/'}: no meta description")
    return BYLINE_RE.sub("", m.group(1)).strip()


# The one exception to "three related articles": the profile page's cards are the
# author's own profiles. Its PAGES picks stay so check() holds, but are not rendered.
PROFILE_LINKS: dict[str, list[tuple[str, str, str]]] = {
    "manzill-surolia": [
        ("https://www.linkedin.com/in/manzill/", "LinkedIn",
         "in/manzill &mdash; career history and posts"),
        ("https://github.com/manzill-surolia", "GitHub",
         "manzill-surolia &mdash; RAG, Python scripts and 10+ private security repos"),
    ],
}


COPYRIGHT = '<p class="copyright">&copy; 2026 Manzill Surolia. All rights reserved.</p>'


def related(current: str, picks: tuple[str, str, str]) -> str:
    cards = [
        f'              <a class="related-card" href="{url}" rel="me">'
        f'<span class="rc-title">{title}</span>'
        f'<span class="rc-desc">{desc}</span></a>'
        for url, title, desc in PROFILE_LINKS.get(current, [])
    ]
    for slug in picks if not cards else ():
        title, _ = BY_SLUG[slug]
        cards.append(
            f'              <a class="related-card" href="{href(slug)}">'
            f'<span class="rc-title">{title}</span>'
            f'<span class="rc-desc">{meta_description(slug)}</span></a>'
        )
    return (
        "<!--RELATED-->\n"
        '          <section class="related" aria-labelledby="related-heading">\n'
        '            <h2 id="related-heading">Related pages</h2>\n'
        '            <div class="related-grid">\n'
        + "\n".join(cards) + "\n"
        "            </div>\n"
        "          </section>\n"
        f"          {COPYRIGHT}\n"
        "          <!--/RELATED-->"
    )


def replace_block(html: str, name: str, block: str, first_run: re.Pattern, first_sub: str,
                  path: Path) -> str:
    anchored = re.compile(rf"<!--{name}-->.*?<!--/{name}-->", re.DOTALL)
    if anchored.search(html):
        return anchored.sub(lambda _: block, html, count=1)
    new, n = first_run.subn(lambda m: first_sub.format(block=block, **m.groupdict()), html, count=1)
    if n != 1:
        sys.exit(f"{path}: cannot place the {name} block (expected markup not found)")
    return new


EYEBROW_RE = re.compile(r'<p class="eyebrow">[^<]*</p>')
ALLPAGES_ANY_RE = re.compile(r"\n\s*<!--ALLPAGES-->.*?<!--/ALLPAGES-->", re.DOTALL)
MORE_CARD_RE = re.compile(r'\n\s*<div class="editorial-card more-card">.*?</ul>\s*</div>', re.DOTALL)
SIDEBAR_RE = re.compile(r'\n\s*<aside class="sidebar">.*?</aside>', re.DOTALL)
ARTICLE_CLOSE = "</article>"
BACK_HOME_RE = re.compile(r'(?P<indent>[ \t]*)<p class="back-home">')
ARTICLE_END_RE = re.compile(r'(?P<indent>[ \t]*)</article>')
TABS_END_RE = re.compile(r'(?P<head><nav class="tabs"[^>]*>(?:(?!</nav>).)*?)(?P<indent>[ \t]*)</nav>', re.DOTALL)
CSS_RE = re.compile(r"/\* ARTICLE-LINKS.*?/\* /ARTICLE-LINKS \*/", re.DOTALL)
STYLE_OPEN_RE = re.compile(r"(?P<indent>[ \t]*)<style>")
PAGE_SCALE = ("<!--PAGESCALE-->\n"
              "    <!-- draws the page at --page-zoom on desktop; see scripts/build_article_links.py -->\n"
              f"    {PAGE_SCALE_JS}\n"
              "    <!--/PAGESCALE-->")


def build(slug: str, picks: tuple[str, str, str]) -> bool:
    path = ROOT / slug / "index.html" if slug else ROOT / "index.html"
    html = old = path.read_text(encoding="utf-8")

    html = replace_block(html, "PAGESCALE", PAGE_SCALE, STYLE_OPEN_RE, "{indent}{block}\n\n{indent}<style>",
                         path)
    html = replace_block(html, "TOPBAR", topbar(slug), EYEBROW_RE, "{block}", path)
    # The nav follows the article inside .layout (CSS shows it on the left): drop it (and the
    # retired "More analysis" card and "About the Author" sidebar) wherever it sits, then
    # put it back right after </article>.
    html = ALLPAGES_ANY_RE.sub("", html)
    html = MORE_CARD_RE.sub("", html)
    html = SIDEBAR_RE.sub("", html)
    if html.count(ARTICLE_CLOSE) != 1:
        sys.exit(f"{path}: expected exactly one {ARTICLE_CLOSE}")
    html = html.replace(ARTICLE_CLOSE, ARTICLE_CLOSE + "\n        " + all_pages(slug), 1)
    target = BACK_HOME_RE if BACK_HOME_RE.search(html) else ARTICLE_END_RE
    tail = '<p class="back-home">' if target is BACK_HOME_RE else "</article>"
    html = replace_block(html, "RELATED", related(slug, picks), target,
                         "          {block}\n\n{indent}" + tail, path)

    if TABS_END_RE.search(html) or "<!--OSS-->" in html:
        html = replace_block(html, "OSS", oss_block(), TABS_END_RE,
                             "{head}        {block}\n{indent}</nav>", path)

    if CSS_RE.search(html):
        html = CSS_RE.sub(lambda _: CSS, html, count=1)
    else:
        html = re.sub(r"\n([ \t]*)</style>", lambda m: "\n" + CSS + "\n" + m.group(1) + "</style>",
                      html, count=1)

    if html != old:
        path.write_text(html, encoding="utf-8")
        return True
    return False


def check() -> None:
    slugs = [s for s, *_ in PAGES]
    for slug, _, _, picks in PAGES:
        if len(set(picks)) != 3 or slug in picks or not set(picks) <= set(slugs):
            sys.exit(f"bad related picks for {slug or '/'}: {picks}")
        if not (ROOT / slug / "index.html").exists():
            sys.exit(f"missing page: {slug or '/'}")
    grouped = [s for _, group in NAV_GROUPS for s in group]
    if sorted(grouped) != sorted(slugs):
        missing = set(slugs) - set(grouped)
        extra = [s for s in grouped if grouped.count(s) > 1 or s not in slugs]
        sys.exit(f"NAV_GROUPS must hold every PAGES slug once; missing {sorted(missing)}, bad {sorted(set(extra))}")


def main() -> None:
    check()
    changed = [slug or "/" for slug, _, _, picks in PAGES if build(slug, picks)]
    print(f"updated {len(changed)} page(s): {', '.join(changed)}" if changed else "no changes")


if __name__ == "__main__":
    main()
