// SPDX-License-Identifier: MIT
// Appended to the existing synthetic IOService and supply fixture by
// test_fox_storage_day.py. No native devices, disk images or wall clock.
int main()
{
    put("battery/present","1");
    put("usb/online","0");
    put("battery/status","Discharging");
    for (unsigned i=0;i<5;i++) {
        tick=100+15*i;
        rtc=1000000+tick;
        const char *levels[]={"25","15","8","5","3"};
        put("battery/capacity",levels[i]);
        send(sample());
        // The power fields remain usable when no charge_now/full exists.
        assert(!power.battery && !live);
        for (const auto &kv:registry.num)
            printf("  |   \"%s\" = %llu\n",kv.first.c_str(),(unsigned long long)kv.second);
        for (const auto &kv:registry.text)
            printf("  |   \"%s\" = \"%s\"\n",kv.first.c_str(),kv.second.c_str());
        puts("--");
    }
    assert(!registry.num.count("YudiOfficeStatus"));
    return 0;
}
