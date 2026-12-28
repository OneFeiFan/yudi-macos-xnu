// SPDX-License-Identifier: GPL-2.0-only
// Linux HAL fixture. Only property callbacks and their I/O effects are under
// test here. The actual SDK build checks CoreAudio types and constants.
#include <stddef.h>
typedef float Float32;
typedef UInt32 AudioClassID;
typedef bool Boolean;
typedef const char *CFStringRef;
#define CFEqual(a,b) (!strcmp(a,b))
#define CFSTR(s) (s)
enum { kAudioObjectUnknown=0, kAudioObjectPlugInObject=1, kAudioObjectPropertyElementMain=0, kAudioObjectPropertyScopeInput=67 };
typedef struct { UInt32 mSelector,mScope,mElement; } AudioObjectPropertyAddress;
typedef struct { Float64 min,max; } AudioValueRange;
typedef struct { Float64 rate; } AudioStreamBasicDescription;
typedef struct { AudioStreamBasicDescription format; AudioValueRange range; } AudioStreamRangedDescription;
typedef struct { UInt32 mChannelLabel; } AudioChannelDescription;
typedef struct {
    UInt32 mChannelLayoutTag, mNumberChannelDescriptions;
    AudioChannelDescription mChannelDescriptions[1];
} AudioChannelLayout;
typedef const struct fake_host *AudioServerPlugInHostRef;
struct fake_host {
    OSStatus (*PropertiesChanged)(AudioServerPlugInHostRef,AudioObjectID,UInt32,const AudioObjectPropertyAddress *);
};
static AudioStreamBasicDescription format(void) {return (AudioStreamBasicDescription){kRate};}
#include "hal-controls.inc"

static unsigned notices;
static OSStatus notice(AudioServerPlugInHostRef host, AudioObjectID object, UInt32 count,
                       const AudioObjectPropertyAddress *changed)
{
    assert(host && host->PropertiesChanged==notice);
    if (object==kMute) {
        assert(count==1 && changed[0].mSelector==kAudioBooleanControlPropertyValue);
    } else {
        assert(object==kVolume && count==2 && changed[0].mSelector==kAudioLevelControlPropertyScalarValue);
        assert(changed[1].mSelector==kAudioLevelControlPropertyDecibelValue);
    }
    for (UInt32 i=0;i<count;++i) {
        assert(changed[i].mScope==kAudioObjectPropertyScopeGlobal);
        assert(changed[i].mElement==kAudioObjectPropertyElementMain);
        UInt32 size;
        assert(!dataSize(NULL,object,0,&changed[i],0,NULL,&size) && size==4);
    }
    ++notices;
    return 0;
}

static AudioObjectPropertyAddress property(UInt32 key)
{
    return (AudioObjectPropertyAddress){key,kAudioObjectPropertyScopeGlobal,kAudioObjectPropertyElementMain};
}

static void read_property(AudioObjectID object,UInt32 key,void *out,UInt32 bytes)
{
    AudioObjectPropertyAddress a=property(key);
    UInt32 size;
    assert(hasProperty(NULL,object,0,&a));
    assert(!dataSize(NULL,object,0,&a,0,NULL,&size) && size==bytes);
    assert(!getData(NULL,object,0,&a,0,NULL,bytes,&size,out) && size==bytes);
}

