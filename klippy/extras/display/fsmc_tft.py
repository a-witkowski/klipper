# Support for parallel (FSMC) color TFT displays such as the ILI9488
# based 3.5" stock touch screen on Tronxy CXY-V5/V6/V8 mainboards.
#
# The screen is presented to the display code as a text grid (the
# standard 8x16 font scaled up), so the normal [display_data] and
# [display_template] machinery (and the menu) can be used with it.
#
# Copyright (C) 2026  Klipper contributors
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import logging
from . import font8x14

BACKGROUND_PRIORITY_CLOCK = 0x7fffffff00000000

TextGlyphs = { 'right_arrow': b'\x1a', 'degrees': b'\xf8' }

# Number of 8x16 character cells sent in a single blit message
CELLS_PER_BLIT = 2
# Maximum pixels per fill command (must match MAX_PIXELS in mcu code)
MAX_FILL_PIXELS = 16384

# MIPI DCS / ILI9488 commands
CMD_SWRESET = 0x01
CMD_SLPOUT = 0x11
CMD_NORON = 0x13
CMD_INVOFF = 0x20
CMD_INVON = 0x21
CMD_DISON = 0x29
CMD_MADCTL = 0x36
CMD_COLMOD = 0x3a
CMD_RDID4 = 0xd3

MADCTL_MY = 0x80
MADCTL_MX = 0x40
MADCTL_MV = 0x20
MADCTL_BGR = 0x08

# Vendor specific ILI9488 setup (from the Marlin ili9488 driver)
ILI9488_INIT = [
    (0xb1, [0xa0]),                         # Frame rate control
    (0xb4, [0x02]),                         # Display inversion control
    (0xb6, [0x02, 0x02]),                   # Display function control
    (0xc0, [0x15, 0x17]),                   # Power control 1
    (0xc1, [0x41]),                         # Power control 2
    (0xc5, [0x00, 0x12, 0x80]),             # VCOM control
    (0xe9, [0x00]),                         # Set image function
    (0xf7, [0xa9, 0x51, 0x2c, 0x82]),       # Adjust control 3
    (0xe0, [0x00, 0x03, 0x09, 0x08, 0x16, 0x0a, 0x3f, 0x78,
            0x4c, 0x09, 0x0a, 0x08, 0x16, 0x1a, 0x0f]), # Positive gamma
    (0xe1, [0x00, 0x16, 0x19, 0x03, 0x0f, 0x05, 0x32, 0x45,
            0x46, 0x04, 0x0e, 0x0d, 0x35, 0x37, 0x0f]), # Negative gamma
]

def rgb565(text):
    text = text.strip().lower()
    if text.startswith('0x'):
        text = text[2:]
    if len(text) != 6:
        raise ValueError("bad color")
    rgb = int(text, 16)
    r, g, b = (rgb >> 16) & 0xff, (rgb >> 8) & 0xff, rgb & 0xff
    return ((r & 0xf8) << 8) | ((g & 0xfc) << 3) | (b >> 3)

def parse_color(config, name, text):
    try:
        return rgb565(text)
    except ValueError:
        raise config.error("Invalid color '%s' for option '%s' in section"
                           " '%s' (expected RRGGBB hex value)"
                           % (text, name, config.get_name()))

