"""The /breaking generator, in layers.

    config -> util -> hindi -> feeds -> clustering -> archive -> selection -> groq -> render

Every arrow points one way; there are no cycles. `build_breaking_news.py` sits on top, holds the
pipeline itself (build/enrich_lead/_force_lead/heal_archive) and re-exports everything below, so it
remains the only file any caller — the workflows, check_page, check_tpm, snapshot, the tests — needs
to know about.

Imported via a sys.path bootstrap in build_breaking_news.py rather than as an installed package,
because `breaking/` is deliberately never on sys.path: everything here is loaded by path with
spec_from_file_location from whatever cwd CI happens to run in.
"""
