#!/usr/bin/env python3
"""Numbers for a "Regulations" series article, read from a checkout of the Compliance data repo.

The ``manzill-surolia/Compliance`` repo holds the control lists of 22 regulations. Each article in
the "Regulations" nav group of this site analyses one of them, and every number in such an
article should come from this script, not be typed in by hand:

    git clone --depth 1 https://github.com/manzill-surolia/compliance ../compliance
    python scripts/regulation_stats.py --compliance ../compliance iso-iec-27001-2022
    python scripts/regulation_stats.py --compliance ../compliance iso-iec-27001-2022 --json > /tmp/iso.json

Articles never name or link compliance.manzill.com and never use its own write-ups (the audit
documents and evidence requests under ``data/documents`` and ``data/guidance``), so this script
does not read them. It reads, for the regulation slug given:

* ``data/regulations/*.csv``  every regulation's controls, grouped into families the way
  ``packages/core/src/normalize.ts`` does (each control's URL there is kept for checking only);
* whether each control's own wording asks for documentation ("documented ..."). For ISO/IEC
  27001 this is reliable for Annex A only: the clause text in the data is abridged, so the
  clauses' documented-information list comes from the site's ``/isms-document-set`` article;
* ISO/IEC 27002:2022's five attributes per control (control type, security properties,
  cybersecurity concepts, operational capabilities, security domains), joined to ISO/IEC 27001
  Annex A by number. Tags are filed by vocabulary rather than by the line they sit on, and a few
  spellings are normalised; the result matches every control's table in the ISO/IEC 27002 PDF;
* ``data/related/embeddings.json``: BGE-small sentence embeddings of every control's title and
  text, used for the crosswalk with the same rule as ``relatedControls`` in
  ``packages/core/src/related.ts``: the closest control in every other regulation, then the
  three regulations whose closest control is closest. (Scores are summed in Python, not in
  JavaScript's order, so a tie in the last bit could in theory go the other way.)

Stdlib only.
"""
from __future__ import annotations

import argparse
import base64
import csv
import json
import math
import operator
import re
import sys
import unicodedata
from collections import Counter
from pathlib import Path

SITE = "https://compliance.manzill.com"
RELATED_COUNT = 3
CLOSE_MATCH = 0.80   # a control "has a close match" in a framework when its best match there scores this or more
MAX_SLUG = 80

# packages/core/src/slug.ts SHORT_SLUGS
SHORT_SLUGS = {
    "cis-amazon-web-services-foundations-benchmark-v1-2-0": "cis-aws-foundations-v1-2-0",
    "cis-google-cloud-platform-foundation-benchmark-v1-2-0": "cis-gcp-foundations-v1-2-0",
    "cis-m365-foundations-benchmark-level-2-v3-0": "cis-m365-foundations-l2-v3-0",
    "cis-microsoft-azure-foundations-benchmark-v1-4-0": "cis-azure-foundations-v1-4-0",
    "reserve-bank-of-india-cyber-security-framework": "rbi-cyber-security-framework",
    "system-and-organization-controls-soc-1": "soc-1",
    "system-and-organization-controls-soc-2": "soc-2",
}


# --------------------------------------------------------------------------- #
# slug.ts / normalize.ts ports

def _trim(s: str) -> str:
    return re.sub(r"^[-.]+|[-.]+$", "", s)


def slugify(text: str, keep_dots: bool = False, max_len: int = MAX_SLUG) -> str:
    s = unicodedata.normalize("NFKD", text)
    s = re.sub("[̀-ͯ]", "", s).lower()
    s = re.sub(r"[^a-z0-9.]+" if keep_dots else r"[^a-z0-9]+", "-", s)
    if keep_dots:
        s = re.sub(r"-*\.+-*", ".", s)
    s = _trim(s)
    if len(s) > max_len:
        cut = s[:max_len]
        dash = cut.rfind("-")
        s = _trim(cut[:dash] if dash > max_len / 2 else cut)
    return s


