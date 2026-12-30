// SPDX-License-Identifier: BSD-2-Clause-Patent
// Synthetic, redistributable fixtures for the local driver's AIR decoder.
#include "AirEnvelope.h"
#include <cassert>
#include <vector>

using Vec = std::vector<uint8_t>;
using airEnvelope::module;

template<class T> void put(Vec &v, size_t p, T n) {
    assert(p <= v.size() && sizeof n <= v.size() - p);
    std::memcpy(v.data() + p, &n, sizeof n);
}

int main() {
    Vec raw{'B', 'C', 0xc0, 0xde, 1, 2, 3, 4};
    assert(module(raw, 2).size() == raw.size());
    Vec wrapped(20);
    put<uint32_t>(wrapped, 0, 0x0b17c0de);
    put<uint32_t>(wrapped, 8, 20);
    put<uint32_t>(wrapped, 12, raw.size());
    wrapped.insert(wrapped.end(), raw.begin(), raw.end());
    assert(module(wrapped, 1).data() == wrapped.data() + 20);

    // Two records, vertex followed by fragment. OFFT uses the final field.
    constexpr size_t rec = 4 + 7 + 14 + 30 + 4;
    constexpr size_t base = 92 + 2 * rec + 4;
    Vec m(base);
    std::memcpy(m.data(), "MTLB", 4);
    put<uint64_t>(m, 16, base + raw.size() + wrapped.size());
    put<uint64_t>(m, 24, 88);
    put<uint64_t>(m, 32, 2 * rec);
    put<uint64_t>(m, 72, base);
    put<uint64_t>(m, 80, raw.size() + wrapped.size());
    put<uint32_t>(m, 88, 2);
    for (size_t i = 0; i != 2; ++i) {
        size_t p = 92 + i * rec;
        put<uint32_t>(m, p, rec);
        std::memcpy(m.data() + p + 4, "TYPE", 4);
        put<uint16_t>(m, p + 8, 1);
        m[p + 10] = i;
        std::memcpy(m.data() + p + 11, "MDSZ", 4);
        put<uint16_t>(m, p + 15, 8);
        put<uint64_t>(m, p + 17, i ? wrapped.size() : raw.size());
        std::memcpy(m.data() + p + 25, "OFFT", 4);
        put<uint16_t>(m, p + 29, 24);
        put<uint64_t>(m, p + 47, i ? raw.size() : 0);
        std::memcpy(m.data() + p + 55, "ENDT", 4);
    }
    std::memcpy(m.data() + base - 4, "ENDT", 4);
    m.insert(m.end(), raw.begin(), raw.end());
    m.insert(m.end(), wrapped.begin(), wrapped.end());
    assert(module(m, 0).data() == m.data() + base);
    assert(module(m, 1).data() == m.data() + base + raw.size() + 20);
    assert(module(m, 1).size() == raw.size());
    assert(module(m, 2).empty() && module(m, -1).empty());
    for (size_t size = 0; size < m.size(); ++size)
        assert(module({m.data(), size}, 1).empty());
    for (size_t field : {24, 32, 72, 80, 88, 92, 100, 109, 139, 147}) {
        Vec bad = m;
        put<uint64_t>(bad, field, UINT64_MAX);
        assert(module(bad, 1).empty());
    }
    m[92 + 10] = 1;
    assert(module(m, 1).empty());
    put<uint32_t>(wrapped, 8, 4);
    assert(module(wrapped, 1).empty());
    put<uint32_t>(wrapped, 8, 20);
    put<uint32_t>(wrapped, 12, UINT32_MAX);
    assert(module(wrapped, 1).empty());
}
