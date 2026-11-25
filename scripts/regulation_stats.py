#!/usr/bin/env python3
"""Numbers for a "Regulations" series article, read from a compliance.manzill.com checkout.

compliance.manzill.com is built from the ``manzill-surolia/Compliance`` repo. Each article in
the "Regulations" nav group of this site analyses one of its regulations, and every number in
such an article should come from this script, not be typed in by hand:

    git clone --depth 1 https://github.com/manzill-surolia/compliance ../compliance
    python scripts/regulation_stats.py --compliance ../compliance iso-iec-27001-2022
    python scripts/regulation_stats.py --compliance ../compliance iso-iec-27001-2022 --json > /tmp/iso.json

It reads, for the regulation slug given (the first URL segment on compliance.manzill.com):

* ``data/regulations/*.csv``  every regulation's controls, grouped into families the way
  ``packages/core/src/normalize.ts`` does, with each control's canonical URL
  (``slugify`` / ``controlPath`` in ``packages/core/src/slug.ts``);
* ``data/documents/<slug>.csv`` the audit documents per control and whether each is
  mandatory, when the regulation has them (ISO/IEC 27001 does);
* ``data/guidance/<slug>.md``  the evidence requests and walkthrough topics per control,
  when the regulation has them;
* ``data/related/embeddings.json`` the vectors behind each control page's "Related controls in
  other frameworks", re-picked here with the same rule as ``relatedControls`` in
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
# documents, guidance

def load_documents(root: Path, slug: str) -> dict[str, list[dict]] | None:
    path = root / "data" / "documents" / f"{slug}.csv"
    if not path.is_file():
        return None
    out: dict[str, list[dict]] = {}
    with path.open(encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            out.setdefault(row["Control"].strip(), []).append(
                {"document": row["Document"].strip(), "requirement": row["Requirement"].strip()})
    return out


def _bullets(section: str, heading: str) -> int:
    m = re.search(rf"^#### {heading}\n(.*?)(?=^#### |\Z)", section, re.S | re.M)
    return len(re.findall(r"^- ", m.group(1), re.M)) if m else 0


def load_guidance(root: Path, slug: str) -> dict[str, dict] | None:
    path = root / "data" / "guidance" / f"{slug}.md"
    if not path.is_file():
        return None
    out = {}
    for sec in re.split(r"^## ", path.read_text(encoding="utf-8"), flags=re.M)[1:]:
        cid = sec.split(None, 1)[0]
        out[cid] = {"evidence_requests": _bullets(sec, "Evidence requests"),
                    "walkthrough_topics": _bullets(sec, "Walkthrough topics")}
    return out


# --------------------------------------------------------------------------- #
# related.ts port

def decode_vector(encoded: str) -> list[float]:
    raw = [b - 256 if b > 127 else b for b in base64.b64decode(encoded)]
    norm = math.sqrt(sum(x * x for x in raw)) or 1.0
    return [x / norm for x in raw]


def related(root: Path, regs: dict[str, dict], slug: str) -> dict[str, list[dict]]:
    data = json.loads((root / "data" / "related" / "embeddings.json").read_text(encoding="utf-8"))
    vectors = {k: decode_vector(v["v"]) for k, v in data["controls"].items()}
    groups = []
    for s in sorted(regs):
        controls = [c for f in regs[s]["families"] for c in f["controls"]]
        groups.append((s, controls, [vectors[c["key"]] for c in controls]))
    mine = next(g for g in groups if g[0] == slug)
    out = {}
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
        best.sort(key=lambda b: -b["score"])       # stable: ties stay in slug order
        out[control["id"]] = best[:RELATED_COUNT]
    return out


# --------------------------------------------------------------------------- #

def build(root: Path, slug: str) -> dict:
    regs = load_regulations(root)
    if slug not in regs:
        sys.exit(f"unknown regulation {slug!r}; known: {', '.join(sorted(regs))}")
    reg = regs[slug]
    docs = load_documents(root, slug)
    guide = load_guidance(root, slug)
    rel = related(root, regs, slug)

    families = []
    for f in reg["families"]:
        for c in f["controls"]:
            c["documents"] = (docs or {}).get(c["id"], [])
            g = (guide or {}).get(c["id"], {})
            c["evidence_requests"] = g.get("evidence_requests", 0)
            c["walkthrough_topics"] = g.get("walkthrough_topics", 0)
            c["related"] = rel[c["id"]]
        cs = f["controls"]
        families.append({
            "name": f["name"], "slug": f["slug"], "controls": len(cs),
            "documents": sum(len(c["documents"]) for c in cs),
            "mandatory": sum(1 for c in cs for d in c["documents"] if d["requirement"].startswith("Mandatory")),
            "evidence_requests": sum(c["evidence_requests"] for c in cs),
            "walkthrough_controls": sum(1 for c in cs if c["walkthrough_topics"]),
        })

    controls = [c for f in reg["families"] for c in f["controls"]]
    links = [r for c in controls for r in c["related"]]
    return {
        "regulation": {"slug": slug, "title": reg["title"], "url": f"{SITE}/{slug}/"},
        "other_regulations": len(regs) - 1,
        "totals": {
            "controls": len(controls),
            "families": len(families),
            "documents": sum(len(c["documents"]) for c in controls) if docs is not None else None,
            "requirements": dict(Counter(d["requirement"] for c in controls for d in c["documents"])),
            "evidence_requests": sum(c["evidence_requests"] for c in controls) if guide is not None else None,
            "walkthrough_controls": sum(1 for c in controls if c["walkthrough_topics"]) if guide else None,
            "walkthrough_topics": sum(c["walkthrough_topics"] for c in controls) if guide else None,
            "related_links": len(links),
            "related_mean_score": round(sum(r["score"] for r in links) / len(links), 3) if links else None,
            "related_by_regulation": dict(Counter(r["title"] for r in links).most_common()),
        },
        "families": families,
        "controls": controls,
    }


def report(stats: dict) -> str:
    t = stats["totals"]
    lines = [f"{stats['regulation']['title']}  ({stats['regulation']['url']})",
             f"  controls {t['controls']} in {t['families']} families"]
    for f in stats["families"]:
        line = f"    {f['name']:<32} {f['controls']:>4} controls"
        if t["documents"] is not None:
            line += f"  docs {f['documents']:>4}  mandatory {f['mandatory']:>2}"
        if t["evidence_requests"] is not None:
            line += (f"  evidence requests {f['evidence_requests']:>4}"
                     f"  walkthrough controls {f['walkthrough_controls']:>2}")
        lines.append(line)
    if t["documents"] is not None:
        lines.append(f"  documents {t['documents']}: {t['requirements']}")
    if t["evidence_requests"] is not None:
        lines.append(f"  evidence requests {t['evidence_requests']}; walkthrough topics "
                     f"{t['walkthrough_topics']} on {t['walkthrough_controls']} controls")
    lines.append(f"  related links {t['related_links']} to {len(t['related_by_regulation'])} of "
                 f"{stats['other_regulations']} other regulations, mean cosine {t['related_mean_score']}")
    for title, n in t["related_by_regulation"].items():
        lines.append(f"    {n:>4}  {title}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("slug", help="regulation slug on compliance.manzill.com, e.g. iso-iec-27001-2022")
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
