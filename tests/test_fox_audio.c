// SPDX-License-Identifier: GPL-3.0-or-later
// One process, no hardware or media. Drive the actual REC handshake from an
// in-memory producer fixture, including SCM_RIGHTS slot order and touch input.
// cc -std=gnu11 -Wall -Wextra -Werror -O1 -I/usr/include/libdrm -Ivendor/anland/common tests/test_fox_audio.c vendor/anland/common/socket_utils.c -o out/test_fox_audio
#define main unused_rec_entry
#include "../tools/boot-native/native.c"
#undef main
#include "../tools/boot-native/audio-playback.h"
#include <assert.h>
#include <stdlib.h>

static struct ya_playback audio;
static struct pollfd watch = {-1, 0, 0};
static int peer[CHANNELS];
static struct client cl;
static int16_t counter[2 * (YA_PACKET + 1)];

static void connect_slots(void)
{
    struct panel p = {.hz = 60};
    int pair[2], count;
    assert(socketpair(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0, pair) == 0);
    cl = (struct client){.index = MAP_FAILED};
    for (int i = 0; i < CHANNELS; i++) cl.fd[i] = cl.peer[i] = -1;
    for (int i = 0; i < SLOTS; i++) assert((p.dma[i] = eventfd(0, EFD_CLOEXEC)) >= 0);
    struct ctrl_msg ctrl = {CTRL_MSG_PRODUCER_HELLO, 0};
    assert(!send_all(pair[0], &ctrl, sizeof(ctrl)));
    ctrl.type = CTRL_MSG_PICKUP_FDS;
    assert(!send_all(pair[0], &ctrl, sizeof(ctrl)));
    assert(!accept_producer(&cl, &p, pair[1]));
    struct screen_info screen;
    assert(!recv_all(pair[0], &ctrl, sizeof(ctrl)) && ctrl.type == CTRL_MSG_SCREEN_INFO);
    assert(!recv_all(pair[0], &screen, sizeof(screen)) && screen.width == WIDTH);
    assert(recv_fds(pair[0], &ctrl, sizeof(ctrl), peer, CHANNELS, &count) == sizeof(ctrl));
    assert(count == 5 && AUDIO == 4 && ctrl.type == CTRL_MSG_FDS_READY);
    close(pair[0]);
    close(pair[1]);
    struct data_msg data;
    struct buf_info buffers[SLOTS];
    int images[SLOTS];
    assert(recv_fds(peer[DATA], &data, sizeof(data), images, SLOTS, &count) == sizeof(data));
    assert(data.type == DATA_MSG_BUFS_READY && count == SLOTS);
    assert(!recv_all(peer[DATA], buffers, sizeof(buffers)));
    for (int i = 0; i < SLOTS; i++) { close(images[i]); close(p.dma[i]); }
    eventfd_t val;
    assert(!eventfd_read(peer[READY], &val) && val == 1);
    // With no output attached there must be no speculative audio negotiation.
    char byte;
    assert(recv(peer[AUDIO], &byte, 1, MSG_DONTWAIT) < 0 && errno == EAGAIN);
}

static void close_slots(void)
{
    ya_cancel(&audio, &watch);
    release(&cl);
    for (int i = 0; i < CHANNELS; ++i) close_fd(&peer[i]);
}

static void dispatch(int expected)
{
    assert(poll(&watch, 1, 0) == 1);
    assert(ya_dispatch(&audio, &watch) == expected && !watch.revents);
}

static void negotiated(unsigned rate)
{
    dispatch(0);
    assert(audio.announced && watch.events == POLLIN);
    struct { struct audio_msg h; struct audio_format fmt; } response;
    assert(recv(peer[AUDIO], &response, sizeof(response), MSG_DONTWAIT | MSG_TRUNC) == sizeof(response));
    assert(response.h.type == AUDIO_MSG_FORMAT && response.h.size == sizeof(response.fmt));
    assert(response.fmt.rate == rate && response.fmt.channels == 2 && response.fmt.quantum == 240);
    assert(response.fmt.role == AUDIO_ROLE_PLAYBACK && response.fmt.format == AUDIO_FORMAT_S16LE);
    assert(poll(&watch, 1, 0) == 0);
}

