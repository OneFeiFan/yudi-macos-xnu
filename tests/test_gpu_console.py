# SPDX-License-Identifier: MIT
"""Run the console writer from the exact patched host, including its line filter."""
from pathlib import Path
import runpy
import shutil
import subprocess as sp
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
XNU = ROOT / 'source/xnulinux'
WIFI = ROOT / 'tools/boot-menu/wifi'
PATCH = ROOT / 'tools/gpu-native/host/xnu-ko.patch'


def project(tmp):
    ko = tmp / 'xnu-ko'
    shutil.copytree(XNU / 'xnu-ko', ko)
    native = runpy.run_path(str(WIFI / 'native/stage.py'))['rec'](tmp / 'native')
    for f in ('scan-abi.h', 'scan-slot.h', 'scan-host.h'):
        shutil.copyfile(native / f, ko / f)
    for patch in (XNU / 'fki-memory/xnu-ko.patch', XNU / 'fki-memory/host-service.patch',
                  WIFI / 'scan-host.patch', WIFI / 'after-disk.patch', PATCH):
        sp.run(['patch', '-s', '-p1', '--batch', '--forward', '--fuzz=0', '-i', patch],
               cwd=ko, check=True)
    return (ko / 'xnu_main.c').read_text()


HEADER = r"""
#include <assert.h>
#include <stdbool.h>
#include <pthread.h>
#include <sched.h>
#include <string.h>
#define cpu_relax() sched_yield()
#define noinline __attribute__((noinline))
#define x_strncmp strncmp
static int quiet_console = 1;
static void logs(const char *);
"""

TEST = r"""
#define PREFIX "darwin console: "
#define OFF (sizeof(PREFIX) - 1)
#define WRITE(s) xnu_console_write((s), sizeof(s) - 1)
static char record[24][OFF + 1000];
static unsigned count;
static pthread_barrier_t gate;
static _Thread_local bool hold;
static void sync_gate(void) {
    int rc = pthread_barrier_wait(&gate);
    assert(rc == 0 || rc == PTHREAD_BARRIER_SERIAL_THREAD);
}
static void logs(const char *s) {
    unsigned index = __atomic_fetch_add(&count, 1, __ATOMIC_RELAXED);
    assert(index < 24);
    if (hold) {
        /* Keep the completed line live while the other CPU calls logs. */
        sync_gate();
        sync_gate();
    }
    assert(!strncmp(s, PREFIX, OFF) && strlen(s) < sizeof(record[0]));
    strcpy(record[index], s);
}
static void *finish(void *p) {
    (void)p;
    hold = true;
    WRITE("a");
    return NULL;
}
static void *append(void *p) {
    sync_gate();
    xnu_console_write(p, 1);
    return NULL;
}
static void *ack(void *p) {
    (void)p;
    WRITE("ACK 17\r\n");
    return NULL;
}
int main(void) {
    pthread_t worker;
    char full[998], cr[1100];
    memset(full, 'x', sizeof(full));
    memset(cr, '\r', sizeof(cr));
    assert(!pthread_barrier_init(&gate, NULL, 2));
    xnu_console_write(NULL, 3);
    xnu_console_write(cr, sizeof(cr));
    xnu_console_write(full, sizeof(full));
    assert(!count);
    assert(!pthread_create(&worker, NULL, finish, NULL));
    sync_gate();
    WRITE("YUDI_DIAG_READY\n");
    sync_gate();
    assert(!pthread_join(worker, NULL));
    assert(count == 2 && !memcmp(record[0] + OFF, full, sizeof(full)));
    assert(!strcmp(record[0] + OFF + sizeof(full), "a"));
    assert(!strcmp(record[1], PREFIX "YUDI_DIAG_READY"));

    /* Two writers arrive with the current length at 998. Only one can
       complete the old chunk. The other starts the next one. */
    xnu_console_write(full, sizeof(full));
    assert(!pthread_create(&worker, NULL, append, "a"));
    append("b");
    assert(!pthread_join(worker, NULL));
    WRITE("\n");
    assert(count == 4 && !memcmp(record[2] + OFF, full, sizeof(full)));
    const char *end = record[2] + OFF + sizeof(full);
    const char *next = record[3] + OFF;
    assert((!strcmp(end, "a") && !strcmp(next, "b")) ||
           (!strcmp(end, "b") && !strcmp(next, "a")));

    WRITE("YUDI_DIAG_");
    assert(!pthread_create(&worker, NULL, ack, NULL));
    assert(!pthread_join(worker, NULL));
    assert(!strcmp(record[4], PREFIX "YUDI_DIAG_ACK 17"));
    WRITE("ACMTRM hidden\n\r\nYUDI_EVENT a\r\n");
    WRITE("sh# ");
    WRITE("$ ");
    WRITE("> ");
    assert(count == 10 && !strcmp(record[5], PREFIX));
    assert(!strcmp(record[6], PREFIX "YUDI_EVENT a"));
    assert(!strcmp(record[7], PREFIX "sh# "));
    assert(!strcmp(record[8], PREFIX "$ "));
    assert(!strcmp(record[9], PREFIX "> "));
    quiet_console = 0;
    WRITE("ACMTRM visible\n");
    assert(count == 11 && !strcmp(record[10], PREFIX "ACMTRM visible"));
    assert(!pthread_barrier_destroy(&gate));
    return 0;
}
"""


class Console(unittest.TestCase):
    def test_host_line_boundary_and_handoff(self):
        (ROOT / 'out').mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=ROOT / 'out') as tmp:
            tmp = Path(tmp)
            source = project(tmp)
            self.assertNotIn('static char line[1000]', source)
            self.assertEqual(source.count('xnu_console_write((const char *)a1, a2);'), 1)
            def function(declaration):
                start = source.index(declaration)
                return source[start:source.index('\n}', start) + 2] + '\n'
            code = HEADER + function('static int quiet_line(') + function('static noinline void xnu_console_write(') + TEST
            exe = tmp / 'console'
            sp.run(['cc', '-std=gnu11', '-O2', '-Wall', '-Wextra', '-Werror', '-pthread',
                    '-fsanitize=undefined,bounds', '-fno-sanitize-recover=all', '-x', 'c', '-', '-o', exe],
                   input=code, text=True, check=True)
            sp.run([exe], check=True, timeout=10)


if __name__ == '__main__':
    unittest.main()
