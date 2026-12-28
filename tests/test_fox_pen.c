// SPDX-License-Identifier: GPL-3.0-or-later
// Synthetic input only. No input node, display, kernel module or network.
#include <assert.h>
#include <limits.h>
#include <math.h>
#include <stdio.h>
#include "../tools/boot-native/pen-input.h"
#ifdef YUDI_TEST_ANLAND
#include "anland_tablet.h"
static anland_tablet receiver;
#endif

_Static_assert(sizeof(struct InputEvent)==20, "Anland wire ABI changed");
static struct InputEvent out[YUDI_PEN_RECORDS];

static struct yudi_pen_config config(bool p81) {
    return (struct yudi_pen_config){
        .name=p81 ? "NVTCapacitivePenP81c" : "NVTCapacitivePenM80p",
        .bustype=BUS_SPI, .tool_id=p81 ? 43 : 27, .device_id=p81 ? 103 : 102,
        .width=2880, .height=1800, .rotation=270
    };
}
static struct yudi_pen_snapshot idle(bool p81) {
    return (struct yudi_pen_snapshot){
        .x={.maximum=28799}, .y={.maximum=17999}, .pressure={.maximum=p81 ? 16383 : 8191},
        .tilt_x={.minimum=-60,.maximum=60}, .tilt_y={.minimum=-60,.maximum=60},
        .distance={.maximum=1}
    };
}
static int feed(struct yudi_pen *p, uint16_t type, uint16_t code, int value) {
    struct input_event e={.type=type,.code=code,.value=value};
    e.input_event_sec=42;
    e.input_event_usec=568321;
    return yudi_pen_feed(p,&e,out);
}

static void check(const struct yudi_pen_config *c, unsigned flags, unsigned ms) {
    assert(out[0].type==INPUT_TYPE_TABLET_TOOL && out[0].tablet_tool.tool_type==TABLET_TOOL_PEN);
    assert(out[0].tablet_tool.capabilities==(TABLET_CAP_PRESSURE|TABLET_CAP_DISTANCE|TABLET_CAP_TILT));
    assert(out[0].tablet_tool.tool_id==c->tool_id && out[0].tablet_tool.device_id==c->device_id);
    assert(out[1].type==INPUT_TYPE_TABLET_POSITION && out[1].tablet_position.tool_id==c->tool_id);
    assert(out[2].type==INPUT_TYPE_TABLET_TILT && out[2].tablet_tilt.tool_id==c->tool_id);
    assert(out[3].type==INPUT_TYPE_TABLET_FRAME && out[3].tablet_frame.tool_id==c->tool_id);
    assert(out[3].tablet_frame.flags==flags && out[3].tablet_frame.time_msec==ms);
    if (!(flags&TABLET_FLAG_TIP_DOWN)) assert(!out[1].tablet_position.pressure);
    if (!(flags&TABLET_FLAG_PROXIMITY)) {
        assert(!out[3].tablet_frame.buttons && !out[2].tablet_tilt.distance);
        assert(!out[2].tablet_tilt.tilt_x && !out[2].tablet_tilt.tilt_y);
    }
#ifdef YUDI_TEST_ANLAND
    _Static_assert(sizeof(anland_device_input_t)==sizeof(*out), "producer ABI");
    anland_tablet_sample prev, sample;
    for (int i=0; i<YUDI_PEN_RECORDS; i++) {
        anland_device_input_t input;
        memcpy(&input,&out[i],sizeof(input));
        assert(anland_tablet_feed(&receiver,&input,&prev,&sample)==(i==3));
    }
    assert(sample.flags==flags && sample.time_msec==ms && sample.tool_id==c->tool_id);
    assert(sample.x==out[1].tablet_position.x && sample.y==out[1].tablet_position.y);
    assert(sample.pressure==out[1].tablet_position.pressure && sample.buttons==out[3].tablet_frame.buttons);
    assert(sample.tilt_x==out[2].tablet_tilt.tilt_x && sample.tilt_y==out[2].tablet_tilt.tilt_y);
    assert(sample.distance==out[2].tablet_tilt.distance);
#endif
}
static void report(struct yudi_pen *p, unsigned flags) {
    assert(feed(p,EV_SYN,SYN_REPORT,0)==YUDI_PEN_RECORDS);
    check(&p->config,flags,42568);
}
static void stage(struct yudi_pen *p, uint16_t type, uint16_t code, int value) {
    assert(!feed(p,type,code,value));
}