static ssize_t pcm(unsigned first, unsigned frames)
{
    assert(frames <= YA_PACKET + 1);
    for (unsigned i = 0; i < frames; ++i) {
        counter[2*i] = first + i;
        counter[2*i+1] = -(int)(first + i);
    }
    struct audio_msg h = {AUDIO_MSG_PCM, frames * 4};
    struct iovec parts[] = {{&h, sizeof(h)}, {counter, h.size}};
    struct msghdr msg = {.msg_iov = parts, .msg_iovlen = 2};
    return sendmsg(peer[AUDIO], &msg, MSG_DONTWAIT | MSG_NOSIGNAL);
}

static void consume(unsigned first, unsigned frames)
{
    const int16_t *p;
    while (frames) {
        unsigned span = ya_peek(&audio, &p);
        assert(span && p && ya_advance(&audio, &watch, span + 1) < 0);
        unsigned count = span < frames ? span : frames;
        for (unsigned i = 0; i < count; ++i) {
            assert(p[2*i] == (int)(first+i));
            assert(p[2*i+1] == -(int)(first+i));
        }
        assert(!ya_advance(&audio, &watch, count));
        first += count;
        frames -= count;
    }
}

// Native touch and stop run in the same turn with no waiting on PCM.
static void input_and_stop(void)
{
    struct input input = {.x.maximum = 100, .y.maximum = 100, .changed = 1, .down = 1};
    assert(!emit(&input, cl.fd[DATA]));
    struct data_msg hdr;
    struct InputEvent event;
    assert(!recv_all(peer[DATA], &hdr, sizeof(hdr)) && hdr.type == DATA_MSG_INPUT_EVENT);
    assert(!recv_all(peer[DATA], &event, sizeof(event)));
    assert(event.type == INPUT_TYPE_TOUCH && event.touch.action == INPUT_ACTION_DOWN);
    volume_sample(&input, KEY_VOLUMEUP, 1);
    volume_sample(&input, KEY_VOLUMEDOWN, 1);
    assert(input.request);
}

static void bad_packets(void)
{
    uint32_t wrong[][3] = {
        {AUDIO_MSG_PCM, 4, 0}, {AUDIO_MSG_FORMAT, 4, 0}, {AUDIO_MSG_PCM, 0, 0},
        {AUDIO_MSG_PCM, 2, 0}, {AUDIO_MSG_PCM, 8, 0}, {AUDIO_MSG_PCM, UINT32_MAX, 0}
    };
    const size_t lengths[] = {3, 12, 8, 10, 12, 12};
    for (unsigned i = 0; i < COUNT(wrong); ++i) {
        assert(send(peer[AUDIO], wrong[i], lengths[i], MSG_DONTWAIT) == (ssize_t)lengths[i]);
        dispatch(0);
    }
    assert(pcm(1, YA_PACKET + 1) > 0);
    dispatch(0);
    int fds[2];
    assert(!pipe2(fds, O_NONBLOCK | O_CLOEXEC));
    assert(!send_fds(peer[AUDIO], wrong[0], sizeof(wrong[0]), fds + 1, 1));
    close(fds[1]);
    dispatch(0);
    char byte;
    assert(read(fds[0], &byte, 1) == 0); // no leaked writer
    close(fds[0]);
    assert(audio.rejected == COUNT(wrong) + 2 && !audio.queued);
}

