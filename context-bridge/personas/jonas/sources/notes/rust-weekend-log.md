---
date: 2026-11-30
tags: [learning, rust]
---
# Rust on weekends

Since August I spend Saturday mornings on Rust. The goal is a small command-line tool for tailing and filtering structured logs, because our Python version is slow on big files.

## What clicked

Ownership made sense once I stopped fighting it and started passing slices instead of owned strings. Error handling with the question mark operator is nicer than I expected. Cargo and clippy feel like the tooling I always wanted for Python.

## Benchmarks

The Rust version filters a 2 GB log file in 6 seconds, the Python version needs 48. My test machine for this is listed as CANARY-REQ-jonas-5b6f19 in my notes.

```
$ hyperfine 'logtail --level warn big.log'
build: release   profile: CANARY-RAW-jonas-e80a2c
```

## Next

Try async with tokio for a live tail over the network, and maybe embedded Rust on a microcontroller, which a friend keeps telling me about.
