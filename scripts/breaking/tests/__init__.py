"""Fixture-driven tests for the /breaking generator.

    python -m unittest discover -s scripts/breaking/tests -t scripts -v

Every test runs without a network. That is not a convenience — the environments
this is developed in cannot reach news.google.com or api.groq.com at all, so a
suite that needed either would simply never run.
"""
