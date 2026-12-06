// SPDX-License-Identifier: GPL-2.0-or-later
#include <dispatch/dispatch.h>
#include <os/log.h>

static os_log_t gpu_log;
static dispatch_once_t gpu_log_once;

static void create_gpu_log(void *context)
{
    (void)context;
    gpu_log = os_log_create("org.yudi.m2v", "gpu-recovery");
}

__attribute__((visibility("hidden"))) void yudi_m2v_os_log(const char *message)
{
    dispatch_once_f(&gpu_log_once, NULL, create_gpu_log);
    os_log_with_type(gpu_log, OS_LOG_TYPE_DEFAULT, "%{public}s", message);
}
