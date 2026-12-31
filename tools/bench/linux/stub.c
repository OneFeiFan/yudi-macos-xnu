// SPDX-License-Identifier: GPL-2.0-only
// The bench has no panel: the display modules' entries, refusing.
#include <linux/module.h>
int yudi_scanout_hold(int fd, unsigned long len, void **handle, u64 *groups) { return -ENODEV; }
void yudi_scanout_put(void *handle) {}
int yudi_scanout_publish(void *handle, unsigned long pixel_bytes, u32 expected) { return -ENODEV; }
int yudi_import_guest_groups(struct module *owner, u64 base, u64 length, const void *a, const void *b, const void *c) { return -ENODEV; }
EXPORT_SYMBOL(yudi_scanout_hold); EXPORT_SYMBOL(yudi_scanout_put); EXPORT_SYMBOL(yudi_scanout_publish); EXPORT_SYMBOL(yudi_import_guest_groups);
int yudi_export_guest_loan(struct module *owner, u64 base, u64 length, const void *a, const void *b, const void *c) { return -ENODEV; }
bool yudi_older_borrower(const u64 *a, unsigned int n) { return false; }
EXPORT_SYMBOL(yudi_export_guest_loan); EXPORT_SYMBOL(yudi_older_borrower);
MODULE_LICENSE("GPL");
