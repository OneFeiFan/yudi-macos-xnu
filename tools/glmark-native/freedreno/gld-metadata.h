// SPDX-License-Identifier: MIT
// Normalize only the GLD producer's extra metadata for metal2vulkan-air.
// The input here is the compiler's own LLVM printer output, not user GLSL.
#pragma once
#include <string>

static bool xcmGLMetadata(std::string &text) {
    auto locate=[&](const char *name,std::string &value,size_t &begin,size_t &end) {
        const std::string prefix=std::string("\n!")+name+" = !{";
        size_t pos=text.find(prefix);
        if (pos==std::string::npos) return false;
        begin=pos+1;
        size_t at=pos+prefix.size();
        end=text.find('\n',at);
        if (end==std::string::npos || end<=at || text[end-1]!='}') return false;
        value=text.substr(at,end-at-1);
        return true;
    };
    std::string refs;
    size_t begin,end;
    if (!locate("gld.plugin_info",refs,begin,end)) return false;
    text.erase(begin,end-begin+1);
    // The optional language list describes GLSL, not MSL. Do not invent
    // a Metal language version or change the actual AIR version.
    if (locate("air.language_version",refs,begin,end)) {
        if (refs.size()<2 || refs.front()!='!' || refs.find_first_not_of("0123456789",1)!=std::string::npos)
            return false;
        if (text.find("\n"+refs+" = !{!\"OpenGL GLSL\", ")!=std::string::npos)
            text.erase(begin,end-begin+1);
    }
    // The M2V option list has no native-double mode. This negative flag is
    // redundant only if the actual module has no double-precision operations.
    if (text.find("double ")!=std::string::npos || text.find("double*")!=std::string::npos ||
        text.find("double>")!=std::string::npos) return false;
    if (!locate("air.compile_options",refs,begin,end)) return true;
    std::string keep;
    size_t start=0;
    while (start<refs.size()) {
        size_t stop=refs.find(", ",start);
        std::string ref=refs.substr(start,stop-start);
        if (ref.size()<2 || ref.front()!='!' || ref.find_first_not_of("0123456789",1)!=std::string::npos)
            return false;
        if (text.find("\n"+ref+" = !{!\"air.compile.native_double_disable\"}\n")==std::string::npos) {
            if (!keep.empty()) keep+=", ";
            keep+=ref;
        }
        if (stop==std::string::npos) break;
        start=stop+2;
    }
    text.replace(begin,end-begin,"!air.compile_options = !{"+keep+"}");
    return true;
}
