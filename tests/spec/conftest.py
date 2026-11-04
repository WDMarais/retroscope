"""pytest config for the retroscope spec harness.

Markers are declared in pytest.ini (--strict-markers enforced). This conftest
exists so pytest treats tests/spec as the harness root and to hold any
cross-file fixtures. Builders live in _builders.py (imported explicitly by each
test for readable, in-body test data).
"""
