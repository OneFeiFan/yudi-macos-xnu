#ifndef YUDI_BRIDGE_INPUT_H
#define YUDI_BRIDGE_INPUT_H

#include "anland_device.h"
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>

struct bridge_input_payload {
    char *bytes;
    size_t size;
    bool text;
};

static void bridge_input_reset(struct bridge_input_payload *pending)
{
    free(pending->bytes);
    *pending = (struct bridge_input_payload){0};
}

/*
 * The producer keeps partial payload bytes internally across zero-timeout
 * reads. Keep the announced size and type until the whole payload arrives.
 * Polling another input header while a payload is pending ends the session.
 */
static int bridge_input_poll(anland_device *dev, struct bridge_input_payload *pending,
                             anland_device_input_t *event, void (*type_text)(const char *, int))
{
    enum { TEXT_KEY_LIMIT = 1023 };

    for (;;) {
        if (!pending->bytes) {
            const int ready = anland_device_poll_input(dev, event, 0);
            if (ready != 1)
                return ready;

            const bool text = event->type == ANLAND_DEVICE_IN_TEXT_INPUT;
            if (!text && event->type != ANLAND_DEVICE_IN_CLIPBOARD)
                return 1;

            const size_t size = text ? event->text_input.size : event->clipboard.size;
            if (size == 0)
                continue;
            if (size > ANLAND_DEVICE_MAX_PAYLOAD_SIZE) {
                fprintf(stderr, "GPU bridge: invalid input payload size %zu\n", size);
                anland_device_force_fallback(dev);
                return -1;
            }
            pending->bytes = malloc(size);
            if (!pending->bytes) {
                fprintf(stderr, "GPU bridge: unable to allocate input payload\n");
                anland_device_force_fallback(dev);
                return -1;
            }
            pending->size = size;
            pending->text = text;
        }

        const int ready = anland_device_read_input(dev, pending->bytes, pending->size, 0);
        if (ready == 0)
            return 0;
        if (ready == 1 && pending->text) {
            /* Drain the full payload while bounding generated key events. */
            const size_t count = pending->size < TEXT_KEY_LIMIT ? pending->size : TEXT_KEY_LIMIT;
            type_text(pending->bytes, (int)count);
        }
        bridge_input_reset(pending);
        if (ready != 1)
            return ready;
    }
}

#endif
