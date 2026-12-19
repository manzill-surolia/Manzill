"""Builds the network diagram of one page: static SVGs (desktop + phone), the JSON the page
script needs, the no-JS flow list, and copies the official icons into the site."""
import json
from pathlib import Path

from data import ATLAS, CATS
import re
from engine import Layout, Router, render, wrap, plain
from spec import SPEC
from topo import TOPO, COLORS

HERE = Path(__file__).parent
SITE = HERE.parent.parent
ICONS = json.load(open(HERE / "icons.json"))   # chip id -> file under /assets/cloud-icons/<cloud>/
NSG_WORD = {"azure": "Network security group", "aws": "Network ACL and security groups", "gcp": "VPC firewall rules"}


def PE_KIND(slug, n):
    """(label word, full name, description) for a private connection node"""
    b = n[3:]
    if slug == "aws":
        if b in ("storage.0", "db.2"):
            return ("endpoint", "Gateway VPC endpoint", "A route-table target, not an IP in the subnet: traffic to the service stays on the AWS network.")
        return ("endpoint", "Interface VPC endpoint", "A private IP in the subnet (PrivateLink); traffic to the service never crosses the internet.")
    if slug == "gcp":
        if b in ("db.0", "db.5"):
            return ("private IP", "Private services access", "The managed service gets a private IP in a Google-managed network peered with the VPC.")
        return ("private access", "Private Google Access", "VMs without public IPs reach Google APIs over Google\u2019s network.")
    return ("endpoint", "Private endpoint", "A private IP in the subnet; traffic to the service never crosses the internet.")


ACTORS = ["web", "app", "phone", "office", "things", "dev"]


def walk(rows, inside=False):
    """yield (node id, inside a VNet/VPC) for every node of the spec"""
    for row in rows:
        for b in row:
            inn = inside or b["kind"] in ("vnet", "hub")
            if b["t"] == "group":
                for n in b["nodes"]:
                    yield n, inn and b["kind"] != "plain" or (inn and b["kind"] == "plain")
            else:
                yield from walk(b["rows"], inn)


def chip(slug, cid):
    fam, i = cid.split(".")
    return ATLAS[slug][fam][int(i)]