static void backpressure(void)
{
    connect_slots();
    int orig = cl.fd[AUDIO];
    assert(ya_start(&audio, &watch, &cl.fd[DATA], 48000, 240) < 0);
    assert(ya_start(&audio, &watch, &cl.fd[AUDIO], 1234, 240) < 0);
    assert(ya_start(&audio, &watch, &cl.fd[AUDIO], 48000, YA_PACKET+1) < 0);
    assert(cl.fd[AUDIO] == orig && watch.fd == -1 && !audio.attached);
    // Force a raced EAGAIN on format send. No implicit retry inside dispatch.
    int limit = 4096;
    assert(!setsockopt(orig, SOL_SOCKET, SO_SNDBUF, &limit, sizeof(limit)));
    char marker = 7;
    unsigned n = 0;
    while (send(orig, &marker, 1, MSG_DONTWAIT) == 1) assert(++n < 1024);
    assert(n && errno == EAGAIN);
    assert(!ya_start(&audio, &watch, &cl.fd[AUDIO], 48000, 240));
    assert(watch.fd == orig && cl.fd[AUDIO] == -1);
    watch.revents = POLLOUT;
    assert(!ya_dispatch(&audio, &watch) && !audio.announced && (watch.events & POLLOUT));
    input_and_stop();
    for (unsigned i = 0; i < n; i++) assert(recv(peer[AUDIO], &marker, 1, MSG_DONTWAIT) == 1);
    negotiated(48000);
    bad_packets();
    assert(pcm(1, 300) > 0 && pcm(301, 240) > 0 && pcm(541, 480) > 0);
    dispatch(0);
    assert(audio.queued == 540); // another datagram pending, yield after two
    consume(1, 24);
    dispatch(0);
    consume(25, 996);
    assert(!audio.queued);
    // The second packet now crosses the end of the ring.
    assert(pcm(1, YA_PACKET) > 0 && pcm(YA_PACKET+1, YA_PACKET) > 0);
    dispatch(0);
    assert(audio.queued == YA_CAPACITY && watch.events == 0);
    n = 0;
    while (pcm(1, 240) > 0) assert(++n < 4096);
    assert(errno == EAGAIN && n && poll(&watch, 1, 0) == 0);
    input_and_stop();
    consume(1, YA_PACKET-1);
    assert(!watch.events);
    consume(YA_PACKET, 1);
    assert(watch.events == POLLIN);
    consume(YA_PACKET+1, YA_PACKET);
    dispatch(0);
    assert(audio.queued > 0 && audio.queued <= YA_BURST * 240);
    ya_cancel(&audio, &watch);
    assert(!audio.attached && !audio.queued && !audio.announced && watch.fd == -1);
    const int16_t *samples;
    assert(!ya_peek(&audio, &samples) && !samples);
    assert(fcntl(orig, F_GETFD) < 0 && errno == EBADF);
    input_and_stop();
    close_slots();
    printf("audio: frames=%d malformed=8 burst=%d backlog_packets=%u input_and_stop=ok\n",
           YA_CAPACITY + 1020, YA_BURST, n);
}

int main(void)
{
    alarm(5);
    backpressure();
    connect_slots();
    assert(!ya_start(&audio, &watch, &cl.fd[AUDIO], 44100, 240));
    negotiated(44100);
    assert(!audio.queued && !audio.rejected);
    assert(pcm(40, 32) > 0);
    dispatch(0);
    consume(40, 32);
    assert(pcm(1, YA_PACKET) > 0 && pcm(1, YA_PACKET) > 0);
    dispatch(0);
    assert(!watch.events && audio.queued == YA_CAPACITY);
    close_fd(&peer[AUDIO]);
    dispatch(-1);
    assert(!audio.queued && watch.fd == -1);
    input_and_stop();
    close_slots();
    connect_slots();
    assert(!ya_start(&audio, &watch, &cl.fd[AUDIO], 48000, 240));
    assert(pcm(1, 2) > 0); // stale pre-format data
    dispatch(-1);
    assert(!audio.attached && !audio.queued);
    close_slots();
    alarm(0);
    puts("audio: five_slot_handshake=ok wrap=ok cancel=ok disconnect=ok reconnect=ok");
    return 0;
}
