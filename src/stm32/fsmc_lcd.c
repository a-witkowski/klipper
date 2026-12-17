// Support for parallel (8080 / MIPI-DBI type B) TFT displays on the
// stm32f1 FSMC bus - for example the ILI9488 based 3.5" touch screen
// found on Tronxy (CXY-V5/V6/V8 "Chitu" style) mainboards.
//
// The mcu only implements a few simple drawing primitives (raw
// command writes, rectangle fills and monochrome bitmap blits with
// pixel scaling).  All display logic (initialization, fonts, text
// layout) lives in the host code (klippy/extras/display/fsmc_tft.py).
//
// Copyright (C) 2026  Klipper contributors
//
// This file may be distributed under the terms of the GNU GPLv3 license.

#include "autoconf.h" // CONFIG_MACH_STM32F1
#include "compiler.h" // ARRAY_SIZE
#include "basecmd.h" // oid_alloc
#include "board/gpio.h" // gpio_out_write
#include "command.h" // DECL_COMMAND
#include "sched.h" // sched_shutdown

#ifndef FSMC_LCD_HOST_TEST
#include "internal.h" // gpio_peripheral
#endif

struct fsmc_lcd {
    volatile uint16_t *reg, *ram;
    struct gpio_out rst, bl;
    uint16_t fg, bg;
};


/****************************************************************
 * Low level bus access
 ****************************************************************/

#ifdef FSMC_LCD_HOST_TEST
// Native unit test build - the test harness provides the bus functions
void fsmc_lcd_test_wr_cmd(uint16_t v);
void fsmc_lcd_test_wr_data(uint16_t v);
uint16_t fsmc_lcd_test_rd_data(void);
#define LCD_WR_CMD(l, v) ((void)(l), fsmc_lcd_test_wr_cmd(v))
#define LCD_WR_DATA(l, v) ((void)(l), fsmc_lcd_test_wr_data(v))
#define LCD_RD_DATA(l) ((void)(l), fsmc_lcd_test_rd_data())
#else
#define LCD_WR_CMD(l, v) do {                   \
        *(l)->reg = (v);                        \
        __DSB();                                \
    } while (0)
#define LCD_WR_DATA(l, v) do { *(l)->ram = (v); } while (0)
#define LCD_RD_DATA(l) ({ __DSB(); *(l)->ram; })
#endif

// Set the controller drawing window and start a memory write
static void
lcd_set_window(struct fsmc_lcd *l, uint16_t x, uint16_t y
               , uint16_t w, uint16_t h)
{
    uint16_t x1 = x + w - 1, y1 = y + h - 1;
    LCD_WR_CMD(l, 0x2a); // CASET
    LCD_WR_DATA(l, x >> 8);
    LCD_WR_DATA(l, x & 0xff);
    LCD_WR_DATA(l, x1 >> 8);
    LCD_WR_DATA(l, x1 & 0xff);
    LCD_WR_CMD(l, 0x2b); // PASET
    LCD_WR_DATA(l, y >> 8);
    LCD_WR_DATA(l, y & 0xff);
    LCD_WR_DATA(l, y1 >> 8);
    LCD_WR_DATA(l, y1 & 0xff);
    LCD_WR_CMD(l, 0x2c); // RAMWR
}

// Fill a rectangle with a single color
static void
lcd_fill(struct fsmc_lcd *l, uint16_t x, uint16_t y, uint16_t w, uint16_t h
         , uint16_t color)
{
    if (!w || !h)
        return;
    lcd_set_window(l, x, y, w, h);
    uint32_t count = (uint32_t)w * h;
    while (count--)
        LCD_WR_DATA(l, color);
}

// Draw a 1 bit per pixel bitmap (rows MSB first, each row padded to a
// byte boundary) with every source pixel drawn as a scale x scale block
static void
lcd_blit(struct fsmc_lcd *l, uint16_t x, uint16_t y, uint8_t w, uint8_t h
         , uint8_t scale, uint8_t *data)
{
    uint_fast8_t stride = (w + 7) / 8;
    uint16_t fg = l->fg, bg = l->bg;
    lcd_set_window(l, x, y, w * scale, h * scale);
    uint_fast8_t row, rep, col, s;
    for (row = 0; row < h; row++, data += stride) {
        for (rep = 0; rep < scale; rep++) {
            for (col = 0; col < w; col++) {
                uint16_t color = (data[col / 8] & (0x80 >> (col % 8)))
                    ? fg : bg;
                for (s = 0; s < scale; s++)
                    LCD_WR_DATA(l, color);
            }
        }
    }
}


/****************************************************************
 * FSMC setup
 ****************************************************************/

