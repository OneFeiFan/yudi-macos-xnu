// SPDX-License-Identifier: MIT
void *memcpy(void *d, const void *s, unsigned long n) { for (unsigned long i = 0; i < n; i++) ((volatile char *)d)[i] = ((const char *)s)[i]; return d; }
void *memmove(void *d, const void *s, unsigned long n) { if (d <= s) return memcpy(d, s, n); while (n--) ((volatile char *)d)[n] = ((const char *)s)[n]; return d; }
void bzero(void *d, unsigned long n) { for (unsigned long i = 0; i < n; i++) ((volatile char *)d)[i] = 0; }
void *memset(void *d, int v, unsigned long n) { for (unsigned long i = 0; i < n; i++) ((volatile char *)d)[i] = v; return d; }
unsigned long strlen(const char *s) { unsigned long n = 0; while (s[n]) n++; return n; }
