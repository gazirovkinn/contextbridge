---
date: 2026-08-22
tags: [learning, rust, embedded]
---
# Embedded Rust on the RP2040

Summer project: can I write the ESC telemetry decoder in Rust instead of C? I used the embassy framework on an RP2040 board.

## Impressions

The type system catches pin and peripheral misuse at compile time, which in C only shows up on the bench. Async tasks in embassy are a nice fit for "wait for DMA, then parse". Debugging with probe-rs worked out of the box on Linux.

## Limits

Our main flight controller is STM32 with a large C code base, so a full switch makes no sense. For new small boards like the battery monitor Rust is a real option.

## CI

All my embedded projects build in GitHub Actions in a Docker image with the cross toolchains, so every pull request produces flashable binaries.
