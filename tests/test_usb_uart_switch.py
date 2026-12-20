"""F47 (Y2Linux #169, #179): undo of the stock preloader's UART-over-USB switch.
Synthetic evidence only.

The switched state is what the field reports inherited after a boot on an Apple
or nonstandard charger (PHY 0x6b=0x5e, 0x6e=0x06/0x07, 0x68=0x08), written by
the Y2 preloader at 0x20b024 together with UART0 + 0x90 = 1."""
from pathlib import Path
import unittest
from test_power import run_c

ROOT = Path(__file__).resolve().parents[1]
FAKE = r'''
#include <assert.h>
#include <stdbool.h>
#include <stdio.h>
#include <string.h>
#include "../usb/uart-switch.h"
static unsigned char phy[0x100];
static unsigned sel, stuck_offset = ~0U;
static char log_[32][16];static unsigned logs;
static unsigned rd(void *c,unsigned o){(void)c;return phy[o];}
static void wr(void *c,unsigned o,unsigned v){(void)c;assert(v<256);if(o!=stuck_offset)phy[o]=v;snprintf(log_[logs++],16,"%02x=%02x",o,v);}
static unsigned srd(void *c){(void)c;return sel;}
static void swr(void *c,unsigned v){(void)c;sel=v;snprintf(log_[logs++],16,"sel=%u",v);}
static const struct y2_uart_switch_io io={0,rd,wr,srd,swr};
'''


class UartSwitch(unittest.TestCase):
    def test_preloader_switch_is_fully_undone_select_first(self):
        run_c(FAKE + r'''
int main(void) {
 struct y2_uart_switch_record r;
 phy[0x6b]=0x5e; phy[0x6e]=0x07; phy[0x22]=0x02; phy[0x68]=0x08; phy[0x6a]=0x04; sel=1;
 y2_uart_switch_undo(&io,&r);
 assert(r.select==1 && r.phy_6b==0x5e && r.phy_6e==0x07);
 assert(r.result==(Y2_UART_SWITCH_SELECT|Y2_UART_SWITCH_PHY));
 assert(sel==0 && phy[0x6b]==0x02 && phy[0x6e]==0x00 && phy[0x22]==0x00 && phy[0x68]==0x00);
 assert(phy[0x6a]==0x04); /* force_suspendm is recover.h's, released there */
 static const char *order[]={"sel=0","6e=00","6b=02","22=00","68=00"};
 assert(logs==5);
 for(unsigned i=0;i<logs;i++) assert(!strcmp(log_[i],order[i]));
 return 0;
}
''')

    def test_normal_boot_is_not_touched(self):
        run_c(FAKE + r'''
int main(void) {
 struct y2_uart_switch_record r;
 /* Owner player, PC boot: 0x68=0xd4 0x6b=0x02 0x6e=0x00, select 0. */
 phy[0x68]=0xd4; phy[0x6b]=0x02; phy[0x6e]=0x00; phy[0x22]=0x02;
 y2_uart_switch_undo(&io,&r);
 assert(r.result==0 && logs==0 && phy[0x68]==0xd4 && phy[0x22]==0x02);
 return 0;
}
''')

    def test_select_alone_is_cleared_and_a_stuck_byte_is_reported(self):
        run_c(FAKE + r'''
int main(void) {
 struct y2_uart_switch_record r;
 sel=1; y2_uart_switch_undo(&io,&r);
 assert(r.result==Y2_UART_SWITCH_SELECT && sel==0 && logs==1);
 phy[0x6b]=0x5c; stuck_offset=0x6b; logs=0;
 y2_uart_switch_undo(&io,&r);
 assert(r.result==(Y2_UART_SWITCH_PHY|Y2_UART_SWITCH_FAILED));
 return 0;
}
''')

    def test_runs_at_boot_before_recover_and_is_reported(self):
        usb = (ROOT / 'kernel/platform/usb.c').read_text()
        collect = usb[usb.index('static void y2_collect_usb(void)'):usb.index('static void y2_collect_power(void)')]
        self.assertLess(collect.index('y2_usb_state_probe(&io, &y2_power)'), collect.index('y2_uart_switch_boot('))
        self.assertLess(collect.index('y2_uart_switch_boot('), collect.index('y2_usb_recover(&recover'))
        self.assertIn('&dev_attr_uart_switch.attr', usb)
        self.assertIn('usb_select=%#x', (ROOT / 'kernel/platform/spm.c').read_text())


if __name__ == '__main__':
    unittest.main()