class FsmcTFT:
    def __init__(self, config):
        self.printer = config.get_printer()
        ppins = self.printer.lookup_object('pins')
        # Pins / bus setup
        rst_params = ppins.lookup_pin(config.get('reset_pin'))
        bl_params = ppins.lookup_pin(config.get('backlight_pin'))
        if rst_params['chip'] is not bl_params['chip']:
            raise config.error("fsmc_tft pins must be on the same mcu")
        self.mcu = rst_params['chip']
        self.rst_pin = rst_params['pin']
        self.bl_pin = bl_params['pin']
        if rst_params['invert'] or bl_params['invert']:
            raise config.error("fsmc_tft pins may not be inverted")
        self.fsmc_cs = config.getint('fsmc_cs', 1, minval=1, maxval=4)
        self.fsmc_rs = config.getint('fsmc_rs', 16, minval=0, maxval=25)
        timing = config.getintlist('fsmc_write_timing', (15, 15), count=2)
        if not (0 <= timing[0] <= 15 and 1 <= timing[1] <= 255):
            raise config.error("fsmc_write_timing out of range")
        self.wr_addset, self.wr_datast = timing
        # Panel options
        self.width = config.getint('width', 480, minval=64, maxval=1024)
        self.height = config.getint('height', 320, minval=64, maxval=1024)
        madctl = MADCTL_MV | MADCTL_MX | MADCTL_MY # Tronxy X5SA orientation
        if config.getboolean('rotate_180', False):
            madctl ^= MADCTL_MX | MADCTL_MY
        if config.getchoice('color_order', {'bgr': 1, 'rgb': 0}, 'bgr'):
            madctl |= MADCTL_BGR
        try:
            madctl = int(config.get('madctl', str(madctl)), 0)
        except ValueError:
            raise config.error("Invalid madctl value")
        self.madctl = madctl & 0xff
        self.invert = config.getboolean('invert_colors', False)
        self.vendor_init = config.getchoice(
            'init_sequence', {'ili9488': True, 'minimal': False}, 'ili9488')
        # Text grid
        self.scale = config.getint('scale', 2, minval=1, maxval=4)
        cell_w, cell_h = 8 * self.scale, 16 * self.scale
        self.columns = self.width // cell_w
        self.rows = self.height // cell_h
        self.off_x = (self.width - self.columns * cell_w) // 2
        self.off_y = (self.height - self.rows * cell_h) // 2
        # Colors
        self.bg_color = parse_color(config, 'bg_color',
                                    config.get('bg_color', '000000'))
        fg = parse_color(config, 'fg_color',
                         config.get('fg_color', 'FFFFFF'))
        self.row_colors = [fg] * self.rows
        row_colors = config.getlist('row_colors', ())
        for i, c in enumerate(row_colors[:self.rows]):
            if c.strip():
                self.row_colors[i] = parse_color(config, 'row_colors', c)
        # Framebuffers (one 16 byte 8x16 bitmap per character cell)
        self.blank = bytes(16)
        self.vram = [[self.blank] * self.columns for i in range(self.rows)]
        self.sent = [[None] * self.columns for i in range(self.rows)]
        self.font = [bytes(c) for c in font8x14.VGA_FONT]
        self.icons = {}
        self.is_ready = False
        self.cur_colors = None
        # MCU setup
        self.oid = self.mcu.create_oid()
        self.mcu.register_config_callback(self.build_config)
        self.mcu.register_serial_response(
            self._handle_read_response,
            "fsmc_lcd_read_response oid=%c data=%*s", self.oid)
        self.cmd_queue = None
        self.ctrl_cmd = self.cmd_cmd = self.fill_cmd = None
        self.blit_cmd = self.colors_cmd = self.read_cmd = None
    def build_config(self):
        if self.mcu.try_lookup_command(
                "fsmc_lcd_ctrl oid=%c rst=%c bl=%c") is None:
            raise self.printer.config_error(
                "MCU '%s' firmware does not support lcd_type ili9488_fsmc"
                " - rebuild it with 'Support FSMC TFT display' enabled in"
                " 'make menuconfig' and flash it" % (self.mcu.get_name(),))
        self.mcu.add_config_cmd(
            "config_fsmc_lcd oid=%d cs=%d rs=%d rst_pin=%s bl_pin=%s"
            " wr_addset=%d wr_datast=%d" % (
                self.oid, self.fsmc_cs, self.fsmc_rs, self.rst_pin,
                self.bl_pin, self.wr_addset, self.wr_datast))
        cq = self.cmd_queue = self.mcu.alloc_command_queue()
        self.ctrl_cmd = self.mcu.lookup_command(
            "fsmc_lcd_ctrl oid=%c rst=%c bl=%c", cq=cq)
        self.cmd_cmd = self.mcu.lookup_command(
            "fsmc_lcd_cmd oid=%c cmd=%c data=%*s", cq=cq)
        self.fill_cmd = self.mcu.lookup_command(
            "fsmc_lcd_fill oid=%c x=%hu y=%hu w=%hu h=%hu color=%hu", cq=cq)
        self.blit_cmd = self.mcu.lookup_command(
            "fsmc_lcd_blit oid=%c x=%hu y=%hu w=%c h=%c scale=%c data=%*s",
            cq=cq)
        self.colors_cmd = self.mcu.lookup_command(
            "fsmc_lcd_set_colors oid=%c fg=%hu bg=%hu", cq=cq)
        self.read_cmd = self.mcu.lookup_command(
            "fsmc_lcd_read oid=%c cmd=%c count=%c", cq=cq)
    def _handle_read_response(self, params):
        # Called from the serial background thread - only log the result
        data = bytearray(params['data'])
        logging.info("fsmc_tft: controller id (cmd 0xd3): %s",
                     " ".join(["%02x" % (b,) for b in data]))
        if data[2:4] != b'\x94\x88':
            logging.warning("fsmc_tft: unexpected controller id -"
                            " display may not be an ILI9488")
    # Low level helpers
    def _fill(self, x, y, w, h, color, minclock=0,
              reqclock=BACKGROUND_PRIORITY_CLOCK):
        band = max(1, MAX_FILL_PIXELS // w)
        while h > 0:
            bh = min(band, h)
            self.fill_cmd.send([self.oid, x, y, w, bh, color],
                               minclock=minclock, reqclock=reqclock)
            y += bh
            h -= bh
    def _set_colors(self, fg, bg):
        if self.cur_colors == (fg, bg):
            return
        self.cur_colors = (fg, bg)
        self.colors_cmd.send([self.oid, fg, bg],
                             reqclock=BACKGROUND_PRIORITY_CLOCK)
    def init(self):
        # Note: called from a klippy:ready handler - must not block/pause
        mcu = self.mcu
        reactor = self.printer.get_reactor()
        base = mcu.estimated_print_time(reactor.monotonic()) + .100
        def clock(offset):
            return mcu.print_time_to_clock(base + offset)
        # Hardware reset (backlight off while the panel is set up)
        self.ctrl_cmd.send([self.oid, 0, 0])
        self.ctrl_cmd.send([self.oid, 1, 0], minclock=clock(.020))
        # Read the controller id (diagnostic only - logged asynchronously)
        self.read_cmd.send([self.oid, CMD_RDID4, 4], minclock=clock(.150))
        # Init sequence (delays are scheduled on the mcu clock)
        seq = [(.150, CMD_SWRESET, []),
               (.300, CMD_SLPOUT, []),
               (.450, CMD_MADCTL, [self.madctl]),
               (.450, CMD_COLMOD, [0x55])] # 16 bits per pixel
        if self.vendor_init:
            seq += [(.450, cmd, data) for cmd, data in ILI9488_INIT]
        seq += [(.450, CMD_INVON if self.invert else CMD_INVOFF, []),
                (.450, CMD_NORON, []),
                (.470, CMD_DISON, [])]
        for offset, cmd, data in seq:
            self.cmd_cmd.send([self.oid, cmd, data], minclock=clock(offset))
        # Clear the screen and switch on the backlight
        self._fill(0, 0, self.width, self.height, self.bg_color,
                   minclock=clock(.500), reqclock=0)
        self.ctrl_cmd.send([self.oid, 1, 1])
        self.cur_colors = None
        # The screen was just cleared - only non-blank cells must be sent
        self.sent = [[self.blank] * self.columns for i in range(self.rows)]
        self.is_ready = True
        self.flush()
    # Framebuffer update
    def flush(self):
        if not self.is_ready:
            return
        cell_w, cell_h = 8 * self.scale, 16 * self.scale
        for row in range(self.rows):
            new_row, old_row = self.vram[row], self.sent[row]
            changed = [c for c in range(self.columns)
                       if new_row[c] != old_row[c]]
            if not changed:
                continue
            self._set_colors(self.row_colors[row], self.bg_color)
            # Group adjacent changed cells
            groups = []
            for col in changed:
                if (groups and groups[-1][0] + groups[-1][1] == col
                    and groups[-1][1] < CELLS_PER_BLIT):
                    groups[-1][1] += 1
                else:
                    groups.append([col, 1])
            for col, count in groups:
                cells = new_row[col:col+count]
                data = bytearray()
                for line in range(16):
                    for cell in cells:
                        data.append(cell[line])
                self.blit_cmd.send(
                    [self.oid, self.off_x + col * cell_w,
                     self.off_y + row * cell_h, 8 * count, 16, self.scale,
                     data], reqclock=BACKGROUND_PRIORITY_CLOCK)
                old_row[col:col+count] = cells
    # Display API (used by display.py)
    def set_glyphs(self, glyphs):
        for glyph_name, glyph_data in glyphs.items():
            icon = glyph_data.get('icon16x16')
            if icon is not None:
                self.icons[glyph_name] = (bytes(icon[0]), bytes(icon[1]))
    def write_text(self, x, y, data):
        if y < 0 or y >= self.rows or x < 0 or x >= self.columns:
            return
        row = self.vram[y]
        for c in bytearray(data[:self.columns - x]):
            row[x] = self.font[c]
            x += 1
    def write_graphics(self, x, y, data):
        if (y < 0 or y >= self.rows or x < 0 or x >= self.columns
            or len(data) != 16):
            return
        cell = self.vram[y][x]
        self.vram[y][x] = bytes([a ^ b for a, b in zip(cell, data)])
    def write_glyph(self, x, y, glyph_name):
        icon = self.icons.get(glyph_name)
        if icon is not None and x < self.columns - 1:
            if 0 <= y < self.rows and x >= 0:
                self.vram[y][x] = icon[0]
                self.vram[y][x + 1] = icon[1]
            return 2
        char = TextGlyphs.get(glyph_name)
        if char is not None:
            self.write_text(x, y, char)
            return 1
        return 0
    def clear(self):
        for row in self.vram:
            row[:] = [self.blank] * self.columns
    def get_dimensions(self):
        return (self.columns, self.rows)
