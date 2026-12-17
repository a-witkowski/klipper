# Tronxy X5SA Pro stock screen support (this fork)

This fork of Klipper adds support for the **stock 3.5" color screen of
Tronxy printers with STM32F103 "CXY" mainboards** (ILI9488 controller on
the FSMC parallel bus). With upstream Klipper this screen stays blank
(the official Tronxy configs say *"The Touchscreen cannot be used with
Klipper"*). With this fork it works again as an **information display**:
printer model, nozzle and bed temperatures, fan and speed factor, file
name, progress bar, elapsed time, **estimated remaining time** and `M117`
messages. The layout is fully configurable with the standard
`[display_data]` / `[display_template]` sections.

![Stock Tronxy X5SA Pro screen running Klipper](docs/img/tronxy-fsmc-tft-photo.jpg)

*The stock screen of a Tronxy X5SA Pro (CXY-V8-190729) running this fork,
while the nozzle and bed are heating.*

| Standby | Heating | Printing |
|---|---|---|
| ![Standby](docs/img/tronxy-fsmc-tft-standby.png) | ![Heating](docs/img/tronxy-fsmc-tft-heating.png) | ![Printing](docs/img/tronxy-fsmc-tft-printing.png) |

*These three images are rendered by an emulator of the ILI9488 controller
fed with the exact command stream Klipper sends to the mainboard, using
the default layout from
[config/sample-tronxy-fsmc-display.cfg](config/sample-tronxy-fsmc-display.cfg).*

## Tested hardware and software

| | |
|---|---|
| Printer | Tronxy X5SA Pro (CoreXY, 330x330x400) |
| Mainboard | Tronxy **CXY-V8-190729** |
| MCU | STM32F103 high density (STM32F103ZET6, Klipper reports `stm32f103xe`), 8 MHz crystal |
| Bootloader | Stock Chitu bootloader, 34KiB offset (`0x8008800`), firmware update via `update.cbd` on the SD card |
| Host connection | USART1 (PA10/PA9) through the on-board CH340, 250000 baud |
| Screen | Stock 3.5" TFT, 480x320, **ILI9488** (controller id read back as `00 00 94 88`) |
| Klipper | `v0.13.0-573-g644cda5e` and `v0.14.0-17-g9ef7a5b0` (December 2026), with Mainsail |

Other boards that use the same screen wiring as the Marlin
`pins_CHITU3D_common.h` file (Tronxy CXY-V5 / CXY-V6 based printers
such as the X5SA, X5SA Pro, X5SA-400, XY-2 Pro) are **expected** to work
but have not been tested. Boards with an STM32F446 (CXY-446-V10 / V10.1,
e.g. Crux1) use a different MCU and are **not** supported.

Note for CXY-V8 boards: the official `printer-tronxy-x5sa-pro-2020.cfg`
was written for the CXY-V6 board. On the CXY-V8-190729 the bed probe is
connected to `PA14` (not `PG9`) - check all endstops with
`QUERY_ENDSTOPS` before the first homing.

## What it does (and does not)

* Shows any information Klipper's display system can show, in color,
  using the standard 8x16 font scaled 1x-4x (default 2x = 30x10
  characters). Each text row may have its own color.
* Remaining time is taken from the slicer (`M73 R<minutes>`) when
  available, otherwise estimated from the print progress.
* The **touch panel is not used** - the screen is display only (no
  menu / buttons).
* Only the characters of the VGA font (codepage 437) are available,
  i.e. no Cyrillic or other non-latin scripts.
* Display updates are sent with background priority and never delay
  motion commands. The mcu limits the work done per command (max 16384
  pixels) so the main loop is never blocked for long.

## Installation

### 1. Get the code

On the Klipper host (Raspberry Pi etc.) switch the existing Klipper
checkout to this fork:

```bash
cd ~/klipper
git remote add tronxy https://github.com/a-witkowski/klipper.git
git fetch tronxy
git checkout -b tronxy-tft tronxy/master
sudo systemctl restart klipper
```

Your existing `~/klipper/.config` (firmware build settings) is kept.

> Moonraker's update manager expects the upstream Klipper repository and
> may report this checkout as modified or invalid. Update this fork with
> `git pull` instead of the web interface's update button.

### 2. Build the micro-controller firmware

```bash
cd ~/klipper
make menuconfig
```

Select:

* Enable extra low-level configuration options: **yes**
* Micro-controller Architecture: **STMicroelectronics STM32**
* Processor model: **STM32F103**
* Bootloader offset: **34KiB bootloader**
* Clock Reference: **8 MHz crystal**
* Communication interface: **Serial (on USART1 PA10/PA9)**
* Baud rate for serial port: **250000**
* **Support FSMC TFT display (ILI9488 on Tronxy/Chitu boards): yes**

Then build and convert the firmware for the Chitu bootloader:

```bash
make clean
make
./scripts/update_chitu.py out/klipper.bin out/update.cbd
```

### 3. Flash the mainboard

1. Format an SD card as **FAT32** (MBR, one partition, 4 KB clusters; a
   card of 32 GB or less, ideally the one supplied with the printer).
2. Copy `out/update.cbd` to the root of the card.
3. Switch the printer off **and unplug the USB cable** going to the
   host (the board can stay powered over USB and then the bootloader
   never runs).
4. Insert the card, switch the printer on and wait for two beeps.
5. Reconnect the USB cable.

Some newer Tronxy bootloaders take a `.bin` file instead of `.cbd` - in
that case flash `out/klipper.bin` the same way you installed Klipper
originally.

### 4. Configure

Copy [config/sample-tronxy-fsmc-display.cfg](config/sample-tronxy-fsmc-display.cfg)
next to your `printer.cfg` and include it (above the `SAVE_CONFIG`
block):

```ini
[include sample-tronxy-fsmc-display.cfg]
```

The minimal display section is:

```ini
[display]
lcd_type: ili9488_fsmc
reset_pin: PF11
backlight_pin: PD13
```

The sample file also contains:

* a `[gcode_macro M73]` that stores the slicer's remaining time (remove
  it if your own macros already define `M73`),
