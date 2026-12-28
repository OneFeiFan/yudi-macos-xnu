// SPDX-License-Identifier: GPL-3.0-or-later
// All positions of one ordinary key, with one to eight distinct modifiers.
#include "keyboard-input.h"
#include <assert.h>
#include <stdio.h>

int main(void)
{
    const uint8_t modifiers[]={KEY_LEFTCTRL,KEY_RIGHTCTRL,KEY_LEFTSHIFT,KEY_RIGHTSHIFT,
                               KEY_LEFTALT,KEY_RIGHTALT,KEY_LEFTMETA,KEY_RIGHTMETA};
    unsigned covered=0;
    for (unsigned n=1;n<=sizeof modifiers;++n)
        for (unsigned i=0;i<=n;++i)
            for (unsigned down=0;down<=1;++down) {
                struct yk_keyboard keys={.count=n+1,.regular=!down,.held=down?0:n+1};
                for (unsigned j=0;j<=n;++j) {
                    uint8_t code=j==i?KEY_TAB:modifiers[j-(j>i)];
                    keys.pending[j]=(struct yk_edge){code,down};
                    keys.down[code]=!down;
                }
                yk_order_chord(&keys);
                unsigned ordinary=down?n:0;
                for (unsigned j=0;j<=n;++j) {
                    unsigned expected=j==ordinary?KEY_TAB:modifiers[j-(j>ordinary)];
                    assert(keys.pending[j].code==expected && keys.pending[j].down==down);
                }
                ++covered;
            }
    struct yk_keyboard rollover={.count=8};
    for (unsigned j=0;j<7;++j)
        rollover.pending[j]=(struct yk_edge){KEY_A+j,1};
    rollover.pending[7]=(struct yk_edge){KEY_RIGHTMETA,1};
    struct yk_keyboard copy=rollover;
    yk_order_chord(&rollover);
    assert(!memcmp(rollover.pending,copy.pending,sizeof copy.pending));
    rollover.count=2;
    rollover.pending[1]=(struct yk_edge){KEY_LEFTCTRL,1};
    rollover.regular=1;
    rollover.down[KEY_TAB]=true;
    copy=rollover;
    yk_order_chord(&rollover);
    assert(!memcmp(rollover.pending,copy.pending,sizeof copy.pending));
    printf("AArch64: %u positions, modifier order stable, rollover and active-key frames unchanged\n",covered);
    return 0;
}
