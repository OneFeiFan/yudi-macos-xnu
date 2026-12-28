// SPDX-License-Identifier: APSL-2.0
// Included after the repository FKI memory fixture, before its ordinary main.
static void trial(uint64_t mib, int lower, int breach, int expect)
{
    reset((mib + 4352)*M);
    if (lower)
        addresses[6] = 1024*M; /* Lowest physical block is the last small tail. */
    if (breach) {
        pressure_at = 7;
        pressure = 256*M + 4096;
    }
    int rc = yudi_ram_alloc(&ram, BOOT, 3072*M, (mib-64)*M, GUARD);
    printf("goal=%llu low=%d breach=%d rc=%d held=%llu\n",
           (unsigned long long)mib, lower, breach, rc, (unsigned long long)(ram.owned/M));
    assert(rc == expect);
    if (rc) {
        assert(!ram.nr && !ram.owned && issued == released);
    } else {
        assert(ram.owned == mib*M && free_bytes >= GUARD);
        check_layout();
    }
    finish(); /* All handles must be released exactly once. */
}

int main(void)
{
    trial(3136, 0, 0, -EINVAL); /* Floor includes every byte of the bootstrap. */
    trial(3200, 0, 0, 0);
    trial(3200, 1, 0, -ERANGE);
    trial(3264, 0, 0, 0);
    trial(3264, 1, 0, -ERANGE);
    trial(3328, 1, 0, 0);
    trial(3328, 0, 1, -ENOMEM);
    trial(4096, 0, 0, 0);
    trial(4352, 0, 0, 0);
    return 0;
}
