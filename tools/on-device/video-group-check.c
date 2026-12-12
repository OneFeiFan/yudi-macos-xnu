/* Measure one burst of 4K x420 DMA-BUF allocations on the Android host.
 * No mappings, KGSL submissions, guest commands or sysfs writes.
 * Hold the successful allocations until the end, like a decoder queue.
 */
#include <errno.h>
#include <fcntl.h>
#include <linux/dma-heap.h>
#include <stdio.h>
#include <string.h>
#include <sys/ioctl.h>
#include <time.h>
#include <unistd.h>

enum { VIDEO_BYTES = 27672576, SLOTS = 12 };

static double time_ms(void)
{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return ts.tv_sec * 1000.0 + ts.tv_nsec / 1000000.0;
}

int main(void)
{
    int queue[SLOTS], count = 0, error = 0;
    int heap = open("/dev/yudi-dma16", O_RDONLY | O_CLOEXEC);
    if (heap < 0) {
        perror("open yudi-dma16");
        return 2;
    }
    double start = time_ms();
    for (; count < SLOTS; count++) {
        struct dma_heap_allocation_data req = {
            .len = VIDEO_BYTES, .fd_flags = O_RDWR | O_CLOEXEC
        };
        double before = time_ms();
        if (ioctl(heap, DMA_HEAP_IOCTL_ALLOC, &req) < 0) {
            error = errno;
            printf("slot=%d errno=%d elapsed_ms=%.3f\n", count, error, time_ms() - before);
            break;
        }
        queue[count] = req.fd;
        printf("slot=%d elapsed_ms=%.3f\n", count, time_ms() - before);
    }
    double end = time_ms();
    for (int i = 0; i < count; i++) {
        if (close(queue[i]) < 0 && !error)
            error = errno;
    }
    close(heap);
    printf("slots=%d requested=%d bytes_each=%d allocation_ms=%.3f error=%s\n",
           count, SLOTS, VIDEO_BYTES, end - start, error ? strerror(error) : "none");
    return error ? 1 : 0;
}
