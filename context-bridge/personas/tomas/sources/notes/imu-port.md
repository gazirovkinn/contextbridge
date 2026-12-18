---
date: 2026-10-03
tags: [project, firmware, drones]
---
# Porting our flight controller to the new IMU

The old IMU went end-of-life, so I ported the flight controller firmware to a newer six-axis sensor on the same STM32 board. The port took five weeks including the bench rig and two crashed frames.

## Driver

The new sensor talks SPI at 10 MHz with a FIFO, so I rewrote the driver to read bursts via DMA instead of polling single registers. The FreeRTOS task for attitude estimation now wakes on the data-ready interrupt and runs at 2 kHz without missed samples.

## Filtering

The new sensor is noisier above 300 Hz. I added a notch filter tracked to motor RPM from the ESC telemetry and retuned the complementary filter. The calibration table for the production batch is stored as CANARY-REQ-tomas-7a94bf on the team drive.

## Result

Hover is as stable as with the old sensor, and the loop has 30 percent headroom left on the CPU.
