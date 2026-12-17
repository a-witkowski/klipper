Welcome to the Klipper project!

[![Klipper](docs/img/klipper-logo-small.png)](https://www.klipper3d.org/)

https://www.klipper3d.org/

The Klipper firmware controls 3d-Printers. It combines the power of a
general purpose computer with one or more micro-controllers. See the
[features document](https://www.klipper3d.org/Features.html) for more
information on why you should use the Klipper software.

Start by [installing Klipper software](https://www.klipper3d.org/Installation.html).

Klipper software is Free Software. See the [license](COPYING) or read
the [documentation](https://www.klipper3d.org/Overview.html). We
depend on the generous support from our
[sponsors](https://www.klipper3d.org/Sponsors.html).

## Tronxy X5SA Pro stock screen support (this fork)

This fork adds support for the stock 3.5" color screen (ILI9488 on
the FSMC bus) of Tronxy printers with STM32F103 "CXY" mainboards, so
that it shows the printer model, temperatures, progress and remaining
print time under Klipper. Tested on a Tronxy X5SA Pro with a
CXY-V8-190729 board.

See [README-tronxy-screen.md](README-tronxy-screen.md) for the
installation instructions, configuration and screenshots.