* a `_tronxy_remaining` display template,
* the 30x10 `_tronxy_30x10` layout shown in the images above. Change
  the model name in `[display_data _tronxy_30x10 model]`.

For accurate remaining times enable *"Supports remaining times"* (`M73`
output) in the printer settings of PrusaSlicer / SuperSlicer /
OrcaSlicer.

All options of the `ili9488_fsmc` display are documented in the sample
config and in [docs/Config_Reference.md](docs/Config_Reference.md)
(section *"ili9488_fsmc display"*). Colors are written as `RRGGBB` hex
values **without** a leading `#` (in Klipper config files `#` starts a
comment).

### 5. Check

Run `FIRMWARE_RESTART`. The screen should light up 1-2 seconds after
Klipper is ready. `klippy.log` should contain:

```
Loaded MCU 'mcu' ... (v0.14.0-...-dirty-...)
fsmc_tft: controller id (cmd 0xd3): 00 00 94 88
```

## Troubleshooting

| Symptom | Fix |
|---|---|
| `MCU 'mcu' firmware does not support lcd_type ili9488_fsmc` | The board still runs a firmware without the display option - rebuild with the option enabled and flash it (step 2 and 3). Check the MCU version in `klippy.log`. |
| No backlight | Check `klippy.log` for the `fsmc_tft` line. A different board revision may use another backlight pin. |
| Backlight on, but white / grey screen | Try `init_sequence: minimal`, then a slower bus: `fsmc_write_timing: 15, 40`. |
| Garbage pixels or broken characters | Increase the second value of `fsmc_write_timing` (e.g. `15, 40`). |
| Image mirrored or upside down | `rotate_180: True`, or set `madctl:` directly (e.g. `0x28`, `0x68`, `0xa8`). |
| Red and blue swapped | `color_order: rgb` |
| Inverted colors | `invert_colors: True` |
| Controller id is not `.. .. 94 88` | The panel uses a different controller - please open an issue with the id from the log. |

## Updating Klipper

The changes are regular commits on top of upstream Klipper. After
merging a newer upstream version, **rebuild and flash the
micro-controller firmware** with the display option still enabled
(`make menuconfig` keeps the option only if the fork's code is
present when `make` runs).

## How it works

* **Firmware** (`src/stm32/fsmc_lcd.c`, enabled by
  `CONFIG_WANT_STM32_FSMC_LCD`): sets up the STM32F1 FSMC bank 1 (NE1 =
  PD7, RS on A16 = PD11, 16 bit, separate read/write timings) and
  provides a few drawing primitives: raw controller commands, rectangle
  fill, 1 bit-per-pixel bitmap blit with pixel scaling and foreground /
  background color, and a register read (used for the controller id).
* **Host** (`klippy/extras/display/fsmc_tft.py`, `lcd_type:
  ili9488_fsmc`): presents the screen to Klipper's display code as a
  text grid, keeps a per-cell framebuffer and only sends the character
  cells that changed. The ILI9488 init sequence and the screen
  orientation (MADCTL `0xe8`) follow Marlin's Tronxy X5SA TFT support.
* Bus timings default to Marlin's conservative values for this board
  (15/15 HCLK cycles).

Pin assignments and the init sequence are based on the Marlin firmware
(`pins_CHITU3D_common.h`, `ili9488.h`). Like Klipper, this code is
distributed under the terms of the GNU GPLv3 license.
