"""Shared CSS for the three cloud architecture pages (azure, aws, gcp). No script: the diagram is a static SVG.
It has no panel of its own: it sits on the page background and takes its colours from the site's theme tokens
(--bg, --surface, --text, --muted, --border, --link, --accent), so it follows light and dark mode."""

CSS = r"""
/* CLOUD-ARCH: one static network diagram with every service and every connection */
.ar-svg { margin: 14px 0 0; padding: 0; background: none; border: 0; }
.ar-note { font-size: .82rem; color: var(--muted); margin: 8px 0 0 !important; }
/* phones: just the diagram (owner, Dec 2026); the text stays in the HTML for search engines */
@media (max-width: 600px) {
  .hero .sub, main > nav.tabs, #overview, .ar-note, .ar-region, #sources { display: none; }
  .ar-svg { margin-top: 4px; }
}
.ar-d { display: block; width: 100%; height: auto; font-family: Inter, system-ui, sans-serif;
  --ad-line: #95a1ad; --ad-vnet: #3b8ee6; --ad-vnet-fill: rgba(59,142,230,.06); --ad-subnet: rgba(59,142,230,.42);
  --ad-out: #e03131; --ad-tint: rgba(15,26,36,.03); }
@media (prefers-color-scheme: dark) {
  .ar-d { --ad-line: #6f7c89; --ad-vnet: #4c9be8; --ad-vnet-fill: rgba(76,155,232,.07); --ad-subnet: rgba(76,155,232,.38);
    --ad-out: #f06a6a; --ad-tint: rgba(255,255,255,.025); }
}
.ar-d.narrow { display: none; }
@media (max-width: 600px) { .ar-d.wide { display: none; } .ar-d.narrow { display: block; } }
.ar-d .ar-title { font-size: 14px; font-weight: 800; fill: var(--text); }
.ar-d .zb { fill: none; stroke: var(--border); stroke-width: 1; }
.ar-d .outside > .zb { stroke: var(--ad-out); stroke-dasharray: 5 4; }
.ar-d .global > .zb { fill: var(--ad-tint); stroke: var(--muted); stroke-opacity: .6; stroke-dasharray: 5 4; }
.ar-d .region > .zb { stroke: var(--muted); stroke-dasharray: 7 5; stroke-width: 1.2; }
.ar-d .hub > .zb, .ar-d .vnet > .zb { fill: var(--ad-vnet-fill); stroke: var(--ad-vnet); stroke-width: 1.5; }
.ar-d .subnet > .zb { fill: var(--surface); stroke: var(--ad-subnet); }
.ar-d .plain > .zb { stroke: none; }
.ar-d .endpoints > .zb { fill: var(--surface); stroke: var(--ad-subnet); stroke-dasharray: 4 3; }
.ar-d .band > .zb { fill: var(--surface); stroke: var(--border); }
.ar-d .dr > .zb { stroke: var(--link); stroke-dasharray: 5 4; }
.ar-d .zh { font-size: 10.5px; font-weight: 700; fill: var(--text); }
.ar-d .region > .zh { font-size: 10.5px; font-weight: 800; fill: var(--accent); }
.ar-d .hub > .zh, .ar-d .vnet > .zh { fill: var(--link); font-weight: 800; }
.ar-d .subnet > .zh, .ar-d .endpoints > .zh { font-size: 10px; fill: var(--link); }
.ar-d .e { fill: none; stroke: var(--ad-line); stroke-width: 1.1; }
.ar-d .mk { fill: var(--ad-line); }
.ar-d .nb { fill: none; stroke: none; }
.ar-d .ag { fill: none; stroke: var(--text); stroke-width: 1.7; vector-effect: non-scaling-stroke; stroke-linecap: round; stroke-linejoin: round; }
.ar-d .nl { font-size: 11.5px; font-weight: 600; fill: var(--text); }
.ar-d.narrow .nl { font-size: 11px; }
.ar-d.narrow .zh { font-size: 11px; }
.ar-d.narrow .subnet > .zh, .ar-d.narrow .endpoints > .zh { font-size: 10.5px; }
.ar-d .n.pe .nl { font-weight: 500; }
.ar-d .zt { fill: var(--surface); stroke: var(--ad-vnet); stroke-dasharray: 2 1.5; }
.ar-d .ztl { font-size: 9.5px; font-weight: 700; fill: var(--link); }
"""