static void replay(bool p81) {
    struct yudi_pen p={0};
    struct yudi_pen_config c=config(p81);
    struct yudi_pen_snapshot s=idle(p81);
    assert(!yudi_pen_init(&p,&c,&s));
    stage(&p,EV_KEY,KEY_WAKEUP,1);
    stage(&p,EV_ABS,ABS_MT_POSITION_X,800);
    stage(&p,EV_SYN,SYN_REPORT,0);
    stage(&p,EV_ABS,ABS_PRESSURE,512);
    stage(&p,EV_SYN,SYN_REPORT,0); // pressure alone is not a pen
    stage(&p,EV_KEY,BTN_TOOL_PEN,1);
    stage(&p,EV_ABS,ABS_X,28799);
    stage(&p,EV_ABS,ABS_Y,17999);
    stage(&p,EV_ABS,ABS_DISTANCE,1);
    stage(&p,EV_ABS,ABS_TILT_X,-45);
    stage(&p,EV_ABS,ABS_TILT_Y,23);
    stage(&p,EV_SYN,SYN_MT_REPORT,0);
    report(&p,TABLET_FLAG_PROXIMITY);
    assert(out[1].tablet_position.x==2879 && !out[1].tablet_position.y);
    assert(out[2].tablet_tilt.tilt_x==23 && out[2].tablet_tilt.tilt_y==45);
    assert(out[2].tablet_tilt.distance==1);
    stage(&p,EV_SYN,SYN_REPORT,0);
    stage(&p,EV_ABS,ABS_DISTANCE,0);
    stage(&p,EV_KEY,BTN_TOUCH,1);
    stage(&p,EV_ABS,ABS_PRESSURE,2048);
    report(&p,TABLET_FLAG_PROXIMITY|TABLET_FLAG_TIP_DOWN);
    assert(fabsf(out[1].tablet_position.pressure - 2048.f/(float)s.pressure.maximum)<0.000001f);
    assert(out[2].tablet_tilt.distance==0);
    stage(&p,EV_ABS,ABS_PRESSURE,INT_MAX);
    stage(&p,EV_ABS,ABS_TILT_X,INT_MIN);
    stage(&p,EV_ABS,ABS_TILT_Y,INT_MAX);
    stage(&p,EV_KEY,BTN_STYLUS,1);
    stage(&p,EV_KEY,BTN_STYLUS2,1);
    report(&p,TABLET_FLAG_PROXIMITY|TABLET_FLAG_TIP_DOWN);
    assert(out[1].tablet_position.pressure==1 && out[3].tablet_frame.buttons==3);
    assert(out[2].tablet_tilt.tilt_x==60 && out[2].tablet_tilt.tilt_y==60);
    stage(&p,EV_KEY,BTN_TOUCH,0); // pressure counter can stay non-zero on hover
    stage(&p,EV_KEY,BTN_STYLUS,0);
    report(&p,TABLET_FLAG_PROXIMITY);
    assert(out[3].tablet_frame.buttons==TABLET_BUTTON_SECONDARY);
    stage(&p,EV_KEY,BTN_TOOL_PEN,0);
    stage(&p,EV_ABS,ABS_Y,0); // controller's zeroed axes must not jump the cursor
    report(&p,0);
    assert(out[1].tablet_position.x==2879);
    assert(!yudi_pen_disconnect(&p,21,out));
}

