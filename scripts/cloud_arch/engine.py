"""Build-time network diagram: lays out the spec, routes every edge with an orthogonal A*
that never crosses a node, places labels near their arrows, and emits a static SVG.
Stdlib only."""
import heapq
import itertools
import html
import re

NW, IC, LH = 104, 36, 12          # node footprint width, icon size, label line height
NH = IC + 6 + 2 * LH + 2          # node height: icon + gap + two label lines
GAPX, GAPY = 12, 26               # between nodes in a grid (GAPY doubles as a routing channel)
CELL = 4                          # routing grid cell

HDR = {"endpoints": 20, "outside": 22, "global": 22, "band": 22, "dr": 22, "subnet": 20, "plain": 18, "vnet": 24, "hub": 24, "region": 26}
PAD = {"endpoints": 8, "outside": 10, "global": 10, "band": 10, "dr": 10, "subnet": 8, "plain": 6, "vnet": 10, "hub": 10, "region": 12}
ROWGAP = 16


def esc(s):
    return html.escape(html.unescape(s), quote=True)


def plain(s):
    return html.unescape(re.sub(r"<[^>]+>", "", s))


# ---------------------------------------------------------------- layout
class Layout:
    def __init__(self, spec_rows, W, narrow):
        self.W, self.narrow = W, narrow
        self.nodes = {}      # id -> dict(x, y) top-left of node footprint
        self.boxes = []      # containers: dict(kind, label, x, y, w, h)
        y = 60 if narrow else 40
        self.top = y
        h = self.rows(spec_rows, 4, y, W - 8, depth=0)
        self.H = y + h + 8

    def min_w(self, b):
        p = PAD[b["kind"]]
        if b["t"] == "group":
            return NW + 2 * p
        return max(sum(self.min_w(c) for c in row) + GAPX * (len(row) - 1) for row in b["rows"]) + 2 * p

    def rows(self, rows, x, y, w, depth):
        if self.narrow:   # on phones, blocks marked defer=True move below the next row
            out, wait = [], []
            for row in rows:
                keep = [b for b in row if not b.get("defer")]
                if keep:
                    out.append(keep)
                if wait:
                    out.append(wait)
                    wait = []
                wait += [b for b in row if b.get("defer")]
            if wait:
                out.append(wait)
            rows = out
        cy = y
        for row in rows:
            cy += self.row(row, x, cy, w, depth) + ROWGAP
        return cy - y - ROWGAP

    def row(self, row, x, y, w, depth):
        stack = self.narrow and len(row) > 1
        if not stack:
            ws = [b.get("w") or max(1, len(b.get("nodes", [])) or 4) for b in row]
            tot = sum(ws)
            avail = w - GAPX * (len(row) - 1)
            widths = [avail * a / tot for a in ws]
            if any(wd < self.min_w(b) - 0.5 for wd, b in zip(widths, row)):
                stack = True
        if stack:
            cy = y
            for b in row:
                cy += self.block(b, x, cy, w, depth) + ROWGAP
            return cy - y - ROWGAP
        hs, cx, start = [], x, len(self.boxes)
        recs = []
        for b, wd in zip(row, widths):
            n0 = len(self.boxes)
            hs.append(self.block(b, cx, y, wd, depth))
            recs.append(n0)
            cx += wd + GAPX
        mh = max(hs)
        for n0 in recs:                      # stretch siblings to the row height
            self.boxes[n0]["h"] = mh
        return mh

    def block(self, b, x, y, w, depth):
        k, p, hd = b["kind"], PAD[b["kind"]], HDR[b["kind"]]
        rec = {"kind": k, "label": b["label"], "x": x, "y": y, "w": w, "h": 0, "depth": depth}
        self.boxes.append(rec)
        if b["t"] == "group":
            n = len(b["nodes"])
            cols = max(1, min(n, int((w - 2 * p + GAPX) // (NW + GAPX))))
            rows = -(-n // cols)
            for i, nid in enumerate(b["nodes"]):
                r, c = divmod(i, cols)
                inrow = min(cols, n - r * cols)
                rw = inrow * NW + (inrow - 1) * GAPX
                x0 = x + (w - rw) / 2
                self.nodes[nid] = {"x": x0 + c * (NW + GAPX), "y": y + hd + p + r * (NH + GAPY), "box": rec}
            h = hd + p + rows * NH + (rows - 1) * GAPY + p
        else:
            h = hd + p + self.rows(b["rows"], x + p, y + hd + p, w - 2 * p, depth + 1) + p
        rec["h"] = h
        return h


# ---------------------------------------------------------------- routing
class Router:
    def __init__(self, L, labels, px=6.6, scaled=(), extra=()):
        self.L = L
        self.portuse = {}
        self.gw, self.gh = int(L.W // CELL) + 2, int(L.H // CELL) + 2
        self.block = bytearray(self.gw * self.gh)
        self.used = {}
        self.rects = []
        for nid, n in L.nodes.items():
            lines = labels[nid]
            lw = max(len(l) for l in lines) * px + 6
            cx = n["x"] + NW / 2
            icon = (cx - IC / 2 - 3, n["y"] - 3, IC + 6, IC + 6)
            lab = (cx - lw / 2, n["y"] + IC + 2, lw, len(lines) * LH + 4)
            if nid in scaled:   # room for the Z1 Z2 Z3 tags under the label
                lab = (min(cx - lw / 2, cx - 38), n["y"] + IC + 2, max(lw, 76), len(lines) * LH + 4 + 15)
            n["icon"], n["lab"], n["cx"] = icon, lab, cx
            self.rects += [icon, lab]
            self.fill(icon, 1)
            self.fill(lab, 1)
        for r in extra:                       # e.g. the NSG badge images on subnets
            self.fill(r, 1)
            self.rects.append(r)
        self.near = bytearray(self.gw * self.gh)   # a ring around every icon: allowed, but costs more
        for nid, n in L.nodes.items():
            ic = n["icon"]
            x0, y0 = int((ic[0] - CELL) // CELL), int((ic[1] - CELL) // CELL)
            x1, y1 = int((ic[0] + ic[2] + CELL) // CELL), int((ic[1] + ic[3] + CELL) // CELL)
            for gy in range(max(0, y0), min(self.gh, y1 + 1)):
                for gx in range(max(0, x0), min(self.gw, x1 + 1)):
                    self.near[gy * self.gw + gx] = 1
        for b in L.boxes:                     # headers are text: keep lines off them
            hdr = (b["x"] + 4, b["y"] + 2, min(b["w"] - 8, len(plain(b["label"])) * 6.4 + 30), HDR[b["kind"]] - 6)
            b["hdr"] = hdr
            self.fill(hdr, 1)
            self.rects.append(hdr)

    def fill(self, r, v):
        x0, y0 = int(r[0] // CELL), int(r[1] // CELL)
        x1, y1 = int((r[0] + r[2]) // CELL), int((r[1] + r[3]) // CELL)
        for gy in range(max(0, y0), min(self.gh, y1 + 1)):
            row = gy * self.gw
            for gx in range(max(0, x0), min(self.gw, x1 + 1)):
                self.block[row + gx] = v

    def ports(self, nid):
        n = self.L.nodes[nid]
        cx, ic, lab = n["cx"], n["icon"], n["lab"]
        my = ic[1] + ic[3] / 2
        return {  # name: (boundary point, port point outside the obstacle, direction)
            "t": ((cx, ic[1] + 3), (cx, ic[1] - CELL * 1.5), (0, -1)),
            "b": ((cx, lab[1] + lab[3]), (cx, lab[1] + lab[3] + CELL * 1.5), (0, 1)),
            "l": ((ic[0] + 3, my), (ic[0] - CELL * 1.5, my), (-1, 0)),
            "r": ((ic[0] + ic[2] - 3, my), (ic[0] + ic[2] + CELL * 1.5, my), (1, 0)),
        }

    def cell(self, p):
        return int(p[0] // CELL), int(p[1] // CELL)

    def route(self, a, b):
        pa, pb = self.ports(a), self.ports(b)
        A, B = self.L.nodes[a], self.L.nodes[b]
        dx, dy = B["cx"] - A["cx"], B["y"] - A["y"]

        def pref(name, sign):
            d = {"t": (0, -1), "b": (0, 1), "l": (-1, 0), "r": (1, 0)}[name]
            v = (d[0] * dx + d[1] * dy) * sign
            return 0 if v > 0 else 30

        starts, goals = {}, {}
        pu = self.portuse
        for nm, (bp, pp, d) in pa.items():
            c = self.cell(pp)
            if 0 <= c[0] < self.gw and 0 <= c[1] < self.gh:
                starts[c] = (pref(nm, 1) + (40 if "in" in pu.get((a, nm), ()) else 0), nm)
        for nm, (bp, pp, d) in pb.items():
            c = self.cell(pp)
            if 0 <= c[0] < self.gw and 0 <= c[1] < self.gh:
                goals[c] = (pref(nm, -1) + (40 if "out" in pu.get((b, nm), ()) else 0), nm)
        gw, blk, used, near = self.gw, self.block, self.used, self.near
        gx_t = [g[0] for g in goals]
        gy_t = [g[1] for g in goals]

        def h(x, y):
            return min(abs(x - a) + abs(y - b) for a, b in zip(gx_t, gy_t))

        # state: (x, y, dir); dir 0..3 = up, down, left, right
        DIRS = ((0, -1), (0, 1), (-1, 0), (1, 0))
        openq, best, prev = [], {}, {}
        tick = itertools.count()
        for c, (cost, nm) in starts.items():
            d = {"t": 0, "b": 1, "l": 2, "r": 3}[nm]
            s = (c[0], c[1], d)
            best[s] = cost
            heapq.heappush(openq, (cost + h(*c), cost, next(tick), s))
        end = None
        while openq:
            f, g, _, s = heapq.heappop(openq)
            if s[0] == "F":                       # a goal, its port cost already paid
                end = s[1]
                break
            if g > best.get(s, 1e18):
                continue
            x, y, d = s
            if (x, y) in goals:
                gc = g + goals[(x, y)][0]
                heapq.heappush(openq, (gc, gc, next(tick), ("F", s)))
                continue
            for nd, (mx, my) in enumerate(DIRS):
                if (nd ^ 1) == d and nd // 2 == d // 2:   # no reversing
                    continue
                nx, ny = x + mx, y + my
                if not (0 <= nx < gw and 0 <= ny < self.gh):
                    continue
                if blk[ny * gw + nx] and (nx, ny) not in goals:
                    continue
                cost = g + 1 + (6 if nd != d else 0) + used.get((nx, ny, nd // 2), 0) + (6 if near[ny * gw + nx] else 0)
                ns = (nx, ny, nd)
                if cost < best.get(ns, 1e18):
                    best[ns] = cost
                    prev[ns] = s
                    heapq.heappush(openq, (cost + h(nx, ny), cost, next(tick), ns))
        if end is None:
            return None
        cells = []
        s = end
        while s in prev:
            cells.append(s)
            s = prev[s]
        cells.append(s)
        cells.reverse()
        for (x, y, d) in cells:   # soft penalty: later edges keep their distance
            used[(x, y, d // 2)] = used.get((x, y, d // 2), 0) + 6
            for k1, c1 in ((1, 4), (2, 2)):
                for (ox, oy) in ((k1, 0), (-k1, 0)) if d // 2 == 0 else ((0, k1), (0, -k1)):
                    k = (x + ox, y + oy, d // 2)
                    used[k] = used.get(k, 0) + c1
        sname = starts[(cells[0][0], cells[0][1])][1]
        gname = goals[(cells[-1][0], cells[-1][1])][1]
        self.portuse.setdefault((a, sname), set()).add("out")
        self.portuse.setdefault((b, gname), set()).add("in")
        pts = [pa[sname][0]]
        for (x, y, d) in cells:
            pts.append(((x + .5) * CELL, (y + .5) * CELL))
        pts.append(pb[gname][0])
        # snap first/last runs to the boundary point's axis
        if sname in "tb":
            pts[1] = (pts[0][0], pts[1][1])
        else:
            pts[1] = (pts[1][0], pts[0][1])
        if gname in "tb":
            pts[-2] = (pts[-1][0], pts[-2][1])
        else:
            pts[-2] = (pts[-2][0], pts[-1][1])
        return simplify(pts)


def simplify(pts):
    out = [pts[0]]
    for p in pts[1:]:
        if abs(p[0] - out[-1][0]) < .01 and abs(p[1] - out[-1][1]) < .01:
            continue
        out.append(p)
    # make every segment axis-aligned (insert an elbow where needed)
    o2 = [out[0]]
    for p in out[1:]:
        q = o2[-1]
        if abs(p[0] - q[0]) > .01 and abs(p[1] - q[1]) > .01:
            o2.append((q[0], p[1]))
        o2.append(p)
    res = [o2[0]]
    for i in range(1, len(o2) - 1):
        a, b, c = res[-1], o2[i], o2[i + 1]
        if (abs(a[0] - b[0]) < .01 and abs(b[0] - c[0]) < .01) or (abs(a[1] - b[1]) < .01 and abs(b[1] - c[1]) < .01):
            continue
        res.append(b)
    res.append(o2[-1])
    return res


def path_d(P, r=6):
    d = "M%.1f %.1f" % P[0]
    for i in range(1, len(P) - 1):
        p, q, n = P[i], P[i - 1], P[i + 1]
        l1 = abs(p[0] - q[0]) + abs(p[1] - q[1])
        l2 = abs(n[0] - p[0]) + abs(n[1] - p[1])
        rr = min(r, l1 / 2, l2 / 2)
        if rr < .5:
            d += " L%.1f %.1f" % p
            continue
        a = (p[0] - (p[0] - q[0]) / l1 * rr, p[1] - (p[1] - q[1]) / l1 * rr)
        b = (p[0] + (n[0] - p[0]) / l2 * rr, p[1] + (n[1] - p[1]) / l2 * rr)
        d += " L%.1f %.1f Q%.1f %.1f %.1f %.1f" % (a + p + b)
    return d + " L%.1f %.1f" % P[-1]


def overlap(a, b):
    return a[0] < b[0] + b[2] and b[0] < a[0] + a[2] and a[1] < b[1] + b[3] and b[1] < a[1] + a[3]


def seg_hits(r, segs, pad=2):
    x, y, w, h = r[0] - pad, r[1] - pad, r[2] + 2 * pad, r[3] + 2 * pad
    for (p, q) in segs:
        if abs(p[1] - q[1]) < .01:
            if y <= p[1] <= y + h and min(p[0], q[0]) <= x + w and max(p[0], q[0]) >= x:
                return True
        elif x <= p[0] <= x + w and min(p[1], q[1]) <= y + h and max(p[1], q[1]) >= y:
            return True
    return False


def place_label(P, text, obstacles, placed, W, H, others=(), cw=5.6, lh=13):
    w, h = len(text) * cw + 8, lh
    segs = list(zip(P[:-1], P[1:]))

    def cands(minlen, fracs, offs):
        out = []
        for p, q in reversed(segs):                    # start next to the target
            L = abs(q[0] - p[0]) + abs(q[1] - p[1])
            if L < minlen:
                continue
            horiz = abs(q[1] - p[1]) < .01
            for frac in fracs:
                mx, my = p[0] + (q[0] - p[0]) * frac, p[1] + (q[1] - p[1]) * frac
                for k in offs:
                    if horiz:
                        out += [(mx - w / 2, my - h - 2 - k), (mx - w / 2, my + 2 + k)]
                    else:
                        out += [(mx + 4 + k, my - h / 2), (mx - w - 4 - k, my - h / 2)]
        for p in P[1:-1]:                              # beside each bend
            out += [(p[0] + 4, p[1] + 3), (p[0] - w - 4, p[1] + 3), (p[0] + 4, p[1] - h - 3), (p[0] - w - 4, p[1] - h - 3)]
        return out
    tiers = [cands(10, (.72, .5, .28, .88, .12), (0,)), cands(4, (.95, .72, .5, .28, .05), (8, 16))]
    ring = []                                         # last resort: nearest free spot around each hop
    for p, q in reversed(segs):
        mx, my = (p[0] + q[0]) / 2, (p[1] + q[1]) / 2
        for dd in range(6, 96, 6):
            for k in range(-dd, dd + 1, 6):
                for (ox, oy) in ((k, -dd), (k, dd), (-dd, k), (dd, k)):
                    ring.append((mx + ox - w / 2, my + oy - h / 2))
    tiers.append(ring)
    for strict in (True, False):
        for tier in tiers:
            for (x, y) in tier:
                r = (x, y, w, h)
                if x < 2 or x + w > W - 2 or y < 40 or y + h > H - 2:
                    continue
                if any(overlap(r, o) for o in obstacles) or any(overlap(r, o) for o in placed):
                    continue
                if strict and seg_hits(r, others):
                    continue
                placed.append(r)
                return r
    return None


# ---------------------------------------------------------------- SVG
ACTOR_GLYPH = {
    "web": "M5 7h26v17H5zM2 27h32",
    "app": "M12 4h12v28H12zM17 28h2",
    "phone": "M9 5l5 1 2 6-3 2.5a16 16 0 0 0 8 8l2.5-3 6 2 1 5c-.5 2-2 3-4 3C14 31 4 21 5 9c0-2 1-3.5 4-4z",
    "office": "M6 32V6h15v26M21 13h9v19M10 11h3M15 11h3M10 16h3M15 16h3M10 21h3M15 21h3M10 26h3M15 26h3M3 32h30",
    "things": "M14 20h8v11h-8zM10 15a11 11 0 0 1 16 0M6 10a17 17 0 0 1 24 0",
    "dev": "M12 10L4 18l8 8M24 10l8 8-8 8M20 7l-4 22",
}


def render(slug, L, labels, info, icons, flows, routes, cls, nsg_word="Network security group", extra=()):
    """labels: id -> [lines]; info: id -> dict(full, desc, fam_col, scaled, gone); icons: id -> href;
    flows: [(title, color, [(a,b,label), ...])]; routes: (a,b) -> points."""
    W, H = L.W, L.H
    o = [f'<svg class="ar-d {cls}" viewBox="0 0 {W:.0f} {H:.0f}" role="img" aria-label="{esc(info["_aria"])}" xmlns="http://www.w3.org/2000/svg">']
    o.append("<defs>")
    o.append('<marker id="m-%s-g" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="6" markerHeight="6" orient="auto-start-reverse"><path d="M0 0L8 4L0 8z" fill="#7b8794"/></marker>' % cls)
    for i, (t, c, E) in enumerate(flows):
        o.append(f'<marker id="m-{cls}-{i}" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="6" markerHeight="6" orient="auto-start-reverse"><path d="M0 0L8 4L0 8z" fill="{c}"/></marker>')
    o.append("</defs>")
    o.append(f'<text class="ar-title" x="{W/2:.0f}" y="18" text-anchor="middle">{esc(info["_title"])}</text>')
    if L.narrow:
        o.append(f'<text class="ar-sub" x="{W/2:.0f}" y="34" text-anchor="middle">Illustrative network diagram of every service on this page.</text>')
        o.append(f'<text class="ar-sub" x="{W/2:.0f}" y="48" text-anchor="middle">Not the company&#8217;s actual architecture.</text>')
    else:
        o.append(f'<text class="ar-sub" x="{W/2:.0f}" y="33" text-anchor="middle">Illustrative network diagram: every service on this page. Not the company&#8217;s actual architecture.</text>')
    # containers
    o.append('<g class="zc">')
    for b in sorted(L.boxes, key=lambda b: b["depth"]):
        k = b["kind"]
        o.append(f'<g class="z {k}"><rect class="zb" x="{b["x"]:.1f}" y="{b["y"]:.1f}" width="{b["w"]:.1f}" height="{b["h"]:.1f}" rx="{10 if k in ("region","outside","global","band","dr") else 6}"/>')
        tx = b["x"] + 9
        if k in ("vnet", "hub") and icons.get("_vnet"):
            o.append(f'<image href="{icons["_vnet"]}" x="{b["x"]+7:.1f}" y="{b["y"]+4:.1f}" width="16" height="16"/>')
            tx += 18
        if k == "subnet" and icons.get("_nsg"):
            o.append(f'<image href="{icons["_nsg"]}" x="{b["x"]+b["w"]-20:.1f}" y="{b["y"]+3:.1f}" width="14" height="14"><title>{esc(nsg_word)}</title></image>')
        if k != "plain":
            o.append(f'<text class="zh" x="{tx:.1f}" y="{b["y"]+ (15 if k=="subnet" else 16):.1f}">{esc(plain(b["label"]))}</text>')
        o.append("</g>")
    o.append("</g>")
    # base mesh: every connection once, faint, no arrowheads
    o.append('<g class="ze">')
    for (a, b), P in routes.items():
        if P:
            o.append(f'<path class="e" d="{path_d(P)}"/>')
    o.append("</g>")
    # nodes
    o.append('<g class="zn">')
    for nid, n in L.nodes.items():
        I = info[nid]
        cx = n["cx"]
        extra = " gone" if I.get("gone") else ""
        extra += " pe" if nid.startswith("pe.") else ""
        o.append(f'<g class="n{extra}" data-id="{nid}" tabindex="0" role="button" aria-label="{esc(I["full"])}">')
        o.append(f'<title>{esc(I["full"])}{" &#8212; " + esc(plain(I["desc"])) if I["desc"] else ""}</title>')
        o.append(f'<rect class="nb" x="{cx-IC/2-4:.1f}" y="{n["y"]-4:.1f}" width="{IC+8}" height="{IC+8}" rx="8"/>')
        if nid in ACTOR_GLYPH:
            o.append(f'<path class="ag" d="{ACTOR_GLYPH[nid]}" transform="translate({cx-18:.1f} {n["y"]:.1f})"/>')
        else:
            o.append(f'<image href="{icons[nid]}" x="{cx-IC/2:.1f}" y="{n["y"]:.1f}" width="{IC}" height="{IC}"/>')
        for i, line in enumerate(labels[nid]):
            o.append(f'<text class="nl" x="{cx:.1f}" y="{n["y"]+IC+14+i*LH:.1f}" text-anchor="middle">{esc(line)}</text>')
        if I.get("scaled"):
            zy = n["lab"][1] + n["lab"][3] - 14
            for z in range(3):
                zx = cx - 35 + z * 24
                o.append(f'<rect class="zt" x="{zx:.1f}" y="{zy:.1f}" width="22" height="12" rx="2"/><text class="ztl" x="{zx+11:.1f}" y="{zy+9:.1f}" text-anchor="middle">Z{z+1}</text>')
        o.append("</g>")
    o.append("</g>")
    # flows: hidden overlays, one group per flow
    obstacles = list(extra)
    for nid, n in L.nodes.items():
        obstacles += [n["icon"], n["lab"]]
    for b in L.boxes:
        obstacles.append(b["hdr"])
    cw, lh = (6.0, 14) if L.narrow else (5.9, 14)
    drops = []
    o.append('<g class="zf">')
    for i, (t, c, E) in enumerate(flows):
        o.append(f'<g class="f" data-f="{i}">')
        placed = []
        order = []
        for (a, b, lab) in E:
            for x in (a, b):
                if x not in order:
                    order.append(x)
        for j, (a, b, lab) in enumerate(E):
            P = routes.get((a, b))
            if not P:
                continue
            o.append(f'<path class="fe" data-h="{j}" d="{path_d(P)}" stroke="{c}" marker-end="url(#m-{cls}-{i})"/>')
        bads = [(L.nodes[n]["cx"] + IC / 2 + 2 - 10, L.nodes[n]["y"] - 2 - 10, 20, 20) for n in order if n in L.nodes]
        allsegs = {j: list(zip(routes[(a, b)][:-1], routes[(a, b)][1:])) for j, (a, b, lab) in enumerate(E) if routes.get((a, b))}
        texts = []
        for j, (a, b, lab) in enumerate(E):
            P = routes.get((a, b))
            if not P or not lab:
                continue
            t = plain(lab)
            others = [s for k, ss in allsegs.items() if k != j for s in ss]
            r = place_label(P, t, obstacles + bads, placed, W, H, others, cw, lh)
            if r is None:
                drops.append((t, a, b))
                continue
            if any(t == u and abs(r[0] - v[0]) + abs(r[1] - v[1]) < 60 for u, v in texts):
                placed.remove(r)          # same word right next to itself: one is enough
                continue
            texts.append((t, r))
            o.append(f'<rect class="lb" x="{r[0]:.1f}" y="{r[1]:.1f}" width="{r[2]:.1f}" height="{r[3]:.1f}" rx="3"/><text class="fl" x="{r[0]+r[2]/2:.1f}" y="{r[1]+r[3]-3.6:.1f}" text-anchor="middle" fill="{c}">{esc(t)}</text>')
        for k, nid in enumerate(order):
            n = L.nodes.get(nid)
            if not n:
                continue
            bx, by = n["cx"] + IC / 2 + 2, n["y"] - 2
            o.append(f'<g class="bd"><circle cx="{bx:.1f}" cy="{by:.1f}" r="9" fill="{c}"/><text x="{bx:.1f}" y="{by+3.5:.1f}" text-anchor="middle">{k+1}</text></g>')
        o.append("</g>")
    o.append("</g>")
    o.append("</svg>")
    return "".join(o), drops


def wrap(text, width_px=NW - 4, px=6.6):
    words, lines = text.split(" "), [""]
    for w in words:
        t = (lines[-1] + " " + w).strip()
        if len(t) * px > width_px and lines[-1]:
            lines.append(w)
        else:
            lines[-1] = t
    if len(lines) > 2:
        lines = [lines[0], " ".join(lines[1:])]
        if len(lines[1]) * px > width_px:
            lines[1] = lines[1][: int(width_px / px) - 1] + "\u2026"
    return lines
