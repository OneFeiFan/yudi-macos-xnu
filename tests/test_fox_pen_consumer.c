// SPDX-License-Identifier: GPL-3.0-or-later
// In-memory evdev -> Anland -> existing input_in format. No device required.
#define _GNU_SOURCE
#include <assert.h>
#include <fcntl.h>
#include <stdio.h>
#include "../tools/boot-native/pen-input.h"
#include "../source/graphics/display-bridge/bridge-pen.h"

_Static_assert(sizeof(struct InputEvent)==sizeof(anland_device_input_t),"Anland ABI");
extern void guest_record(const struct yudi_pen_record *, int changed, const uint8_t *want);

static struct InputEvent packet[4];
static struct bridge_pen bridge;
static struct yudi_pen pen;
static int sink[2];
static const struct display_viewport full={0,0,2880,1800};
static const uint8_t hover[]={8,255,127,0,0,0,0,23,211,255};
static const uint8_t pressed[]={15,255,127,0,0,255,63,23,211,0};
static const uint8_t up[]={0,255,127,0,0,0,0,0,0,0};

static int inject(uint16_t type,uint16_t code,int value) {
    struct input_event e={.type=type,.code=code,.value=value};
    e.input_event_sec=3;
    return yudi_pen_feed(&pen,&e,packet);
}
static void stage(uint16_t type,uint16_t code,int value) { assert(!inject(type,code,value)); }

static void no_data(void) {
    uint8_t byte;
    assert(read(sink[0],&byte,1)==-1 && errno==EAGAIN);
}
static void sample(const uint8_t *want, int change) {
    for (unsigned i=0; i<3; ++i) {
        struct yudi_pen_record r;
        assert(read(sink[0],&r,sizeof(r))==sizeof(r)); // exercise a split between every word
        assert(r.type==YUDI_PEN_TYPE && (r.code>>14)==i);
        guest_record(&r,i==2 && change,i==2 ? want : NULL);
    }
    no_data();
}
static void transfer(unsigned i,struct display_viewport v) {
    anland_device_input_t ev;
    memcpy(&ev,&packet[i],sizeof(ev));
    assert(bridge_pen_feed(&bridge,sink[1],&ev,v,12)==1);
}
static void send_frame(struct display_viewport v) {
    for (unsigned i=0;i<4;i++) {
        transfer(i,v);
        if (i!=3) no_data();
    }
}
static void frame(void) {
    assert(inject(EV_SYN,SYN_REPORT,0)==4);
    send_frame(full);
}
static void point(bool touch) {
    stage(EV_KEY,BTN_TOUCH,touch);
    if (touch) stage(EV_ABS,ABS_PRESSURE,pen.pending.pressure.maximum);
    stage(EV_KEY,BTN_STYLUS,touch);
    stage(EV_KEY,BTN_STYLUS2,touch);
    stage(EV_ABS,ABS_DISTANCE,!touch);
    frame();
    sample(touch ? pressed : hover,1);
}
static void replay(bool second) {
    struct yudi_pen_config c={
        .name=second ? "NVTCapacitivePenP81c" : "NVTCapacitivePenM80p",
        .bustype=BUS_SPI,.tool_id=second ? 5 : 2,.device_id=second ? 3 : 9,
        .width=2880,.height=1800,.rotation=270
    };
    struct yudi_pen_snapshot s={
        .x={.value=28799,.maximum=28799},.y={.value=17999,.maximum=17999},
        .pressure={.maximum=second ? 16383 : 8191},
        .tilt_x={.minimum=-60,.maximum=60,.value=45},
        .tilt_y={.minimum=-60,.maximum=60,.value=23},.distance={.maximum=1,.value=1}
    };
    assert(!yudi_pen_init(&pen,&c,&s));
    stage(EV_KEY,BTN_TOOL_PEN,1);
    frame();
    sample(hover,1);
    point(true);
    assert(!bridge_pen_tick(&bridge,sink[1],1011));
    assert(bridge_pen_tick(&bridge,sink[1],1012)==1);
    sample(pressed,0);
    anland_device_input_t touch={.type=ANLAND_DEVICE_IN_TOUCH};
    assert(!bridge_pen_feed(&bridge,sink[1],&touch,full,12));
    no_data();

    transfer(0,full);
    transfer(2,full); // missing position cancels a stroke
    sample(up,1);
    struct InputEvent saved[4];
    memcpy(saved,packet,sizeof(packet));
    struct yudi_pen other={.config=c};
    other.config.tool_id=70;
    yudi_pen_publish(&other,0,3000,packet); // idle sibling cannot clear this pen's guard
    send_frame(full);
    no_data();
    memcpy(packet,saved,sizeof(packet));
    send_frame(full); // a held tip cannot resume the old stroke
    no_data();
    point(false);
    point(true);
    transfer(0,full);
    assert(!bridge_pen_feed(&bridge,sink[1],&touch,full,12)); // interleaving never eats a touch
    sample(up,1);
    point(false);
    transfer(0,full);
    assert(bridge_pen_tick(&bridge,sink[1],113)==1);
    sample(up,1);
    send_frame(full);
    sample(hover,1);
    packet[1].tablet_position.pressure=NAN;
    transfer(0,full);
    transfer(1,full);
    sample(up,1);

    point(false);
    transfer(0,full);
    ++packet[1].tablet_position.tool_id;
    transfer(1,full);
    sample(up,1);
    point(false);
    point(true);
    send_frame((struct display_viewport){100,0,2680,1800}); // hit black bar
    sample(up,1);
    send_frame(full);
    no_data();
    point(false);
    packet[1].tablet_position.x=100;
    packet[1].tablet_position.y=900;
    send_frame((struct display_viewport){100,0,2680,1800});
    sample((uint8_t[]){8,0,0,9,64,0,0,23,211,255},1);
    point(true);
    assert(inject(EV_SYN,SYN_DROPPED,0)==4);
    send_frame(full);
    sample(up,1);
    assert(inject(EV_SYN,SYN_REPORT,0)==YUDI_PEN_RESYNC);
    assert(!yudi_pen_init(&pen,&c,&s));
    yudi_pen_publish(&pen,0,3000,packet); // recovered snapshot is out of range
    send_frame(full);
    no_data();
    stage(EV_KEY,BTN_TOOL_PEN,1);
    point(true);
    point(false);
    stage(EV_KEY,BTN_TOOL_PEN,0);
    frame();
    sample(up,1);
    assert(!yudi_pen_disconnect(&pen,3000,packet));
    assert(bridge_pen_reset(&bridge,sink[1],12)==1);
    no_data();
}
void replay_host(void) {
    assert(pipe2(sink,O_NONBLOCK|O_CLOEXEC)==0);
    bridge.sequence=YUDI_PEN_SEQ_MASK;
    replay(false);
    replay(true);
    close(sink[0]);
    close(sink[1]);
}