def build(slug):
    sp, T = SPEC[slug], TOPO[slug]
    placed = [n for n, _ in walk(sp["rows"])]
    assert len(placed) == len(set(placed)), (slug, "placed twice", sorted({x for x in placed if placed.count(x) > 1}))
    chips = {f"{k}.{i}" for k, *_ in CATS for i in range(len(ATLAS[slug][k]))}
    assert chips <= set(placed), (slug, "not placed", sorted(chips - set(placed)))
    in_vnet = {n for n, v in walk(sp["rows"]) if v}

    # flows, with hops from inside a VNet to a private-endpoint service going through its endpoint
    flows = []
    for i, (t, E, d) in enumerate(sp["flows"]):
        out = []
        for a, b, lab in E:
            if b in sp["pe"] and a in in_vnet:
                out += [(a, "pe." + b, lab), ("pe." + b, b, "private link")]
            else:
                out.append((a, b, lab))
        flows.append((t, COLORS[i], out, d))
    allids = set(placed)
    for t, c, E, d in flows:
        for a, b, lab in E:
            assert a in allids and b in allids, (slug, t, a, b)
    # full connectivity: every node on a flow, one connected graph
    adj = {n: set() for n in allids}
    for t, c, E, d in flows:
        for a, b, lab in E:
            adj[a].add(b); adj[b].add(a)
    orphans = sorted(n for n, s in adj.items() if not s)
    assert not orphans, (slug, "no connection", orphans)
    seen, stack = {"web"}, ["web"]
    while stack:
        for m in adj[stack.pop()]:
            if m not in seen:
                seen.add(m); stack.append(m)
    assert seen == allids, (slug, "not one connected network", sorted(allids - seen))

    # labels and info
    info, labels = {}, {}
    for n in placed:
        if n in ACTORS:
            lab = plain(T["src"][n]); info[n] = {"label": lab, "full": lab, "desc": ""}
        elif n.startswith("dr."):
            lab = plain(T["dr"][n]); info[n] = {"label": lab, "full": f"{lab} ({plain(T['pair'])})", "desc": "Copy kept in the second region."}
        elif n.startswith("pe."):
            base = chip(slug, n[3:])
            lab = f"{base[0]} {PE_KIND(slug, n)[0]}"
            info[n] = {"label": lab, "full": f"{PE_KIND(slug, n)[1]} for {base[1]}", "desc": PE_KIND(slug, n)[2]}
        else:
            c = chip(slug, n)
            info[n] = {"label": c[0], "full": c[1], "desc": c[2]}
            if "retired" in c[1]:
                info[n]["gone"] = True
                info[n]["label"] = c[0] + " (retired)"
    info["compute.1"]["scaled"] = True

    def make_labels(px):
        out = {}
        for n in placed:
            if n.startswith("pe."):
                short = re.sub(r"^(Azure|Microsoft|Amazon|AWS|Google|Cloud) ", "", chip(slug, n[3:])[0])
                w = wrap(short, px=px)
                out[n] = [w[0] if len(w) == 1 else short[:int(100 / px) - 1] + "\u2026", PE_KIND(slug, n)[0]]
            elif info[n].get("scaled"):
                out[n] = [info[n]["label"]]            # one line: the zone tags sit under it
            else:
                out[n] = wrap(info[n]["label"], px=px)
        return out

    # icons: the vendors' official architecture icons, committed under /assets/cloud-icons/<cloud>/
    tab = ICONS[slug]

    def put(key):
        f = SITE / "assets" / "cloud-icons" / slug / tab[key]
        assert f.exists(), (slug, key, f)
        return f"/assets/cloud-icons/{slug}/{tab[key]}"
    href = {}
    for n in placed:
        if n in ACTORS:
            continue
        if n.startswith("pe."):
            href[n] = put("private_endpoint")
        elif n == "dr.db":
            href[n] = put("db_copy" if "db_copy" in tab else "db.0")
        elif n == "dr.st":
            href[n] = put("storage_copy" if "storage_copy" in tab else "storage.0")
        else:
            href[n] = put(n)
    href["_vnet"] = put("vnet")
    href["_nsg"] = put("nsg")

    meta = {"_title": T["company"], "_aria": f"{plain(T['company'])}: network diagram of every service on this page, top to bottom."}
    rinfo = dict(info, **meta)
    svgs = {}
    scaled = {k for k, v in info.items() if v.get("scaled")}
    for cls, W, narrow in (("wide", 790, False), ("narrow", 360, True)):
        px = 7.0 if narrow else 6.6
        labels = make_labels(px)
        L = Layout(sp["rows"], W, narrow)
        nsg_rects = [(bx["x"] + bx["w"] - 22, bx["y"] + 1, 18, 18) for bx in L.boxes if bx["kind"] == "subnet"]
        R = Router(L, labels, px=px, scaled=scaled, extra=nsg_rects)
        pairs = []
        for t, c, E, d in flows:
            for a, b, lab in E:
                if (a, b) not in pairs:
                    pairs.append((a, b))
        pairs.sort(key=lambda p: abs(L.nodes[p[0]]["x"] - L.nodes[p[1]]["x"]) + abs(L.nodes[p[0]]["y"] - L.nodes[p[1]]["y"]))
        routes = {}
        for a, b in pairs:
            P = R.route(a, b)
            assert P, (slug, cls, "no route", a, b)
            routes[(a, b)] = P
        svg, drops = render(slug, L, labels, rinfo, href, [(t, c, E) for t, c, E, d in flows], routes, cls,
                            nsg_word=NSG_WORD[slug], extra=nsg_rects)
        assert not drops, (slug, cls, "labels that found no room", drops)
        svgs[cls] = (svg, L, routes)

    js = {
        "flows": [{"t": plain(t), "c": c, "d": d, "o": order(E)} for t, c, E, d in flows],
        "info": {k: {"label": v["label"], "full": v["full"], "desc": v["desc"]} for k, v in info.items()},
        "allText": f"Every service and every link between them ({sum(1 for _ in pairs)} connections), each drawn once; pick a flow to follow one.",
    }
    flowlist = "\n".join(f"                <li><strong>{t}.</strong> {d}</li>" for t, c, E, d in flows)
    return svgs, json.dumps(js, ensure_ascii=False).replace("</", "<\\/"), flowlist


def order(E):
    o = []
    for a, b, lab in E:
        for x in (a, b):
            if x not in o:
                o.append(x)
    return o
