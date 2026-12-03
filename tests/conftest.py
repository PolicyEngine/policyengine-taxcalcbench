"""Shared test settings."""

from hypothesis import settings

# A loaded runner can push a property test past Hypothesis's 200 ms
# deadline, and the deadline checks nothing these tests need.
settings.register_profile("no-deadline", deadline=None)
settings.load_profile("no-deadline")
