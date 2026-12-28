# SPDX-License-Identifier: GPL-3.0-or-later
"""Synthetic editing shortcuts through REC, the bridge and the guest HID encoder."""
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
INPUT = ROOT/'source/xnulinux/kexts/XnuInput'
BRIDGE = ROOT/'source/graphics/display-bridge'
HOST = r"""
#include "keyboard-input.h"
#include <assert.h>
static struct yk_keyboard k={.owner=1};
void edge(int fd, unsigned key, int value) {
    struct input_event e={.type=EV_KEY,.code=key,.value=value};
    assert(!yk_feed(&k,fd,1,&e));
    e=(struct input_event){.type=EV_SYN,.code=SYN_REPORT};
    assert(!yk_feed(&k,fd,1,&e));
}
"""
GUEST = r"""
#include <cassert>
#include <sys/mman.h>
#include <sys/socket.h>
#include <linux/input.h>
#include "protocol.h"
#include "anland_device.h"
#include "bridge-keyboard.h"
#include "YudiKeyboardHID.h"
extern "C" void edge(int fd,unsigned key,int value);
@table@
int in_fd, wire[2];
bridge_keyboard keyboard{};
YudiKeyboardHID hid{};
uint8_t fModifiers, fKeys[6], sent[8], last[8];
off_t cursor;
void consume(bridge_key_record e) {
    const int evKey=1;
    if (!e.type) {
        hid.report(fModifiers,fKeys,sent,YudiKeyboardHID::resetRecord(e.code,e.value),
            [](const uint8_t *r) {memcpy(last,r,8); return true;});
        return;
    }
    @key@
}
void drain() {
    bridge_key_record e;
    while (pread(in_fd,&e,sizeof e,cursor)==sizeof e) {
        cursor+=sizeof e;
        consume(e);
    }
}
void report(uint8_t mods,uint8_t usage) {
    data_msg hdr;
    anland_device_input_t ev;
    assert(recv(wire[1],&hdr,sizeof hdr,MSG_DONTWAIT)==sizeof hdr);
    assert(hdr.type==DATA_MSG_INPUT_EVENT && hdr.size==sizeof ev);
    assert(recv(wire[1],&ev,sizeof ev,MSG_DONTWAIT)==sizeof ev);
    assert(ev.type==ANLAND_DEVICE_IN_KEY);
    @route@
    drain();
    const uint8_t expected[8]={mods,0,usage};
    assert(!memcmp(last,expected,8));
}
#ifdef YUDI_REC_ACCESSIBILITY
extern "C" void accessibility(int fd);
#else
void check(unsigned code,int down,uint8_t mods,uint8_t usage) {
    edge(wire[0],code,down);
    report(mods,usage);
}
#endif
int main() {
    @mapping@
    assert(socketpair(AF_UNIX,SOCK_STREAM,0,wire)==0);
    in_fd=memfd_create("synthetic",MFD_CLOEXEC);
    assert(in_fd>=0);
    bridge_keyboard_start(&keyboard,in_fd);
    drain();
#ifdef YUDI_REC_ACCESSIBILITY
    accessibility(wire[0]);
    report(4,0);report(12,0);report(12,62);
    report(12,0);report(4,0);report(0,0);
    char leftover;
    assert(recv(wire[1],&leftover,1,MSG_DONTWAIT)<0 && errno==EAGAIN);
#else
    struct Case { unsigned mod, key; uint8_t mask, usage; };
    const Case cases[]={
        {KEY_LEFTCTRL,KEY_SPACE,1,44},{KEY_RIGHTCTRL,KEY_SPACE,16,44},
        {KEY_LEFTMETA,KEY_C,8,6},{KEY_RIGHTMETA,KEY_V,128,25},
        {KEY_LEFTMETA,KEY_S,8,22},{KEY_LEFTMETA,KEY_Z,8,29},
        {KEY_LEFTALT,KEY_LEFT,4,80},{KEY_RIGHTALT,KEY_RIGHT,64,79},
        {KEY_LEFTSHIFT,KEY_END,2,77},{KEY_RIGHTSHIFT,KEY_HOME,32,74},
    };
    for (auto c:cases) {
        check(c.mod,1,c.mask,0);
        check(c.key,1,c.mask,c.usage);
        check(c.key,0,c.mask,0);
        check(c.mod,0,0,0);
    }
    check(KEY_LEFTMETA,1,8,0);
    check(KEY_RIGHTSHIFT,1,40,0);
    check(KEY_Z,1,40,29);
    check(KEY_LEFTMETA,0,32,29);
    check(KEY_Z,0,32,0);
    check(KEY_RIGHTSHIFT,0,0,0);
#endif
    assert(cursor==lseek(in_fd,0,SEEK_END));
    close(wire[0]);close(wire[1]);close(in_fd);
}
"""


class Editing(unittest.TestCase):
    def test_shortcuts(self):
        self.replay(False)

    def test_tablet_shortcut(self):
        self.replay(True)

    def replay(self,access):
        # Compile the translation code verbatim. A change in its boundaries
        # requires review rather than leaving a second key map in the fixture.
        src = (INPUT/'XnuInput.cpp').read_text()
        bridge = (BRIDGE/'mac-anland-fixed-shared.c').read_text()
        def part(text, start, end):
            i = text.index(start)
            return text[i:text.index(end,i)]
        guest = GUEST.replace('@table@',part(src,'const uint8_t hidToLinux','// QEMU hw/input'))
        guest = guest.replace('@mapping@',part(src,'for (unsigned usage = 0;', 'fKeyboard = makeDevice'))
        guest = guest.replace('@key@',part(src,'if (e.type == evKey && e.code < 0x100)', ' else if (e.type == evKey && e.code == btnTouch)'))
        guest = guest.replace('@route@',part(bridge,'if (ev.key.action == ANLAND_DEVICE_ACTION_DOWN ||', '#else'))
        with tempfile.TemporaryDirectory() as tmp:
            flags = ['-Wall','-Wextra','-Werror','-fsanitize=undefined','-fno-sanitize-recover=all',
                     '-I',ROOT/'vendor/anland/common','-I',ROOT/'tools/boot-native','-I',INPUT,'-I',BRIDGE]
            def compile_part(cc, source, obj, code):
                (Path(tmp)/source).write_text(code)
                subprocess.run([cc,*flags,'-c',source,'-o',obj],cwd=tmp,check=True)
            extra = []
            if access:
                flags += ['-DYUDI_REC_KEYBOARD=1','-DYUDI_REC_PEN=1','-DYUDI_REC_ACCESSIBILITY=1',
                          '-I/usr/include/libdrm','-O1','-ffunction-sections','-fdata-sections']
                subprocess.run(['cc',*flags,'-c',ROOT/'tests/test_fox_access.c','-o','host.o'],
                               cwd=tmp,check=True)
                extra = ['-Wl,--gc-sections,--wrap=send,--wrap=ioctl,--wrap=clock_gettime']
            else:
                compile_part('cc','host.c','host.o',HOST)
            compile_part('g++','guest.cpp','guest.o',guest)
            subprocess.run(['g++',*flags,*extra,'host.o','guest.o','-o','replay'],cwd=tmp,check=True)
            subprocess.run(['./replay'],cwd=tmp,check=True,timeout=5)


if __name__ == '__main__':
    unittest.main()
