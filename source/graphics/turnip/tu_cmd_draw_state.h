/* SPDX-License-Identifier: MIT */
#ifndef TU_CMD_DRAW_STATE_H
#define TU_CMD_DRAW_STATE_H

#include "tu_cs.h"

struct tu_cmd_buffer;

/* These helpers may append to cmd->draw_cs. Complete state allocation before
 * opening a parent packet that references it. */
VkResult
tu_cmd_begin_draw_state(struct tu_cmd_buffer *cmd, unsigned capacity,
                        struct tu_cs *state, bool *private_state);

struct tu_draw_state
tu_cmd_end_draw_state(struct tu_cmd_buffer *cmd, struct tu_cs *state,
                      bool private_state);

struct tu_draw_state
tu_cmd_draw_state(struct tu_cmd_buffer *cmd, struct tu_cs *state,
                  unsigned size);

#endif