#ifndef FSMC_LCD_HOST_TEST

#define FSMC_BASE_ADDR 0x60000000

// FSMC chip select pins (NE1-NE4)
static const uint8_t fsmc_ne_pins[] = {
    GPIO('D', 7), GPIO('G', 9), GPIO('G', 10), GPIO('G', 12)
};

// FSMC address line pins (A0-A25)
static const uint8_t fsmc_addr_pins[] = {
    GPIO('F', 0), GPIO('F', 1), GPIO('F', 2), GPIO('F', 3), GPIO('F', 4),
    GPIO('F', 5), GPIO('F', 12), GPIO('F', 13), GPIO('F', 14), GPIO('F', 15),
    GPIO('G', 0), GPIO('G', 1), GPIO('G', 2), GPIO('G', 3), GPIO('G', 4),
    GPIO('G', 5), GPIO('D', 11), GPIO('D', 12), GPIO('D', 13), GPIO('E', 3),
    GPIO('E', 4), GPIO('E', 5), GPIO('E', 6), GPIO('E', 2), GPIO('G', 13),
    GPIO('G', 14)
};

// FSMC data (D0-D15), NOE and NWE pins
static const uint8_t fsmc_bus_pins[] = {
    GPIO('D', 14), GPIO('D', 15), GPIO('D', 0), GPIO('D', 1), GPIO('E', 7),
    GPIO('E', 8), GPIO('E', 9), GPIO('E', 10), GPIO('E', 11), GPIO('E', 12),
    GPIO('E', 13), GPIO('E', 14), GPIO('E', 15), GPIO('D', 8), GPIO('D', 9),
    GPIO('D', 10), GPIO('D', 4), GPIO('D', 5)
};

// Configure a pin as alternate function push-pull with 50Mhz drive
static void
fsmc_pin_setup(uint32_t pin)
{
    gpio_peripheral(pin, GPIO_FUNCTION(12), 0);
    GPIO_TypeDef *regs = gpio_pin_to_regs(pin);
    uint32_t pos = pin % 16, shift = (pos % 8) * 4;
    if (pos & 0x8)
        regs->CRH |= 0x3 << shift;
    else
        regs->CRL |= 0x3 << shift;
}

static void
fsmc_setup(struct fsmc_lcd *l, uint8_t cs, uint8_t rs
           , uint8_t wr_addset, uint8_t wr_datast)
{
    if (cs < 1 || cs > ARRAY_SIZE(fsmc_ne_pins)
        || rs >= ARRAY_SIZE(fsmc_addr_pins))
        shutdown("Invalid fsmc_lcd chip select or rs line");
    if (wr_addset > 15 || wr_datast < 1)
        shutdown("Invalid fsmc_lcd write timing");

    // Enable the FSMC clock and route the pins to it
    RCC->AHBENR |= RCC_AHBENR_FSMCEN;
    RCC->APB2ENR |= RCC_APB2ENR_AFIOEN;
    // NADV is not used - keep it off PB7 (touch screen chip select)
    AFIO->MAPR2 |= AFIO_MAPR2_FSMC_NADV_REMAP;
    uint32_t i;
    for (i = 0; i < ARRAY_SIZE(fsmc_bus_pins); i++)
        fsmc_pin_setup(fsmc_bus_pins[i]);
    fsmc_pin_setup(fsmc_ne_pins[cs - 1]);
    fsmc_pin_setup(fsmc_addr_pins[rs]);

    // SRAM mode, 16bit wide, separate (slow) read and write timings
    uint32_t bank = (cs - 1) * 2;
    uint32_t reserved = FSMC_Bank1->BTCR[bank] & (1 << 7);
    FSMC_Bank1->BTCR[bank] = (reserved | FSMC_BCRx_MBKEN | FSMC_BCRx_MWID_0
                              | FSMC_BCRx_WREN | FSMC_BCRx_EXTMOD);
    // Read timing (only used for reading the controller id/status)
    FSMC_Bank1->BTCR[bank + 1] = (15 << FSMC_BTRx_ADDSET_Pos)
                                  | (15 << FSMC_BTRx_ADDHLD_Pos)
                                  | (40 << FSMC_BTRx_DATAST_Pos);
    // Write timing
    FSMC_Bank1E->BWTR[bank] = (wr_addset << FSMC_BWTRx_ADDSET_Pos)
                               | (1 << FSMC_BWTRx_ADDHLD_Pos)
                               | (wr_datast << FSMC_BWTRx_DATAST_Pos);

    // With a 16bit bus, FSMC address line An is driven by HADDR bit n+1
    uint32_t base = FSMC_BASE_ADDR + (cs - 1) * 0x04000000;
    l->reg = (volatile uint16_t *)base;
    l->ram = (volatile uint16_t *)(base | (1 << (rs + 1)));
}