static void interrupted(void) {
    struct yudi_pen a={0},b={0};
    struct yudi_pen_config ca=config(false),cb=config(true);
    struct yudi_pen_snapshot sa=idle(false),sb=idle(true);
    assert(!yudi_pen_init(&a,&ca,&sa) && !yudi_pen_init(&b,&cb,&sb));
    stage(&a,EV_KEY,BTN_TOOL_PEN,1);
    stage(&a,EV_KEY,BTN_TOUCH,1);
    stage(&a,EV_ABS,ABS_PRESSURE,400);
    stage(&b,EV_KEY,BTN_TOOL_PEN,1);
    stage(&b,EV_ABS,ABS_Y,17999);
    report(&a,TABLET_FLAG_PROXIMITY|TABLET_FLAG_TIP_DOWN);
    report(&b,TABLET_FLAG_PROXIMITY);
    stage(&a,EV_ABS,ABS_Y,17000);
    assert(feed(&a,EV_SYN,SYN_DROPPED,0)==4);
    check(&ca,TABLET_FLAG_CANCELED,42568);
    assert(out[1].tablet_position.x==0);
    stage(&a,EV_SYN,SYN_DROPPED,0);
    stage(&a,EV_KEY,BTN_TOUCH,1);
    stage(&a,EV_ABS,ABS_Y,199);
    assert(yudi_pen_init(&a,&ca,&sa)==YUDI_PEN_INVALID);
    assert(feed(&a,EV_SYN,SYN_REPORT,0)==YUDI_PEN_RESYNC);
    assert(feed(&a,EV_ABS,ABS_X,8)==YUDI_PEN_RESYNC);
    sa.tip=sa.proximity=true;
    sa.y.value=17999;
    assert(!yudi_pen_init(&a,&ca,&sa));
    stage(&a,EV_SYN,SYN_REPORT,0); // already held when resynchronized
    stage(&a,EV_KEY,BTN_TOUCH,0);
    report(&a,TABLET_FLAG_PROXIMITY);
    assert(out[1].tablet_position.x==2879);
    stage(&a,EV_KEY,BTN_TOUCH,1);
    report(&a,TABLET_FLAG_PROXIMITY|TABLET_FLAG_TIP_DOWN);
    assert(yudi_pen_disconnect(&a,73,out)==4);
    check(&ca,TABLET_FLAG_CANCELED,73);
    assert(!yudi_pen_disconnect(&a,74,out));
    assert(feed(&a,EV_KEY,BTN_TOUCH,1)==YUDI_PEN_INVALID);
    assert(yudi_pen_disconnect(&b,75,out)==4);
    check(&cb,TABLET_FLAG_CANCELED,75);
    assert(out[1].tablet_position.x==2879);
}

static void reconnect(void) {
    struct yudi_pen p={0};
    struct yudi_pen_config c=config(true);
    struct yudi_pen_snapshot s=idle(true);
    assert(!yudi_pen_init(&p,&c,&s));
    stage(&p,EV_KEY,BTN_TOOL_PEN,1);
    stage(&p,EV_KEY,BTN_TOUCH,1);
    stage(&p,EV_ABS,ABS_PRESSURE,16383);
    stage(&p,EV_ABS,ABS_Y,17999);
    report(&p,TABLET_FLAG_PROXIMITY|TABLET_FLAG_TIP_DOWN);
    assert(out[1].tablet_position.x==2879 && out[1].tablet_position.pressure==1);
    assert(yudi_pen_init(&p,&c,&s)==YUDI_PEN_INVALID); // no lost release
    assert(yudi_pen_disconnect(&p,80,out)==4);
    check(&c,TABLET_FLAG_CANCELED,80);
    c.width=1280;
    c.height=720;
    c.rotation=0;
    s.x.value=28799;
    s.proximity=true;
    s.tip=true;
    assert(!yudi_pen_init(&p,&c,&s));
    stage(&p,EV_SYN,SYN_REPORT,0);
    stage(&p,EV_ABS,ABS_PRESSURE,1300);
    stage(&p,EV_SYN,SYN_REPORT,0); // no phantom continuation before lift
    stage(&p,EV_KEY,BTN_TOUCH,0);
    report(&p,TABLET_FLAG_PROXIMITY);
    assert(out[1].tablet_position.x==1279 && out[1].tablet_position.y==0);
    stage(&p,EV_KEY,BTN_TOOL_PEN,0);
    report(&p,0);
    stage(&p,EV_SYN,SYN_DROPPED,0); // no second release for an idle tool
    assert(feed(&p,EV_SYN,SYN_REPORT,0)==YUDI_PEN_RESYNC);
    assert(!yudi_pen_disconnect(&p,90,out));
}

