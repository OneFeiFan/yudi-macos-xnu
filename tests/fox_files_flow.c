// SPDX-License-Identifier: MIT
// Reuse the staged network entry, including its real DHCP range selection.
// The fixture has restricted slirp, no resolver mount and no host NIC.
#define YUDI_FILES_TEST
#define main file_test_network
#include <xnu_net.c>
#undef main

int main(void) {
    char *args[] = {"fixture", "192.168.77.3", "--rec-dns", "--file-flow", NULL};
    return file_test_network(4, args);
}
