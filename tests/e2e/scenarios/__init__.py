"""The e2e scenarios: `test_<letter>_<area>.py` modules of `unittest` classes, one `test_<ID>_<slug>` method per
scenario of the design's catalogue. A class sets `TIER = 't0'` or `'live'` and optionally `SLOW = True`; run.py
discovers, selects and runs them (`python3 -I tests/e2e/run.py --list`)."""
