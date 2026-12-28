// SPDX-License-Identifier: GPL-3.0-or-later
// Compiled after the existing resume replay's fake clock, EVIOCGID,
// FIFO-backed input devices and real poll dispatch, with no live input.
extern void day_report(unsigned mask, unsigned key);
extern void day_wire(int fd);

#define DOWN(c) EVT(EV_KEY,c,1)
#define UP(c) EVT(EV_KEY,c,0)
#define CHORD(m,k) DOWN(k),DOWN(m),SYNC,UP(m),UP(k),SYNC

static void check_chord(unsigned mask, unsigned key)
{
#ifdef DAY_BEFORE
    day_report(0,key); // observable press without its intended modifier
    day_report(mask,key);
    day_report(0,key);
#else
    day_report(mask,0);
    day_report(mask,key);
    day_report(mask,0);
#endif
    day_report(0,0);
}

int main(void)
{
    assert(!mkdir("events",0700));
    assert(!socketpair(AF_UNIX,SOCK_STREAM|SOCK_CLOEXEC,0,data));
    for (int i=0;i<BASE;++i) {
        int p[2];
        assert(!pipe2(p,O_NONBLOCK|O_CLOEXEC));
        ev[i]=(struct pollfd){p[0],POLLIN,0};
        chassis[i]=p[1];
    }
    add(0);add(1);
    assert(!yk_start(&hub,keys,data[0],"events"));
    assert(!yp_start(&tools,pen,data[0],"events",true));
    assert(!boundary(0));
    day_wire(data[1]);

    // The ordinary usage precedes the modifier inside the same evdev report.
    WRITE(0,CHORD(KEY_LEFTCTRL,KEY_SPACE),CHORD(KEY_LEFTMETA,KEY_S),CHORD(KEY_RIGHTMETA,KEY_TAB));
    accessory();
    check_chord(1,44);
    check_chord(8,22);
    check_chord(128,43);
    assert(!hub.keys.held && !hub.keys.count);empty();
#ifdef DAY_BEFORE
    puts("original: Ctrl+Space, Command+S and Command+Tab expose three plain key presses");
#else
    // Mixed polarity is a sequence. Never merge or reorder an actual tap.
    WRITE(0,DOWN(KEY_S),UP(KEY_S),DOWN(KEY_LEFTMETA),SYNC,UP(KEY_LEFTMETA),SYNC);
    accessory();
    day_report(0,22);day_report(0,0);day_report(8,0);day_report(0,0);empty();
    // Holding Ctrl across reports must not alter the preceding Space press.
    WRITE(0,DOWN(KEY_SPACE),SYNC,DOWN(KEY_LEFTCTRL),SYNC,UP(KEY_SPACE),SYNC,UP(KEY_LEFTCTRL),SYNC);
    accessory();
    day_report(0,44);day_report(1,44);day_report(1,0);day_report(0,0);empty();
    // Two modifiers in a single report retain their own order.
    WRITE(0,DOWN(KEY_Z),DOWN(KEY_LEFTSHIFT),DOWN(KEY_LEFTMETA),SYNC,
            UP(KEY_LEFTSHIFT),UP(KEY_LEFTMETA),UP(KEY_Z),SYNC);
    accessory();
    day_report(2,0);day_report(10,0);day_report(10,29);
    day_report(10,0);day_report(8,0);day_report(0,0);empty();

    // Hold the switcher open, lose its releases, leave an incomplete press
    // and receive the next input-source switch in the first read after sleep.
    WRITE(0,DOWN(KEY_TAB),DOWN(KEY_LEFTMETA),SYNC,DOWN(KEY_W));
    accessory();
    day_report(8,0);day_report(8,43);empty();
    assert(hub.keys.held==2 && hub.keys.count==1);
    WRITE(0,SYNC);
    asleep+=8*3600;
    WRITE(0,EVT(EV_KEY,KEY_TAB,2),CHORD(KEY_RIGHTCTRL,KEY_SPACE));
    accessory();
    day_report(8,0);day_report(0,0);
    check_chord(16,44);empty();
    assert(hub.keys.owner && !hub.keys.held && !hub.keys.count);
    // A torn chord is discarded before synchronization. The next completed
    // frame can still save the document.
    WRITE(0,DOWN(KEY_SPACE),DOWN(KEY_LEFTCTRL),EVT(EV_SYN,SYN_DROPPED,0),SYNC,
            CHORD(KEY_LEFTMETA,KEY_S));
    accessory();
    check_chord(8,22);
    assert(!hub.keys.held && !hub.keys.count && !in.request);empty();
    puts("candidate: same-frame chords protected, sequence order retained, post-wake shortcut clean");
#endif
    return 0;
}
