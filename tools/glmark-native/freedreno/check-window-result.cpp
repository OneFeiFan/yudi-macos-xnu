// SPDX-License-Identifier: GPL-3.0-or-later
// Optional arguments: recorded fallback log followed by a hardware control.
#include "window-result.h"
#include <fstream>
#include <iterator>
#include <string>
#include <cassert>
int main(int argc,char**argv) {
    if (argc!=1 && argc!=3) return 2;
    for(int i=1;i<argc;i++){
        std::ifstream f(argv[i]); assert(f.good());
        std::string s{std::istreambuf_iterator<char>(f), {}};
        assert(s.size()>80);
        assert(fallbackReported(s)==(i==1));
    }
    assert(fallbackReported("Fallback to SW vertex processing in drawCore"));
    assert(fallbackReported("UNSUPPORTED (log once): Fallback to SW fragment processing"));
    assert(fallbackReported("Apple Software Renderer"));
    assert(!fallbackReported("GL_RENDERER: Turnip Adreno (TM) 725"));
}
