// SPDX-License-Identifier: GPL-3.0-or-later
#include "test_fox_audio_sink.h"

static void connect_audio(enum fault f)
{
    int pair[2];
    assert(out.stop == -1);
    fault = f;
    opens = prepares = writes = frames = drops = statuses = 0;
    xrun = false;
    assert(!socketpair(AF_UNIX, SOCK_SEQPACKET | SOCK_CLOEXEC, 0, pair));
    assert(!ya_launch(&out, &pair[0], path) && pair[0] == -1);
    sender = pair[1];
}

static void format(unsigned rate)
{
    struct {struct audio_msg msg; struct audio_format format;} packet;
    assert(recv(sender, &packet, sizeof(packet), MSG_TRUNC) == sizeof(packet));
    assert(packet.msg.type == AUDIO_MSG_FORMAT && packet.msg.size == sizeof(packet.format));
    assert(packet.format.role == AUDIO_ROLE_PLAYBACK && packet.format.format == AUDIO_FORMAT_S16LE);
    assert(packet.format.rate == rate && packet.format.channels == 2 && packet.format.quantum == 256);
    assert(statuses >= 2 && prepares == 1);
}

static void disconnected(void)
{
    char c;
    assert(recv(sender, &c, 1, MSG_TRUNC) == 0);
}

static void finish(void)
{
    close(sender);
    ya_stop(&out);
    ya_stop(&out);
    assert(out.stop == -1);
}

static int send_pcm(unsigned n)
{
    struct {struct audio_msg msg; int16_t data[YA_PACKET*2];} p;
    assert(n <= YA_PACKET);
    p.msg = (struct audio_msg){AUDIO_MSG_PCM, n*4};
    for (unsigned i = 0; i < n; ++i) {p.data[i*2]=i+1; p.data[i*2+1]=-(int)(i+1);}
    return send(sender, &p, sizeof(p.msg)+n*4, MSG_DONTWAIT|MSG_NOSIGNAL);
}

static void input_and_stop(void)
{
    int s[2];
    assert(!socketpair(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0, s));
    struct input input = {.x.maximum=100, .y.maximum=100, .changed=1, .down=1};
    assert(!emit(&input, s[0]));
    struct data_msg h;
    struct InputEvent event;
    assert(!recv_all(s[1], &h, sizeof(h)) && h.type == DATA_MSG_INPUT_EVENT);
    assert(!recv_all(s[1], &event, sizeof(event)) && event.type == INPUT_TYPE_TOUCH);
    volume_sample(&input, KEY_VOLUMEUP, 1);
    volume_sample(&input, KEY_VOLUMEDOWN, 1);
    assert(input.request);
    close(s[0]); close(s[1]);
}

int main(void)
{
    alarm(12);
    int pair[2];
    assert(!socketpair(AF_UNIX, SOCK_SEQPACKET, 0, pair));
    const char *bad[] = {NULL, "", "/dev/snd/pcmC0D0c", "/dev/snd/pcmC0D0", "/dev/snd/pcmC1D02p",
                         "/dev/snd/pcmC32D0p", "/dev/snd/pcmC1D1p/../", "/dev/null"};
    for (unsigned i=0; i<COUNT(bad); ++i) {
        assert(ya_launch(&out, &pair[0], bad[i]) < 0 && pair[0]>=0 && !opens);
        char b;
        assert(recv(pair[1], &b, 1, MSG_DONTWAIT) < 0 && errno == EAGAIN);
    }
    close(pair[0]); close(pair[1]);

    enum fault reject[] = {BAD_NODE, NOT_USB, CAPTURE, WRONG_RATE, BAD_PERIOD,
                           BAD_MASK, SETUP_FAIL, GONE_BEFORE_FORMAT, BUSY};
    for (unsigned i=0; i<COUNT(reject); ++i) {
        connect_audio(reject[i]);
        if (fault == BUSY) {progress(&opens,1); input_and_stop();}
        disconnected(); // no format precedes EOF
        finish();
        assert(!writes && (fault != BUSY || opens == 3));
    }
    printf("output: invalid_paths=%zu rejected_devices=%zu no_false_format=ok\n",COUNT(bad),COUNT(reject));

    enum fault good[] = {PARTIAL, XRUN, FALLBACK, BUSY_ONCE};
    for (unsigned i=0; i<COUNT(good); ++i) {
        connect_audio(good[i]);
        format(fault == FALLBACK ? 44100 : 48000);
        assert(send_pcm(719) > 0);
        progress(&frames,719);
        finish();
        assert(frames == 719 && drops == 1);
        assert(prepares == (fault == XRUN ? 2u : 1u));
        assert(opens == (fault == FALLBACK || fault == BUSY_ONCE ? 2u : 1u));
    }
    puts("output: rate=48000/44100 quantum=256 short_write=ok xrun=ok busy_retry=ok");

    connect_audio(BLOCKED);
    format(48000);
    unsigned n=0;
    while (send_pcm(YA_PACKET)>0) assert(++n<2048);
    assert(errno==EAGAIN);
    progress(&writes,1);
    input_and_stop();
    assert(!frames);
    finish();
    assert(drops == 1);

    connect_audio(UNPLUGGED);
    format(48000);
    assert(send_pcm(42)>0);
    disconnected();
    finish();
    assert(!frames && drops==1);
    connect_audio(OK);
    format(48000);
    assert(send_pcm(73)>0);
    progress(&frames,73);
    close(sender); // producer gone, independently of stop
    progress(&drops, 1);
    ya_stop(&out);
    assert(frames == 73);
    puts("output: full_queue=ok input_stop=ok unplug=ok fresh_session=ok producer_close=ok");

    connect_audio(SLOW);
    format(48000);
    assert(send_pcm(64)>0);
    progress(&writes,1);
    input_and_stop();
    ya_stop(&out);
    assert(!drops); // shutdown did not join the long-running ioctl
    disconnected();
    close(sender);
    progress(&drops, 1);
    assert(!frames);
    puts("output: delayed_ioctl=ok bounded_shutdown=ok");
    return 0;
}
