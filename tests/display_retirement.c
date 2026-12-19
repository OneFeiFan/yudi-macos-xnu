// SPDX-License-Identifier: GPL-3.0
// Exercise the actual terminal-fence path without submitting work to a GPU.
#include <assert.h>
#include <sys/ioctl.h>
#include <unistd.h>
static int sync_info(int fd, unsigned long req, void *arg);
static int wait_tick(unsigned usec);
#define ioctl sync_info
#define usleep wait_tick
#include "display_gpu.c"

static struct gpu_display gpu;
static VkResult initial, terminal;
static int sync_value, delay, ticks, waits;
static bool missing, hot;

VKAPI_ATTR VkResult VKAPI_CALL vkWaitForFences(VkDevice dev, uint32_t count,
    const VkFence *fences, VkBool32 all, uint64_t timeout)
{
    assert(gpu.pending && count == 1 && all && fences == &gpu.finished);
    assert(timeout == UINT64_C(2000000000) && ++waits == 1);
    return initial;
}
VKAPI_ATTR VkResult VKAPI_CALL vkGetFenceStatus(VkDevice dev, VkFence fence)
{
    assert(gpu.pending && ticks > 0);
    return ticks < 2 ? VK_NOT_READY : terminal;
}
static int sync_info(int fd, unsigned long req, void *arg)
{
    assert(fd == 19 && req == SYNC_IOC_FILE_INFO && gpu.pending && !hot);
    struct sync_file_info *info = arg;
    if (missing && ticks == 0)
        return -1;
    info->num_fences = 1;
    info->status = ticks >= delay ? sync_value : 0;
    return 0;
}
static int wait_tick(unsigned usec)
{
    assert(gpu.pending && usec > 0 && ++ticks < 10);
    return 0;
}
static void exercise(VkResult first, VkResult last, int status, int lag, bool expect)
{
    initial = first;
    terminal = last;
    sync_value = status;
    delay = lag;
    ticks = waits = 0;
    gpu.pending = true;
    assert(gpu_display_finish_flip(&gpu, 19, !hot) == expect);
    assert(!gpu.pending && ticks >= lag && waits == 1);
    if (first == VK_TIMEOUT)
        assert(ticks >= 2);
}
int main(void)
{
    exercise(VK_SUCCESS, VK_SUCCESS, 1, 0, true);
    hot = true;
    exercise(VK_SUCCESS, VK_SUCCESS, 1, 0, true); // no sync_file ioctl
    hot = false;
    exercise(VK_TIMEOUT, VK_SUCCESS, 1, 0, false);
    exercise(VK_TIMEOUT, VK_ERROR_DEVICE_LOST, -5, 5, false);
    exercise(VK_ERROR_DEVICE_LOST, VK_ERROR_DEVICE_LOST, 1, 3, false);
    exercise(VK_SUCCESS, VK_SUCCESS, -5, 1, false);
    missing = true;
    exercise(VK_SUCCESS, VK_SUCCESS, 1, 2, true);
    return 0;
}
