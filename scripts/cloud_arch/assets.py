"""Shared CSS and JS for the three cloud architecture pages (azure, aws, gcp)."""

WIDE_MQ = "(min-width: 1280px), (min-width: 1024px) and (hover: hover) and (pointer: fine)"

CSS = r"""
/* CLOUD-ARCH: one diagram with every service and the flows moving through it */
code { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: .88em; background: rgba(14,58,95,.07); padding: 1px 5px; border-radius: 5px; }
@media (prefers-color-scheme: dark) { code { background: rgba(255,255,255,.08); } }

.arch { margin: 12px 0 10px; }
.ar-ui { display: none; }
.js .ar-ui { display: block; }
.js .ar-list { display: none; }
.ar-list { margin: 10px 0 0; padding-left: 22px; }
.ar-list li { margin: 0 0 10px; }
.js .ar-ui { position: sticky; top: 62px; z-index: 6; background: var(--bg); padding: 4px 0 6px; }
@media (min-width: 1280px), (min-width: 1024px) and (hover: hover) and (pointer: fine) { .js .ar-ui { top: 0; } }
.ar-bar { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
.ar-bar button { font: 700 12.5px/1.2 Inter, system-ui, sans-serif; color: var(--text); background: var(--surface); border: 1px solid var(--border); border-radius: 999px; min-height: 32px; padding: 5px 11px; cursor: pointer; display: inline-flex; align-items: center; gap: 6px; white-space: nowrap; }
.ar-bar button:hover { border-color: var(--accent); }
.ar-bar button:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
.ar-bar button i { width: 10px; height: 10px; border-radius: 50%; background: var(--c); flex: 0 0 auto; }
.ar-bar button[aria-pressed="true"] { background: var(--brand); color: #fff; border-color: var(--brand); }
.ar-bar .ar-ctl2 { margin-left: auto; display: inline-flex; gap: 6px; }
@media (max-width: 700px) { .ar-bar { flex-wrap: nowrap; overflow-x: auto; scrollbar-width: thin; padding-bottom: 3px; } .ar-bar .ar-ctl2 { margin-left: 0; order: -1; } }
.ar-cap { margin: 8px 0 0; background: var(--surface); border: 1px solid var(--border); border-left: 4px solid var(--c, var(--accent)); border-radius: var(--radius); padding: 8px 14px; font-size: .88rem; line-height: 1.5; box-shadow: var(--shadow); height: 6.4em; overflow-y: auto; }
@media (max-width: 700px) { .ar-cap { height: 6.6em; font-size: .82rem; padding: 6px 12px; } }
.ar-cap details { margin-top: 4px; font-size: .8rem; color: var(--muted); }
.ar-cap summary { cursor: pointer; font-weight: 700; }
.ar-cap b { color: var(--text); }
.ar-svg { margin: 10px 0 0; background: #fff; border: 1px solid #dfe5ea; border-radius: 14px; padding: 6px; box-shadow: var(--shadow); }
.ar-note { font-size: .82rem; color: var(--muted); margin: 8px 0 0 !important; }
.ar-d { display: block; width: 100%; height: auto; font-family: Inter, system-ui, sans-serif; }
.ar-d.narrow { display: none; }
@media (max-width: 600px) { .ar-d.wide { display: none; } .ar-d.narrow { display: block; } }
.ar-d .ar-title { font-size: 14px; font-weight: 800; fill: #0f1a24; }
.ar-d .ar-sub { font-size: 10.5px; fill: #55636e; }
.ar-d .zb { fill: none; stroke: #cfd8e0; stroke-width: 1; }
.ar-d .outside > .zb { fill: #fff; stroke: #e03131; stroke-dasharray: 5 4; }
.ar-d .global > .zb { fill: #f8f9fa; stroke: #adb5bd; stroke-dasharray: 5 4; }
.ar-d .region > .zb { fill: #fcfdfe; stroke: #6c7a89; stroke-dasharray: 7 5; stroke-width: 1.2; }
.ar-d .hub > .zb, .ar-d .vnet > .zb { fill: #f1f7ff; stroke: #3b8ee6; stroke-width: 1.6; }
.ar-d .subnet > .zb { fill: #fff; stroke: #9cc8f3; }
.ar-d .plain > .zb { stroke: none; }
.ar-d .endpoints > .zb { fill: #fff; stroke: #9cc8f3; stroke-dasharray: 4 3; }
.ar-d .endpoints > .zh { font-size: 9.5px; fill: #1c6dd0; }
.ar-d .band > .zb { fill: #f6f8fa; stroke: #d3dae1; }
.ar-d .dr > .zb { fill: #fff; stroke: #0e3a5f; stroke-dasharray: 5 4; }
.ar-d .zh { font-size: 10px; font-weight: 700; fill: #2b3a48; }
.ar-d .region > .zh { font-size: 10.5px; font-weight: 800; fill: #0b7285; }
.ar-d .hub > .zh, .ar-d .vnet > .zh { fill: #1c6dd0; font-weight: 800; }
.ar-d .subnet > .zh { font-size: 9.5px; fill: #1c6dd0; }
.ar-d .e { fill: none; stroke: #8a96a3; stroke-width: 1; stroke-opacity: .55; }
.ar-d.focus .e { stroke-opacity: .08; }
.ar-d.all .e { stroke-opacity: .95; stroke-width: 1.3; stroke: #6b7885; }
.ar-d.wide.all .e { marker-end: url(#m-wide-g); }
.ar-d.narrow.all .e { marker-end: url(#m-narrow-g); }
.ar-d .n { cursor: pointer; transition: opacity .25s; }
.ar-d .n:focus { outline: none; }
.ar-d .nb { fill: #fff; stroke: transparent; stroke-width: 2.2; }
.ar-d .n:hover .nb, .ar-d .n:focus-visible .nb { stroke: #12a5b8; }
.ar-d .ag { fill: none; stroke: #3b4a58; stroke-width: 1.7; stroke-linecap: round; stroke-linejoin: round; }
.ar-d .nl { font-size: 11.5px; font-weight: 600; fill: #1b2733; }
.ar-d.narrow .nl { font-size: 12px; }
.ar-d.narrow .zh { font-size: 11px; }
.ar-d .n.pe .nl { font-weight: 500; fill: #3d4b59; }
.ar-d .n.gone image { opacity: .45; }
.ar-d .n.gone .nl { fill: #868e96; }
.ar-d.focus .n { opacity: .45; }
.ar-d.focus .n.hit { opacity: 1; }
.ar-d .n.hit .nb { stroke: var(--fc); }
.ar-d .n.pick .nb { fill: #e6fcf5; stroke: #12a5b8; }
.ar-d .zt { fill: #fff; stroke: #3b8ee6; stroke-dasharray: 2 1.5; }
.ar-d .ztl { font-size: 8px; font-weight: 700; fill: #1c6dd0; }
.ar-d .f { display: none; }
.ar-d .f.on { display: inline; }
.ar-d .fe { fill: none; stroke-width: 2.2; }
.ar-d .lb { fill: #fff; fill-opacity: .94; }
.ar-d .fl { font-size: 10.5px; font-weight: 700; }
.ar-d.narrow .fl { font-size: 11px; }
.ar-d .bd circle { stroke: #fff; stroke-width: 1.5; }
.ar-d .bd text { font-size: 10px; font-weight: 800; fill: #fff; }
.ar-d .ar-dot { stroke: #fff; stroke-width: 1.6; }
.svc-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(300px, 1fr)); gap: 12px; margin: 12px 0 6px; }
.al-cat { background: var(--surface); border: 1px solid var(--border); border-top: 4px solid var(--c); border-radius: var(--radius); padding: 12px 16px; box-shadow: var(--shadow); }
.al-cat h3 { margin: 0 0 6px; font-size: 1rem; font-weight: 800; display: flex; align-items: center; gap: 8px; }
.al-cat h3::before { content: ""; width: 12px; height: 12px; border-radius: 3px; background: var(--c); flex: 0 0 auto; }
.al-cat ul { margin: 0; padding: 0; list-style: none; }
.al-cat li { padding: 6px 0; border-bottom: 1px solid var(--border); font-size: .88rem; line-height: 1.45; }
.al-cat li:last-child { border-bottom: 0; }

.rg-wrap { overflow-x: auto; -webkit-overflow-scrolling: touch; margin: 14px 0 8px; }
.rgrid { display: grid; grid-template-columns: 170px repeat(5, minmax(96px, 1fr)); gap: 4px; min-width: 660px; font-size: .82rem; }
.rgrid .h { font-weight: 800; text-align: center; padding: 8px 4px 6px; line-height: 1.25; }
.rgrid .h small { display: block; font-weight: 600; color: var(--muted); font-size: .74rem; margin-top: 2px; }
.rgrid .rl { font-weight: 700; padding: 8px 8px 8px 0; display: flex; align-items: center; line-height: 1.25; }
.rgrid .c { border-radius: 7px; padding: 8px 4px; text-align: center; font-weight: 700; display: flex; align-items: center; justify-content: center; }
.rgrid .c.y { background: var(--brand); color: #fff; }
.rgrid .c.p { background: rgba(18,165,184,.16); color: var(--link); }
.rgrid .c.s { background: repeating-linear-gradient(135deg, rgba(18,165,184,.16) 0 8px, rgba(14,58,95,.16) 8px 16px); color: var(--text); }
@media (prefers-color-scheme: dark) { .rgrid .c.y { background: #1d5a8a; } }
.rg-key { display: flex; flex-wrap: wrap; gap: 14px; font-size: .84rem; color: var(--muted); margin: 6px 0 0; }
.rg-key span::before { content: ""; display: inline-block; width: 12px; height: 12px; border-radius: 3px; margin-right: 6px; vertical-align: -1px; }
.rg-key .y::before { background: var(--brand); }
.rg-key .p::before { background: rgba(18,165,184,.35); }
.rg-key .s::before { background: repeating-linear-gradient(135deg, rgba(18,165,184,.4) 0 4px, rgba(14,58,95,.4) 4px 8px); }

table.data-table tr.grp td { background: var(--surface); font-weight: 800; font-size: .8rem; letter-spacing: .05em; text-transform: uppercase; color: var(--muted); padding-top: 14px; border-left: 4px solid var(--c); }
table.data-table td.own { font-weight: 700; }
table.data-table th.own { background: var(--brand-dark); }
table.data-table td .gone { color: var(--muted); font-style: italic; }
"""

