// SPDX-License-Identifier: MIT
// Compiled after the same virtual IOService, battery and clock fixtures as
// test_fox_power_wake.cpp. Only the supplied temporary directory is visible.
#ifdef OLD_DRIVER
int main()
{
    // Replay the new wire output with the unchanged four-record receiver.
    FILE *fp=fopen("stream","rb");
    assert(fp);
    yp_record rows[5];
    seq=0;
    while (fread(rows,sizeof rows,1,fp)==1) {
        tick=100+15*seq++; rtc=1000000+tick;
        assert(!power.event(&registry,rows[0].type,rows[0].code,rows[0].value));
        for (unsigned i=1;i<5;++i)
            assert(power.event(&registry,rows[i].type,rows[i].code,rows[i].value));
        assert(registry.num.at("YudiPowerUptime")==tick && !registry.num.count("YudiWorkSpace"));
        if (seq==1) assert(registry.num.at("YudiBatteryPercent")==80);
    }
    assert(seq==11 && feof(fp));
    fclose(fp);
}
#else
static struct statvfs counter;
static bool unavailable;
static int ys_statvfs(int fd,struct statvfs *fs)
{
    assert(fcntl(fd,F_GETFL)&O_PATH);
    *fs=counter;
    return unavailable ? -1 : 0;
}

static const char name[]="/data/local/tmp/test-private/work.img";
static void disk_parameter(const char *s)
{
    std::ofstream f("disk-path"); f<<s<<'\n'; assert(f);
}

static void check_disk()
{
    counter.f_frsize=4096;
    counter.f_bfree=300000;
    counter.f_blocks=400000;
    counter.f_bavail=65536;
    for (const char *s:{"","/enterprise/invisible.raw","/data/local/tmp/xnu/mac2.img",
            "/data/local/tmp/../test-private/work.img","/data/local/tmp/alias/work.img",
            "/data/local/tmp/test-private/alias.raw","/data/local/tmp/test-private/directory.raw",
            "/data/local/tmp/test-private/other","/data/local/tmp/test-private/work.img\nignored"}) {
        disk_parameter(s);
        assert(!ys_measure());
    }
    disk_parameter(name);
    assert(ys_measure()==3);
    assert(!rename(name+1,"bound") && !rename("other",name+1));
    assert(!ys_measure());
    assert(!rename(name+1,"other") && !rename("bound",name+1));
    assert(ys_measure()==3);
    auto fs=counter;
    fs.f_bavail=0; assert(ys_level(&fs)==3);
    fs.f_bavail=65537; assert(ys_level(&fs)==2);
    fs.f_bavail=262145; assert(ys_level(&fs)==1);
    fs.f_bavail=~0ull; assert(ys_level(&fs)==0);
    fs=counter; fs.f_frsize=0; assert(!ys_level(&fs));
    fs=counter; fs.f_flag=ST_RDONLY; assert(!ys_level(&fs));
    fs=counter; fs.f_bfree=fs.f_blocks+1; assert(!ys_level(&fs));
}

static void replay(FILE *stream,unsigned index,unsigned blocks,unsigned level)
{
    tick=100+15*index; rtc=tick+1000000;
    counter.f_bavail=blocks;
    unavailable=!level;
    auto s=sample();
    assert(s.space==level);
    yp_record packet[5],old[4];
    ys_encode(packet,++seq,s);
    yp_encode(old,seq,s);
    assert(!memcmp(packet+1,old,sizeof old));
    bridge_keyboard keys{};
    assert(bridge_keyboard_append(&keys,fileno(stream),packet,sizeof packet));
    for (auto e:packet) assert(power.event(&registry,e.type,e.code,e.value));
    assert(registry.num.at("YudiWorkSpace")==tick*4+level);
    for (auto &v:registry.num) printf("  | \"%s\" = %llu\n",v.first.c_str(),(unsigned long long)v.second);
    for (auto &v:registry.text) printf("  | \"%s\" = \"%s\"\n",v.first.c_str(),v.second.c_str());
    puts("--");
}

int main()
{
    check_disk();
    FILE *stream=fopen("stream","wb");
    assert(stream);
    put("battery/status","Discharging"); put("battery/present","1");
    put("usb/online","0"); put("battery/capacity","80");
    seq=16382;
    replay(stream,0,262145,1);
    put("battery/status","Not charging");
    replay(stream,1,262144,2);
    put("battery/capacity","unknown");
    replay(stream,2,65537,2);
    replay(stream,3,65536,3);
    replay(stream,4,262145,1);
    replay(stream,5,0,0);
    replay(stream,6,262145,1);
    replay(stream,7,0,3);  // unknown broke the recovery run
    replay(stream,8,262145,1);
    replay(stream,9,262145,1);
    replay(stream,10,262144,2);
    fclose(stream);

    // Legacy, detached, interrupted and wrong-epoch prefixes never raise space alerts.
    counter.f_bavail=0;
    for (int i=0;i<5;++i) {
        tick+=15; rtc+=15;
        auto s=sample();
        yp_record r[5]; ys_encode(r,++seq,s);
        if (i==0) r[0].code^=1;
        if (i==1) r[0].value--;
        if (i!=2) assert(power.event(&registry,r[0].type,r[0].code,r[0].value));
        if (i==3) assert(!power.event(&registry,1,40,1));
        if (i==4) assert(power.event(&registry,r[2].type,r[2].code,r[2].value));
        for (unsigned j=1;j<5;++j)
            assert(power.event(&registry,r[j].type,r[j].code,r[j].value));
        assert(registry.num.at("YudiWorkSpace")==tick*4);
    }
    tick+=15; rtc+=15;
    assert(!sample(tick,tick,1001).space);
    auto s=sample();
    yp_record r[5]; ys_encode(r,++seq,s);
    rtc+=11;
    for (auto e:r) power.event(&registry,e.type,e.code,e.value);
    assert(!registry.num.count("YudiWorkSpace"));
    tick+=15; rtc=tick+1000000;
    ys_encode(r,++seq,sample());
    for (auto e:r) power.event(&registry,e.type,e.code,e.value);
    assert(registry.num.at("YudiWorkSpace")==tick*4+3);
    tick+=YP_TTL;
    for (unsigned i=0;i<250;i++) power.tick(&registry);
    assert(registry.num.empty() && registry.text.empty());
}
#endif
