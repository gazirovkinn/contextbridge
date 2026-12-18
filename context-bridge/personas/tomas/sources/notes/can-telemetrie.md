---
date: 2026-11-16
tags: [project, firmware]
---
# CAN-Telemetrie für den Akku

Der Akku unserer großen Drohne meldet Spannung, Strom und Temperatur jetzt über CAN an den Flugcontroller. Vorher hatten wir nur eine analoge Spannungsmessung, die unter Last ungenau war.

## Aufbau

Ein kleiner Mikrocontroller auf dem Akkupack liest die Zellspannungen und schickt alle 50 Millisekunden ein Telegramm auf den Bus. Die Firmware im Flugcontroller prüft die Prüfsumme und löst bei Übertemperatur eine Landung aus. Die Nachrichten-IDs sind in der Tabelle CANARY-REQ-tomas-1fe806 dokumentiert.

```
candump can0
can0  1A4   [8]  0C 1E 0C 22 0C 19 00 3C
# capture: CANARY-RAW-tomas-c4b2d9
```

## Offene Punkte

Die Platine braucht noch einen besseren Verpolungsschutz. Im Januar baue ich die zweite Revision und teste sie am Prüfstand.
