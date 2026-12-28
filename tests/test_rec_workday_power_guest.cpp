// SPDX-License-Identifier: MIT
// Appended to the mock IOKit declarations by test_rec_workday_power.py.
int main(int argc,char **argv)
{
    assert(argc==3);
    std::ifstream stream(argv[1],std::ios::binary);
    assert(stream);
    yp_record rec;
    IOService registry;
    YudiPower power;
    unsigned markers=0,missing=0,valid=0;
    while (stream.read(reinterpret_cast<char *>(&rec),sizeof rec)) {
        if (rec.type==YP_TYPE && (rec.code>>14)==0) {
            tick=rec.value;
            rtc=1700000000+tick;
        }
        const auto prev=power.rx.last_boot;
        power.event(&registry,rec.type,rec.code,rec.value);
        if (power.rx.last_boot==prev) continue;
        markers+=registry.num.at("YudiPowerSuspendGap");
        assert(registry.num.at("YudiPowerHostUTC")==rtc);
        assert(registry.num.at("YudiPowerGuestUTC")==rtc);
        if (!live) {
            assert(!power.battery && !registry.num.count("YudiBatteryPercent"));
            ++missing;
            continue;
        }
        assert(live==1 && registry.num.at("YudiBatteryPercent")==40);
        assert(power.battery->now==2000 && power.battery->max==5000);
        assert(!power.battery->charging && !power.battery->external);
        ++valid;
    }
    assert(!stream.gcount() && stream.eof() && live==1 && valid>=2);
    assert(markers==static_cast<unsigned>(std::atoi(argv[2])));
    assert(missing==(!std::string(argv[1]).compare("suspend_during_read") ? 1u : 0u));
    power.clear(&registry);
    assert(!live && registry.num.empty());
    std::printf("guest=%s native_battery=40 missing=%u notices=%u clean_exit=yes\n",
                argv[1],missing,markers);
}
