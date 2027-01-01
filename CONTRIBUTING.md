# Contributing

Open an issue or submit a focused pull request after the repository is made public. Describe the affected operating system, Python and FFmpeg versions, command, expected behavior, and actual issue codes. Do not include private media, secrets, or copyrighted samples. Prefer synthetic test media.

Keep runtime dependencies to Python's standard library and local FFmpeg; no network calls, telemetry, automatic installs, or remote media processing. Preserve stable exit codes and document any JSON schema changes. Run:

```
python -m unittest discover -s tests -v
```

Include unit or integration tests for new checks. Technical checks should report limitations clearly and not claim editorial or copyright verification.
