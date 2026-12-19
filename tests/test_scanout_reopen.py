"""Exercise the optional, lock-held IOSurface read probe without an Apple SDK."""
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "source/xnulinux/gpu/xnu-cpu-metal/src/xnu-cpu-metal-bundle"

PREAMBLE = r"""
#include <atomic>
#include <cassert>
#include <cstddef>
#include <thread>
#include "scanout-fingerprint.h"
struct Surface {
    unsigned sid, seed;
    bool plane=true, valid=true;
    uint8_t pixel[4]={1,2,3,255};
};
using IOSurfaceRef = Surface *;
static std::atomic<unsigned> reports{}, views{}, ticks{};
static bool xcmIsWindowServerScanoutPlane(Surface *s){return s->plane;}
static uint32_t IOSurfaceGetID(Surface *s){return s->sid;}
static uint32_t IOSurfaceGetSeed(Surface *s){return s->seed;}
static size_t IOSurfaceGetWidth(Surface *){return 1;}
static size_t IOSurfaceGetHeight(Surface *){return 1;}
static uint64_t mach_absolute_time(){return ++ticks;}
struct Layout { uint8_t *base; unsigned pitch; };
static Layout xcmSeededBGRALayout(Surface *s,size_t,size_t){
    ++views;
    return {s->valid?s->pixel:nullptr,4};
}
#define OS_LOG_DEFAULT 0
static void os_log(int,const char*,unsigned sid,unsigned seed,unsigned after,
                   uint64_t t,uint64_t end,unsigned fp,size_t w,size_t h,size_t pitch) {
    assert(sid && seed==after && end>t && w==1 && h==1 && pitch==4);
    uint8_t rgba[]={1,2,3,17};
    assert(fp==yudi_scanout_fp(rgba,1,1,4).hash);
    ++reports;
}
"""
CASES = r"""
int main(){
    Surface a{3,320},other{11,320},ordinary{3,320,false};
    xcmSampleScanoutReopen(&a);
    xcmNoteScanoutWrite(3,320);
    for(unsigned i=0;i<2048;i++) xcmSampleScanoutReopen(&ordinary);
    xcmSampleScanoutReopen(&other);
    assert(!views && !reports);
    a.seed=336;
    xcmSampleScanoutReopen(&a);
    assert(!views && !reports);
    a.seed=320;
    a.valid=false;
    xcmSampleScanoutReopen(&a);
    assert(views==1 && !reports);
    a.valid=true;
    std::thread threads[12];
    for(auto &t:threads) t=std::thread([&]{xcmSampleScanoutReopen(&a);});
    for(auto &t:threads) t.join();
    assert(reports==1);
    xcmSampleScanoutReopen(&a);
    assert(reports==1);
    xcmNoteScanoutWrite(3,320);
    xcmNoteScanoutWrite(11,320);
    xcmSampleScanoutReopen(&a);
    assert(reports==1);
    xcmSampleScanoutReopen(&other);
    assert(reports==2);
    a.seed=321;
    xcmNoteScanoutWrite(a.sid,a.seed);
    xcmSampleScanoutReopen(&a);
    assert(reports==2);
}
"""


class ReopenTest(unittest.TestCase):
    def test_existing_read_bracket_only(self):
        source = (PLUGIN / "XnuCpuMetalPlugin.mm").read_text()
        start = source.index("// Diagnostic build only. Tokens")
        end = source.index("#endif", start)
        body = source[start:end]
        self.assertNotIn("IOSurfaceLock(", body)
        self.assertNotIn("memcpy(", body)
        read = source[source.index("static bool xcmBeginSeededIOSurfaceAccess("):
                      source.index("static bool xcmEndSeededIOSurfaceAccess(")]
        self.assertLess(read.index("if (!write && status == kIOReturnSuccess)"),
                        read.index("xcmSampleScanoutReopen(surface)"))
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp)/"probe"
            subprocess.run(["g++","-std=c++20","-O2","-pthread","-Wall","-Werror",
                            "-fsanitize=undefined,bounds","-fno-sanitize-recover=all",
                            "-I",str(PLUGIN),"-x","c++","-","-o",str(exe)],
                           input=PREAMBLE+body+CASES,text=True,check=True)
            subprocess.run([exe],check=True,timeout=8)

    def test_reopen_history_has_its_own_budget(self):
        collector = ROOT / "source/yudi-integration/diagnostics/collect-gpu-guest-incident.sh"
        script = subprocess.check_output(
            ["sh", str(collector), "guest-command", "combo", "attempt"], text=True)
        self.assertIn('eventMessage BEGINSWITH "YUDI_COMP_SCANOUT_REOPEN "', script)
        awk = script.split(' -v mark="$mark" \'', 1)[1].split("' " + '"$tmp/messages"', 1)[0]
        prefix = "2026-12-17 01:02:44.901 Df WindowServer[185:77c] "
        reopen = (prefix + "YUDI_COMP_SCANOUT_REOPEN sid=3 seed=320/320 "
                  "t=4950666200/4950666300 fp=82adc8ab w=1280 h=800 pitch=5120")
        rows = [reopen] + [prefix + "YUDI_COMP_SURFACE sid=7"] * 128
        result = subprocess.run(["awk", "-v", "mark=sample", awk],
                                input="\n".join(rows) + "\n", check=True,
                                text=True, capture_output=True)
        self.assertEqual(result.stdout.splitlines().count("sample record " + reopen), 1)
        self.assertIn("sample dropped kind=YUDI_COMP_SURFACE records=32", result.stdout)
