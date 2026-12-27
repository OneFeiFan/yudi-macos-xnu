// SPDX-License-Identifier: APSL-2.0
/* Private kernel-to-kernel data, never an ioctl. One serialized batch per
 * guest session. Transfer only the offer, never the VM page pointers. */
#pragma once
#define YUDI_LOAN_GROUPS 256u
#define YUDI_LOAN_PAGE 16384ULL
#define YUDI_LOAN_MAX_SEQ ((1ULL << 60) - 1)
struct yudi_loan_offer {
	unsigned long long seq;
	unsigned long long count;
	unsigned long long pa[YUDI_LOAN_GROUPS];
};

/* Private linux64 call. The host takes a snapshot, never retains this address. */
#define YUDI_LINUX64_LOAN 831
struct yudi_loan_exchange {
	struct yudi_loan_offer offer;
	unsigned long long ack, completed, confirmed;
	unsigned int demand, retry, declined, pressure, halted;
};