static void check_controls(void)
{
    static const struct fake_host host={notice};
    assert(!initialize(NULL,&host));
    AudioObjectID ids[3];
    read_property(kDevice,kAudioObjectPropertyOwnedObjects,ids,sizeof(ids));
    assert(ids[0]==kStream && ids[1]==kVolume && ids[2]==kMute);
    read_property(kDevice,kAudioDevicePropertyStreams,ids,4);
    assert(ids[0]==kStream);
    read_property(kDevice,kAudioObjectPropertyControlList,ids,8);
    assert(ids[0]==kVolume && ids[1]==kMute);
    AudioObjectPropertyAddress a=property(kAudioObjectPropertyOwnedObjects);
    AudioClassID filter[]={kAudioControlClassID,kAudioVolumeControlClassID};
    UInt32 size;
    assert(!dataSize(NULL,kDevice,0,&a,sizeof(filter),filter,&size) && size==8);
    assert(!getData(NULL,kDevice,0,&a,sizeof(filter),filter,12,&size,ids) && size==8);
    assert(ids[0]==kVolume && ids[1]==kMute);
    a=property(kAudioObjectPropertyControlList);
    a.mScope=kAudioObjectPropertyScopeInput;
    assert(!dataSize(NULL,kDevice,0,&a,0,NULL,&size) && !size);
    for (unsigned i=0;i<2;++i) {
        UInt32 value;
        read_property(ids[i],kAudioObjectPropertyClass,&value,4);
        assert(value==(i?kAudioMuteControlClassID:kAudioVolumeControlClassID));
        read_property(ids[i],kAudioObjectPropertyOwner,&value,4);
        assert(value==kDevice);
        read_property(ids[i],kAudioControlPropertyScope,&value,4);
        assert(value==kAudioObjectPropertyScopeOutput);
        read_property(ids[i],kAudioControlPropertyElement,&value,4);
        assert(value==kAudioObjectPropertyElementMain);
    }
    AudioValueRange range;
    read_property(kVolume,kAudioLevelControlPropertyDecibelRange,&range,sizeof(range));
    assert(range.min==-96 && !range.max);
    Float32 x=0.5f;
    read_property(kVolume,kAudioLevelControlPropertyConvertScalarToDecibels,&x,4);
    assert(fabsf(x+6.0206f)<0.0001f);
    read_property(kVolume,kAudioLevelControlPropertyConvertDecibelsToScalar,&x,4);
    assert(fabsf(x-0.5f)<0.00001f);
    a=property(kAudioLevelControlPropertyScalarValue);
    x=NAN;
    assert(setData(NULL,kVolume,0,&a,0,NULL,4,&x)==kAudioHardwareIllegalOperationError);
    assert(setData(NULL,kVolume,0,&a,0,NULL,2,&x)==kAudioHardwareBadPropertySizeError);
    assert(getData(NULL,kVolume,0,&a,0,NULL,3,&size,&x)==kAudioHardwareBadPropertySizeError);
    a.mElement=1;
    assert(!hasProperty(NULL,kVolume,0,&a));
    a=property(kAudioBooleanControlPropertyValue);
    UInt32 mute=2;
    assert(setData(NULL,kMute,0,&a,0,NULL,4,&mute)==kAudioHardwareIllegalOperationError);
    assert(!notices);
}

static void set_output(unsigned op,unsigned v)
{
    UInt32 mute=v;
    Float32 level=v*0.5f;
    if (op=='D') level=level ? 20*log10f(level) : -96;
    UInt32 id=op=='M'?kMute:kVolume;
    AudioObjectPropertyAddress key=property(op=='M'?kAudioBooleanControlPropertyValue:
                       op=='D'?kAudioLevelControlPropertyDecibelValue:kAudioLevelControlPropertyScalarValue);
    Boolean allowed=false;
    assert(!isSettable(NULL,id,0,&key,&allowed) && allowed);
    const void *value=op=='M'?(const void *)&mute:(const void *)&level;
    unsigned prev=notices;
    assert(!setData(NULL,id,0,&key,0,NULL,4,value));
    assert(!setData(NULL,id,0,&key,0,NULL,4,value)); // unchanged, suppress duplicate events
    assert(notices==prev+1);
    if (op=='M') {
        read_property(kMute,key.mSelector,&mute,4);
        assert(mute==v);
    } else {
        read_property(kVolume,kAudioLevelControlPropertyScalarValue,&level,4);
        assert(fabsf(level-v*0.5f)<0.00001f);
    }
}
