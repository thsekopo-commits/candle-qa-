# Contributing

Bug reports, reproducible test cases and focused pull requests are welcome.

1. Check the existing issue tracker for duplicates. If reporting an issue, include a tiny synthetic CSV, exact command, expected and actual JSON, and Python version; exclude API keys, customer data, proprietary strategies and real feed data.
2. Keep pull requests small. Reproduce before fixing; add a regression test independent of current code behavior.
3. Run python3 -m unittest discover -s tests -v and the relevant CLI examples. Document behavior changes.
4. If AI assisted your change, disclose that fact, review every changed line, validate expected behavior yourself, and be ready to explain the patch. Do not submit unreviewed generated changes.
5. The human maintainer reviews changes and decides releases. Use respectful, constructive feedback.

Ideas for future work: recurring timezone-aware session and holiday calendars, streaming large files, and CI coverage on Python 3.10+; these need further design and are not completed features.