static void geometry(void) {
    const int projected[][4]={{200,0,30,5},{200,100,-5,30},{0,100,-30,-5},{0,0,5,-30}};
    for (unsigned i=0;i<4;i++) {
        struct yudi_pen p={0};
        struct yudi_pen_config c=config(false);
        struct yudi_pen_snapshot s=idle(false);
        c.rotation=i*90;
        c.width=201; c.height=101;
        s.x=(struct input_absinfo){.minimum=10,.maximum=210,.value=INT_MAX};
        s.y=(struct input_absinfo){.minimum=-100,.maximum=100,.value=INT_MIN};
        s.tilt_x.value=30; s.tilt_y.value=5;
        s.proximity=true;
        assert(!yudi_pen_init(&p,&c,&s));
        report(&p,TABLET_FLAG_PROXIMITY);
        assert(out[1].tablet_position.x==projected[i][0] && out[1].tablet_position.y==projected[i][1]);
        assert(out[2].tablet_tilt.tilt_x==projected[i][2] && out[2].tablet_tilt.tilt_y==projected[i][3]);
        stage(&p,EV_ABS,ABS_X,110);
        stage(&p,EV_ABS,ABS_Y,0);
        report(&p,TABLET_FLAG_PROXIMITY);
        assert(out[1].tablet_position.x==100 && out[1].tablet_position.y==50);
        assert(yudi_pen_disconnect(&p,900,out)==4);
        check(&c,TABLET_FLAG_CANCELED,900);
    }
}

static void reject_invalid(void) {
    struct yudi_pen p={0};
    struct yudi_pen_config c=config(false);
    struct yudi_pen_snapshot s=idle(false);
    c.name="NVTCapacitiveTouchScreen";
    assert(yudi_pen_init(&p,&c,&s)==YUDI_PEN_INVALID);
    c=config(false); c.bustype=BUS_VIRTUAL;
    assert(yudi_pen_init(&p,&c,&s)==YUDI_PEN_INVALID);
    c=config(false); c.tool_id=0;
    assert(yudi_pen_init(&p,&c,&s)==YUDI_PEN_INVALID);
    c=config(false); c.rotation=45;
    assert(yudi_pen_init(&p,&c,&s)==YUDI_PEN_INVALID);
    c=config(false); c.width=1;
    assert(yudi_pen_init(&p,&c,&s)==YUDI_PEN_INVALID);
    c=config(false); s.pressure.maximum=s.pressure.minimum;
    assert(yudi_pen_init(&p,&c,&s)==YUDI_PEN_INVALID);
    s=idle(false); s.tilt_x.maximum=91;
    assert(yudi_pen_init(&p,&c,&s)==YUDI_PEN_INVALID);
    s=idle(false); s.buttons=4;
    assert(yudi_pen_init(&p,&c,&s)==YUDI_PEN_INVALID);
}

int main(void) {
    replay(false);
    replay(true);
    interrupted();
    reconnect();
    geometry();
    reject_invalid();
    puts("PEN-1 OK M80p P81c hover tip pressure tilt distance buttons leave drop resync disconnect reconnect rotation bounds");
#ifdef YUDI_TEST_ANLAND
    puts("Anland producer accepted every sample only at FRAME");
#endif
    return 0;
}