# After /* /ARTICLE-LINKS */ so it wins over the shared layout; build_article_links.py leaves it alone.
WIDE_CSS = """/* CLOUD-ARCH-WIDE: on these three pages the desktop layout drops the "On this page" column
   so the diagram and tables get the full width; paragraphs stay 790px wide. */
@media """ + WIDE_MQ + """ {
  body.wide-article main > .tabs { display: none; }
  body.wide-article main > .tabs ~ .layout { grid-column: 1 / -1; }
  body.wide-article .topbar .top-showcase { margin-right: 0; }
  body.wide-article .ar-ctl { top: 0; }
}
body.wide-article article.content > section > p, body.wide-article ul.takeaways, body.wide-article .rg-key { max-width: 790px; }
/* /CLOUD-ARCH-WIDE */"""

JS = r"""
    <script>
    (function () {
      var box = document.getElementById('arch'), src = document.getElementById('arch-data');
      if (!box || !src) return;
      var A = JSON.parse(src.textContent), NS = 'http://www.w3.org/2000/svg';
      var reduce = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
      var cap = box.querySelector('.ar-cap'), bar = box.querySelector('.ar-bar');
      var svgs = [].slice.call(box.querySelectorAll('svg.ar-d'));
      function cur() { for (var i = 0; i < svgs.length; i++) if (svgs[i].getBoundingClientRect().width > 0) return svgs[i]; return svgs[0]; }
      var sel = 0, pick = null, auto = !reduce, timer = null, raf = null, all = false;
      var btns = A.flows.map(function (f, i) {
        var b = document.createElement('button'); b.type = 'button';
        b.innerHTML = '<i style="--c:' + f.c + '"></i>' + f.t;
        b.addEventListener('click', function () { stop(); pick = null; all = false; select(i); });
        bar.appendChild(b); return b;
      });
      var ctl = document.createElement('span'); ctl.className = 'ar-ctl2'; bar.appendChild(ctl);
      var allB = document.createElement('button'); allB.type = 'button'; allB.textContent = 'All connections'; ctl.appendChild(allB);
      var pb = document.createElement('button'); pb.type = 'button'; ctl.appendChild(pb);
      allB.addEventListener('click', function () { stop(); pick = null; all = true; apply(); });
      pb.addEventListener('click', function () { if (auto) stop(); else { auto = true; arm(); pick = null; all = false; select(sel); } });
      function arm() { clearInterval(timer); pb.textContent = auto ? '\u275A\u275A Pause' : '\u25B6 Play';
        pb.setAttribute('aria-pressed', String(auto));
        if (auto) timer = setInterval(function () { pick = null; select((sel + 1) % A.flows.length); }, 9000); }
      function stop() { auto = false; arm(); }
      function select(i) { sel = i; all = false; apply(); }
      function apply() {
        var f = A.flows[sel];
        btns.forEach(function (b, i) { b.setAttribute('aria-pressed', String(!all && i === sel)); });
        allB.setAttribute('aria-pressed', String(all));
        svgs.forEach(function (s) {
          s.classList.toggle('all', all); s.classList.toggle('focus', !all);
          [].forEach.call(s.querySelectorAll('.f'), function (g) { g.classList.toggle('on', !all && +g.getAttribute('data-f') === sel); });
          [].forEach.call(s.querySelectorAll('.n'), function (n) {
            var id = n.getAttribute('data-id'), on = !all && f.o.indexOf(id) >= 0;
            n.classList.toggle('hit', on); n.classList.toggle('pick', id === pick);
            if (on) n.style.setProperty('--fc', f.c);
          });
        });
        var h = '';
        if (pick) { var I = A.info[pick]; h += '<b>' + I.full + '</b>' + (I.desc ? ' &mdash; ' + I.desc : '') + '<br>'; }
        if (all) { h += '<b>All connections.</b> ' + A.allText; cap.style.setProperty('--c', '#6b7885'); }
        else {
          h += '<b>' + (sel + 1) + ' &middot; ' + f.t + '.</b> ' + f.d;
          h += '<details><summary>Steps</summary>' + f.o.map(function (id, k) { return '<b>' + (k + 1) + '</b> ' + A.info[id].label; }).join(' &rarr; ') + '</details>';
          cap.style.setProperty('--c', f.c);
        }
        cap.innerHTML = h;
        run();
      }
      function run() {
        cancelAnimationFrame(raf);
        svgs.forEach(function (s) { var d = s.querySelector('.ar-dot'); if (d) d.remove(); });
        if (reduce || all) return;
        var s = cur(), g = s.querySelector('.f[data-f="' + sel + '"]');
        if (!g) return;
        var hops = [].map.call(g.querySelectorAll('.fe'), function (p) { var L = p.getTotalLength(); return { p: p, L: L, d: 380 + L * 1.6 }; });
        var total = hops.reduce(function (t, h) { return t + h.d; }, 0) + 500;
        var dot = document.createElementNS(NS, 'circle'); dot.setAttribute('class', 'ar-dot'); dot.setAttribute('r', '4.5');
        dot.setAttribute('fill', A.flows[sel].c); s.appendChild(dot);
        var t0 = performance.now();
        (function tick(t) {
          var x = (t - t0) % total, i = 0;
          while (i < hops.length && x > hops[i].d) { x -= hops[i].d; i++; }
          if (i >= hops.length) dot.setAttribute('opacity', '0');
          else { var q = hops[i].p.getPointAtLength(hops[i].L * x / hops[i].d); dot.setAttribute('opacity', '1'); dot.setAttribute('cx', q.x); dot.setAttribute('cy', q.y); }
          raf = requestAnimationFrame(tick);
        })(t0);
      }
      svgs.forEach(function (s) {
        [].forEach.call(s.querySelectorAll('.n'), function (n) {
          var go = function () { stop(); cap.scrollTop = 0; var id = n.getAttribute('data-id'); pick = id; all = false;
            var fs = []; A.flows.forEach(function (f, i) { if (f.o.indexOf(id) >= 0) fs.push(i); });
            select(fs.indexOf(sel) >= 0 ? sel : (fs.length ? fs[0] : sel)); };
          n.addEventListener('click', go);
          n.addEventListener('keydown', function (e) { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); go(); } });
        });
      });
      var mq = window.matchMedia('(max-width: 600px)');
      if (mq.addEventListener) mq.addEventListener('change', run);
      arm(); apply();
      if ('IntersectionObserver' in window) {   // no flow-switching while the diagram is off screen
        new IntersectionObserver(function (es) { es.forEach(function (e) {
          if (!e.isIntersecting) clearInterval(timer); else if (auto) arm();
        }); }).observe(box);
      }
    })();
    </script>
"""