#endif // !FSMC_LCD_HOST_TEST


/****************************************************************
 * Command interface
 ****************************************************************/

void
command_config_fsmc_lcd(uint32_t *args)
{
    struct fsmc_lcd *l = oid_alloc(args[0], command_config_fsmc_lcd
                                   , sizeof(*l));
    // Hold the display in reset with the backlight off until the host
    // runs the init sequence
    l->rst = gpio_out_setup(args[3], 0);
    l->bl = gpio_out_setup(args[4], 0);
    l->fg = 0xffff;
    l->bg = 0x0000;
#ifndef FSMC_LCD_HOST_TEST
    fsmc_setup(l, args[1], args[2], args[5], args[6]);
#endif
}
DECL_COMMAND(command_config_fsmc_lcd,
             "config_fsmc_lcd oid=%c cs=%c rs=%c rst_pin=%u bl_pin=%u"
             " wr_addset=%c wr_datast=%c");

void
command_fsmc_lcd_ctrl(uint32_t *args)
{
    struct fsmc_lcd *l = oid_lookup(args[0], command_config_fsmc_lcd);
    gpio_out_write(l->rst, args[1]);
    gpio_out_write(l->bl, args[2]);
}
DECL_COMMAND(command_fsmc_lcd_ctrl, "fsmc_lcd_ctrl oid=%c rst=%c bl=%c");

void
command_fsmc_lcd_cmd(uint32_t *args)
{
    struct fsmc_lcd *l = oid_lookup(args[0], command_config_fsmc_lcd);
    uint8_t len = args[2], *data = command_decode_ptr(args[3]);
    LCD_WR_CMD(l, args[1]);
    while (len--)
        LCD_WR_DATA(l, *data++);
}
DECL_COMMAND(command_fsmc_lcd_cmd, "fsmc_lcd_cmd oid=%c cmd=%c data=%*s");

void
command_fsmc_lcd_set_colors(uint32_t *args)
{
    struct fsmc_lcd *l = oid_lookup(args[0], command_config_fsmc_lcd);
    l->fg = args[1];
    l->bg = args[2];
}
DECL_COMMAND(command_fsmc_lcd_set_colors,
             "fsmc_lcd_set_colors oid=%c fg=%hu bg=%hu");

// Limit the amount of bus traffic a single command may generate so
// that the main loop is never blocked for long
#define MAX_PIXELS 16384

void
command_fsmc_lcd_fill(uint32_t *args)
{
    struct fsmc_lcd *l = oid_lookup(args[0], command_config_fsmc_lcd);
    uint16_t w = args[3], h = args[4];
    if ((uint32_t)w * h > MAX_PIXELS)
        shutdown("fsmc_lcd fill too large");
    lcd_fill(l, args[1], args[2], w, h, args[5]);
}
DECL_COMMAND(command_fsmc_lcd_fill,
             "fsmc_lcd_fill oid=%c x=%hu y=%hu w=%hu h=%hu color=%hu");

void
command_fsmc_lcd_blit(uint32_t *args)
{
    struct fsmc_lcd *l = oid_lookup(args[0], command_config_fsmc_lcd);
    uint8_t w = args[3], h = args[4], scale = args[5];
    uint8_t len = args[6], *data = command_decode_ptr(args[7]);
    if (!w || !h || !scale)
        return;
    if (len < ((w + 7) / 8) * h)
        shutdown("fsmc_lcd blit data too short");
    if ((uint32_t)w * h * scale * scale > MAX_PIXELS)
        shutdown("fsmc_lcd blit too large");
    lcd_blit(l, args[1], args[2], w, h, scale, data);
}
DECL_COMMAND(command_fsmc_lcd_blit,
             "fsmc_lcd_blit oid=%c x=%hu y=%hu w=%c h=%c scale=%c data=%*s");

void
command_fsmc_lcd_read(uint32_t *args)
{
    uint8_t oid = args[0];
    struct fsmc_lcd *l = oid_lookup(oid, command_config_fsmc_lcd);
    uint8_t count = args[2], data[16];
    if (count > sizeof(data))
        count = sizeof(data);
    LCD_WR_CMD(l, args[1]);
    uint_fast8_t i;
    for (i = 0; i < count; i++)
        data[i] = LCD_RD_DATA(l);
    sendf("fsmc_lcd_read_response oid=%c data=%*s", oid, count, data);
}
DECL_COMMAND(command_fsmc_lcd_read, "fsmc_lcd_read oid=%c cmd=%c count=%c");
