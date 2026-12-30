/* SPDX-License-Identifier: MIT */
/* bv41.c — decode Apple Compression.framework "bv41" chunked LZ4 container.
 *
 * 格式（每块）：
 *   tag[4]       "bv41" 压缩块 / "bv4-" 原样块 / "bv4$" 结束
 *   u32 LE       decodedSize   （解压后字节数）
 *   u32 LE       encodedSize   （后续数据字节数）
 *   encodedSize  字节的 LZ4 block（raw block，非 frame）
 *
 * Apple 的 LZ4 block 允许匹配引用前一块的输出，所以用
 * LZ4_decompress_safe_usingDict，dict 取此前输出的最后 64 KiB。
 *
 * 用法： ./bv41 in.bin out.raw
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>

extern int LZ4_decompress_safe(const char *src, char *dst, int srcSize, int dstCapacity);
extern int LZ4_decompress_safe_usingDict(const char *src, char *dst, int srcSize,
                                         int dstCapacity, const char *dictStart, int dictSize);

#define WINDOW (1 << 16)

static uint32_t rd32(const unsigned char *p) {
  return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

int main(int argc, char **argv) {
  if (argc < 3) { fprintf(stderr, "usage: %s in.bv41 out.raw\n", argv[0]); return 2; }

  FILE *fi = fopen(argv[1], "rb");
  if (!fi) { perror("open in"); return 1; }
  FILE *fo = fopen(argv[2], "wb");
  if (!fo) { perror("open out"); return 1; }


  static char input_buffer[1 << 20], output_buffer[1 << 20];
  if (setvbuf(fi, input_buffer, _IOFBF, sizeof(input_buffer)) != 0 ||
      setvbuf(fo, output_buffer, _IOFBF, sizeof(output_buffer)) != 0) {
    fprintf(stderr, "cannot set buffered layer I/O\n");
    return 1;
  }
  unsigned char hdr[12];
  unsigned char *src = malloc(64u << 20);
  unsigned char *dst = malloc(64u << 20);
  size_t srcCap = 64u << 20, dstCap = 64u << 20;
  unsigned char window[WINDOW];
  int winlen = 0;
  uint64_t totalOut = 0, totalIn = 0;
  int block = 0;

  while (1) {
    size_t n = fread(hdr, 1, 4, fi);
    if (n == 0) break;                     /* 正常 EOF */
    if (n != 4) { fprintf(stderr, "truncated tag at block %d\n", block); return 1; }
    if (memcmp(hdr, "bv4$", 4) == 0) { fprintf(stderr, "end tag bv4$\n"); break; }

    if (memcmp(hdr, "bv4-", 4) == 0) {
      /* 原样块：只有 decodedSize，没有 encodedSize */
      if (fread(hdr + 4, 1, 4, fi) != 4) { fprintf(stderr, "short header at block %d\n", block); return 1; }
      uint32_t dec = rd32(hdr + 4);
      if (dec > srcCap) { srcCap = dec; src = realloc(src, srcCap); }
      if (fread(src, 1, dec, fi) != dec) { fprintf(stderr, "short payload at block %d\n", block); return 1; }
      fwrite(src, 1, dec, fo);
      totalOut += dec; totalIn += dec + 8;
      if (dec >= WINDOW) { memcpy(window, src + dec - WINDOW, WINDOW); winlen = WINDOW; }
      else {
        int keep = winlen + (int)dec;
        if (keep > WINDOW) { int drop = keep - WINDOW; memmove(window, window + drop, winlen - drop); winlen -= drop; }
        memcpy(window + winlen, src, dec); winlen += (int)dec;
      }
      block++;
      continue;
    }

    if (fread(hdr + 4, 1, 8, fi) != 8) { fprintf(stderr, "short header at block %d\n", block); return 1; }

    uint32_t dec = rd32(hdr + 4);
    uint32_t enc = rd32(hdr + 8);

    if (enc > srcCap) { srcCap = enc; src = realloc(src, srcCap); }
    if (dec > dstCap) { dstCap = dec; dst = realloc(dst, dstCap); }

    if (fread(src, 1, enc, fi) != enc) { fprintf(stderr, "short payload at block %d\n", block); return 1; }

    int produced = 0;
    if (memcmp(hdr, "bv41", 4) == 0) {
      if (winlen > 0)
        produced = LZ4_decompress_safe_usingDict((const char *)src, (char *)dst,
                                                 (int)enc, (int)dec,
                                                 (const char *)window, winlen);
      else
        produced = LZ4_decompress_safe((const char *)src, (char *)dst, (int)enc, (int)dec);
      if (produced < 0) { fprintf(stderr, "LZ4 fail at block %d (enc=%u dec=%u)\n", block, enc, dec); return 1; }
    } else {
      fprintf(stderr, "unknown tag %.4s at block %d\n", hdr, block);
      return 1;
    }

    if ((uint32_t)produced != dec) {
      fprintf(stderr, "block %d produced %d, header said %u\n", block, produced, dec);
      return 1;
    }
    fwrite(dst, 1, dec, fo);
    totalOut += dec;
    totalIn += enc + 12;

    /* 更新 64 KiB 字典窗口 */
    if (dec >= WINDOW) {
      memcpy(window, dst + dec - WINDOW, WINDOW);
      winlen = WINDOW;
    } else {
      int keep = winlen + (int)dec;
      if (keep > WINDOW) {
        int drop = keep - WINDOW;
        memmove(window, window + drop, winlen - drop);
        winlen -= drop;
      }
      memcpy(window + winlen, dst, dec);
      winlen += (int)dec;
    }
    block++;
  }

  fclose(fi); fclose(fo);
  fprintf(stderr, "blocks=%d  in=%llu  out=%llu\n", block,
          (unsigned long long)totalIn, (unsigned long long)totalOut);
  return 0;
}
