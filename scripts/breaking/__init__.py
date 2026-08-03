"""Generator for www.manzill.com/breaking — live Jaipur accountability news in Hindi.

The package is deliberately stdlib-only (see scripts/requirements.txt) and split so
that everything except `feeds.fetch_all` and `groqclient.GroqClient.chat` is pure:
given a state dict and a corpus, rendering is deterministic and unit-testable
without a network.

Entry points live one level up, in `scripts/`:

    build_breaking.py          hourly live page
    build_breaking_archive.py  12:00 IST dated snapshot + archive index
    check_breaking_page.py     page-contract gate, also used from CI
"""
