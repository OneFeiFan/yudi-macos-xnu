// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once

// Two different polynomials cover every source byte. A digest diagnoses
// a rejected copy only. It can never substitute for full byte comparison.
struct ScanoutWitness {
    uint32_t ieee, castagnoli;
#if !defined(__ARM_FEATURE_CRC32)
    // Host tests and targets without the optional CRC instructions.
    template <uint32_t Poly> static inline uint32_t crc(uint32_t c, uint64_t x)
    {
        struct Table {
            uint32_t data[256]{};
            constexpr Table() {
                for (uint32_t i = 0; i != 256; ++i) {
                    uint32_t t = i;
                    for (unsigned k = 0; k != 8; ++k)
                        t = (t >> 1) ^ ((0u - (t & 1)) & Poly);
                    data[i] = t;
                }
            }
        };
        static constexpr Table table{};
        for (unsigned k = 0; k != 8; ++k, x >>= 8)
            c = (c >> 8) ^ table.data[(c ^ x) & 255];
        return c;
    }
#endif
    inline void add(uint64_t x)
    {
#if defined(__ARM_FEATURE_CRC32)
        ieee = __builtin_arm_crc32d(ieee, x);
        castagnoli = __builtin_arm_crc32cd(castagnoli, x);
#else
        ieee = crc<0xedb88320u>(ieee, x);
        castagnoli = crc<0x82f63b78u>(castagnoli, x);
#endif
    }
    uint64_t value() const { return (uint64_t(ieee) << 32) | castagnoli; }
};

// The IOSurface is mutable. Make the very same word feed the checksum,
// comparison and store, rather than checking src then copying a new load.
// BGRA rows are multiples of 4. An odd last pixel is zero-extended.
static inline uint64_t scanoutWord(const uint8_t *p, bool single)
{
    uint64_t word = 0;
    if (single)
        __builtin_memcpy(&word, p, 4);
    else
        __builtin_memcpy(&word, p, 8);
    asm volatile("" : "+r"(word));
    return word;
}

// Use 64 bytes of registers in the main loop. Dirty runs are cleaned once
// and the caller drains cache maintenance before validating the candidate.
template <typename Clean>
static uint64_t updateScanoutBytes(uint8_t *dst, const uint8_t *src, uint64_t row, uint64_t pitch,
                                  uint64_t height, bool reuse, ScanoutWitness &first, Clean clean)
{
    struct Line { uint64_t a, b, c, d, e, f, g, h; };
    uint64_t written = 0, begin = 0;
    if (row != pitch)
        reuse = false;
    for (uint64_t y = 0; y < height; ++y) {
        uint64_t offset = 0;
        for (; offset + sizeof(Line) <= row; offset += sizeof(Line)) {
            const uint64_t pos = y * row + offset;
            const uint8_t *p = src + y * pitch + offset;
            Line x;
            __builtin_memcpy(&x, p, sizeof(x));
            asm volatile("" : "+r"(x.a), "+r"(x.b), "+r"(x.c), "+r"(x.d),
                             "+r"(x.e), "+r"(x.f), "+r"(x.g), "+r"(x.h));
            first.add(x.a); first.add(x.b); first.add(x.c); first.add(x.d);
            first.add(x.e); first.add(x.f); first.add(x.g); first.add(x.h);
            if (reuse) {
                Line old;
                __builtin_memcpy(&old, dst + pos, sizeof(old));
                if (!((x.a ^ old.a) | (x.b ^ old.b) | (x.c ^ old.c) | (x.d ^ old.d) |
                      (x.e ^ old.e) | (x.f ^ old.f) | (x.g ^ old.g) | (x.h ^ old.h))) {
                    if (begin < pos)
                        clean(dst + begin, pos - begin);
                    begin = pos + sizeof(Line);
                    continue;
                }
            }
            __builtin_memcpy(dst + pos, &x, sizeof(x));
            written += sizeof(x);
        }
        // At most 60 tail bytes, with no reads into padding.
        for (; offset < row; offset += 8) {
            const bool single = row - offset == 4;
            const auto word = scanoutWord(src + y * pitch + offset, single);
            first.add(word);
            const uint64_t pos = y * row + offset;
            auto *out = dst + pos;
            if (reuse && scanoutWord(out, single) == word) {
                if (begin < pos)
                    clean(dst + begin, pos - begin);
                begin = pos + (single ? 4 : 8);
                continue;
            }
            if (single)
                __builtin_memcpy(out, &word, 4);
            else
                __builtin_memcpy(out, &word, 8);
            written += single ? 4 : 8;
        }
    }
    if (begin < row * height)
        clean(dst + begin, row * height - begin);
    return written;
}

struct ScanoutMismatch {
    ScanoutWitness source, slot;
    uint64_t x, y;
    uint32_t channel, sourcePixel, slotPixel;
    bool found;
};

// Cold path only. Take both full-channel witnesses and the first differing
// pixel from a single diagnostic walk, never from a presumed "old" reread.
static inline ScanoutMismatch scanoutMismatch(const uint8_t *dst, const uint8_t *src,
                                             uint64_t row, uint64_t pitch, uint64_t height)
{
    ScanoutMismatch diff = {};
    for (uint64_t y = 0; y < height; ++y) {
        for (uint64_t off = 0; off < row; off += 8) {
            const auto source = scanoutWord(src + y * pitch + off, row - off == 4);
            const auto slot = scanoutWord(dst + y * row + off, row - off == 4);
            diff.source.add(source);
            diff.slot.add(slot);
            if (!diff.found && source != slot) {
                const unsigned byte = __builtin_ctzll(source ^ slot) / 8;
                const unsigned shift = byte < 4 ? 0 : 32;
                diff.x = off / 4 + byte / 4;
                diff.y = y;
                diff.channel = byte % 4;
                diff.sourcePixel = uint32_t(source >> shift);
                diff.slotPixel = uint32_t(slot >> shift);
                diff.found = true;
            }
        }
    }
    return diff;
}

// Compare every visible byte, including alpha. Packed output slots never
// include source padding. Equality here is necessary even on a reused slot.
static inline bool scanoutBytesEqual(const uint8_t *dst, const uint8_t *src,
                                     uint64_t row, uint64_t pitch, uint64_t height)
{
    if (row == pitch)
        return !memcmp(dst, src, row * height);
    for (uint64_t y = 0; y < height; ++y)
        if (memcmp(dst + y * row, src + y * pitch, row))
            return false;
    return true;
}