def regulation_slug(title: str) -> str:
    slug = slugify(title)
    return SHORT_SLUGS.get(slug, slug)


def collapse(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def load_regulations(root: Path) -> dict[str, dict]:
    """Every regulation by slug: title, families in source order, controls in source order."""
    by_template: dict[str, list[dict]] = {}
    for path in sorted((root / "data" / "regulations").glob("*.csv")):
        with path.open(encoding="utf-8-sig", newline="") as fh:
            for row in csv.DictReader(fh):
                rec = {k: collapse(row.get(k) or "") for k in
                       ("Template Title", "Control Name", "Control Title", "Control Family")}
                if not all(rec.values()) or not (row.get("Control Description") or "").strip():
                    continue
                by_template.setdefault(rec["Template Title"], []).append(rec)

    regs: dict[str, dict] = {}
    for title, rows in by_template.items():
        slug = regulation_slug(title)
        drafts: dict[str, dict] = {}
        for r in rows:
            d = drafts.setdefault(r["Control Family"].lower(), {"variants": Counter(), "rows": []})
            d["variants"][r["Control Family"]] += 1
            d["rows"].append(r)
        families, fam_slugs, seen = [], set(), set()
        for d in drafts.values():
            # most frequent spelling; Counter keeps first-seen order on ties
            name = max(d["variants"].items(), key=lambda kv: kv[1])[0]
            base = slugify(name) or "family"
            fslug, i = base, 2
            while fslug in fam_slugs:
                fslug, i = f"{base}-{i}", i + 1
            fam_slugs.add(fslug)
            controls = []
            for r in d["rows"]:
                cslug = slugify(r["Control Name"], keep_dots=True)
                if not cslug or cslug in seen:
                    continue
                seen.add(cslug)
                tslug = slugify(r["Control Title"]) or "control"
                controls.append({
                    "id": r["Control Name"], "slug": cslug, "title": r["Control Title"],
                    "family": name, "family_slug": fslug, "key": f"{slug}/{cslug}",
                    "url": f"{SITE}/{slug}/{cslug}/{fslug}/{tslug}/",
                })
            if controls:
                families.append({"name": name, "slug": fslug, "controls": controls})
        regs[slug] = {"slug": slug, "title": title, "families": families}
    return regs


# --------------------------------------------------------------------------- #
# the standard's own wording and attributes

DOCUMENTED_RE = re.compile(r"\bdocumented\b", re.IGNORECASE)

ATTRIBUTES = {
    "Control type": ["Preventive", "Detective", "Corrective"],
    "Information security properties": ["Confidentiality", "Integrity", "Availability"],
    "Cybersecurity concepts": ["Identify", "Protect", "Detect", "Respond", "Recover"],
    "Operational capabilities": [
        "Governance", "Asset_management", "Information_protection", "Human_resource_security",
        "Physical_security", "System_and_network_security", "Application_security",
        "Secure_configuration", "Identity_and_access_management",
        "Threat_and_vulnerability_management", "Continuity", "Supplier_relationships_security",
        "Legal_and_compliance", "Information_security_event_management",
        "Information_security_assurance"],
    "Security domains": ["Governance_and_Ecosystem", "Protection", "Defence", "Resilience"],
}
_TAG = {v.lower(): (k, v) for k, vs in ATTRIBUTES.items() for v in vs}
_TAG["supplier_relationships"] = _TAG["supplier_relationships_security"]   # 6.6 in the data


def load_attributes(root: Path) -> dict[str, dict[str, list[str]]]:
    """ISO/IEC 27002:2022 attributes by control number ("5.1"), each tag filed by vocabulary."""
    path = root / "data" / "regulations" / "iso-iec-27002-2022.csv"
    out = {}
    with path.open(encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            head = row["Control Description"].split("\nControl:")[0]
            attrs: dict[str, list[str]] = {k: [] for k in ATTRIBUTES}
            for tag in re.findall(r"#(\w+)", head):
                cat, value = _TAG[tag.lower()]          # KeyError = a tag nobody has seen
                if value not in attrs[cat]:
                    attrs[cat].append(value)
            for cat in attrs:
                attrs[cat].sort(key=ATTRIBUTES[cat].index)
            out[collapse(row["Control Name"])] = attrs
    return out


def descriptions(root: Path) -> dict[str, str]:
    """Each control's own text by key ("<regulation-slug>/<control-slug>")."""
    out = {}
    for path in sorted((root / "data" / "regulations").glob("*.csv")):
        with path.open(encoding="utf-8-sig", newline="") as fh:
            for row in csv.DictReader(fh):
                title = collapse(row.get("Template Title") or "")
                name = collapse(row.get("Control Name") or "")
                if title and name:
                    out[f"{regulation_slug(title)}/{slugify(name, keep_dots=True)}"] = row.get("Control Description") or ""
    return out


# --------------------------------------------------------------------------- #
# related.ts port

def decode_vector(encoded: str) -> list[float]:
    raw = [b - 256 if b > 127 else b for b in base64.b64decode(encoded)]
    norm = math.sqrt(sum(x * x for x in raw)) or 1.0
    return [x / norm for x in raw]


def related(root: Path, regs: dict[str, dict], slug: str) -> tuple[dict[str, list[dict]], dict[str, dict[str, float]]]:
    """Each control's RELATED_COUNT related controls, and its best score in every other regulation."""
    data = json.loads((root / "data" / "related" / "embeddings.json").read_text(encoding="utf-8"))
    vectors = {k: decode_vector(v["v"]) for k, v in data["controls"].items()}
    groups = []
    for s in sorted(regs):
        controls = [c for f in regs[s]["families"] for c in f["controls"]]
        groups.append((s, controls, [vectors[c["key"]] for c in controls]))
    mine = next(g for g in groups if g[0] == slug)
    out, best_scores = {}, {}
    for control, v in zip(mine[1], mine[2]):
        best = []
        for other_slug, controls, vecs in groups:
            if other_slug == slug:
                continue
            score, at = -math.inf, -1
            for j, w in enumerate(vecs):
                d = sum(map(operator.mul, v, w))
                if d > score:
                    score, at = d, j
            best.append({"regulation": other_slug, "title": regs[other_slug]["title"],
                         "id": controls[at]["id"], "control_title": controls[at]["title"],
                         "url": controls[at]["url"], "score": round(score, 4)})
        best_scores[control["id"]] = {b["regulation"]: b["score"] for b in best}
        best.sort(key=lambda b: -b["score"])       # stable: ties stay in slug order
        out[control["id"]] = best[:RELATED_COUNT]
    return out, best_scores


# --------------------------------------------------------------------------- #

def build(root: Path, slug: str) -> dict:
    regs = load_regulations(root)
    if slug not in regs:
        sys.exit(f"unknown regulation {slug!r}; known: {', '.join(sorted(regs))}")
    reg = regs[slug]
    text = descriptions(root)
    attrs = load_attributes(root) if slug in ("iso-iec-27001-2022", "iso-iec-27002-2022") else {}
    rel, best_scores = related(root, regs, slug)

    families = []
    for f in reg["families"]:
        for c in f["controls"]:
            c["documented_in_wording"] = bool(DOCUMENTED_RE.search(text.get(c["key"], "")))
            number = c["id"][2:] if slug == "iso-iec-27001-2022" and c["id"].startswith("A.") else c["id"]
            c["attributes"] = attrs.get(number) if (slug != "iso-iec-27001-2022" or c["id"].startswith("A.")) else None
            c["related"] = rel[c["id"]]
            c["best_score_by_regulation"] = best_scores[c["id"]]
        cs = f["controls"]
        families.append({
            "name": f["name"], "slug": f["slug"], "controls": len(cs),
            "documented_in_wording": [c["id"] for c in cs if c["documented_in_wording"]],
        })

    controls = [c for f in reg["families"] for c in f["controls"]]
    links = [r for c in controls for r in c["related"]]

    def close_share(cs: list[dict], other: str) -> dict:
        n = sum(1 for c in cs if c["best_score_by_regulation"][other] >= CLOSE_MATCH)
        return {"count": n, "of": len(cs), "share": round(n / len(cs), 4)}

    others = sorted({o for c in controls for o in c["best_score_by_regulation"]})
    close = {
        "threshold": CLOSE_MATCH,
        "regulations": {o: regs[o]["title"] for o in others},
        "by_family": {f["name"]: {o: close_share(f["controls"], o) for o in others} for f in reg["families"]},
        "all": {o: close_share(controls, o) for o in others},
    }
    return {
        "regulation": {"slug": slug, "title": reg["title"]},
        "other_regulations": len(regs) - 1,
        "totals": {
            "controls": len(controls),
            "families": len(families),
            "documented_in_wording": [c["id"] for c in controls if c["documented_in_wording"]],
            "attributes": ({cat: dict(Counter(v for c in controls if c["attributes"] for v in c["attributes"][cat])
                                      .most_common()) for cat in ATTRIBUTES}
                           if attrs else None),
            "attributed_controls": sum(1 for c in controls if c["attributes"]),
            "related_links": len(links),
            "related_mean_score": round(sum(r["score"] for r in links) / len(links), 3) if links else None,
            "related_by_regulation": dict(Counter(r["title"] for r in links).most_common()),
        },
        "families": families,
        "close_match": close,
        "controls": controls,
    }


def report(stats: dict) -> str:
    t = stats["totals"]
    lines = [f"{stats['regulation']['title']}  ({stats['regulation']['slug']})",
             f"  controls {t['controls']} in {t['families']} families"]
    for f in stats["families"]:
        doc = f"  wording asks for documentation: {', '.join(f['documented_in_wording'])}" if f["documented_in_wording"] else ""
        lines.append(f"    {f['name']:<32} {f['controls']:>4} controls{doc}")
    if t["attributes"]:
        lines.append(f"  ISO/IEC 27002 attributes on {t['attributed_controls']} controls:")
        for cat, counts in t["attributes"].items():
            lines.append(f"    {cat}: " + ", ".join(f"{k} {n}" for k, n in counts.items()))
    lines.append(f"  related links {t['related_links']} to {len(t['related_by_regulation'])} of "
                 f"{stats['other_regulations']} other regulations, mean cosine {t['related_mean_score']}")
    for title, n in t["related_by_regulation"].items():
        lines.append(f"    {n:>4}  {title}")
    cm = stats["close_match"]
    ranked = sorted(cm["all"], key=lambda o: (-cm["all"][o]["share"], o))
    lines.append(f"  share of controls with a close match (best score >= {cm['threshold']}), by family:")
    lines.append("    " + " " * 30 + "".join(f"{o[:9]:>10}" for o in ranked))
    for fam, row in cm["by_family"].items():
        lines.append(f"    {fam[:30]:<30}" + "".join(f"{row[o]['share']:>10.2f}" for o in ranked))
    lines.append(f"    {'All controls':<30}" + "".join(f"{cm['all'][o]['share']:>10.2f}" for o in ranked))
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("slug", help="regulation slug in the Compliance data, e.g. iso-iec-27001-2022")
    ap.add_argument("--compliance", type=Path, default=Path(__file__).resolve().parents[2] / "compliance",
                    help="path to a checkout of manzill-surolia/Compliance (default: ../compliance)")
    ap.add_argument("--json", action="store_true", help="print everything, per control, as JSON")
    args = ap.parse_args(argv)
    if not (args.compliance / "data" / "regulations").is_dir():
        sys.exit(f"no Compliance checkout at {args.compliance}")
    stats = build(args.compliance, args.slug)
    print(json.dumps(stats, ensure_ascii=False, indent=1) if args.json else report(stats))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
