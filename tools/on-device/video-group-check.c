/* Measure one burst of 4K x420 DMA-BUF allocations on the Android host.
 * No mappings, KGSL submissions, guest commands or sysfs writes.
 * Hold the successful allocations until the end, like a decoder queue.
 * --system checks three simultaneous B13 buffers without opening DMA16.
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

int main(int argc, char **argv)
{
    int queue[SLOTS], count = 0, error = 0;
    int direct = argc == 2 && !strcmp(argv[1], "--system");
    if (argc != 1 && !direct) {
        fprintf(stderr, "usage: %s [--system]\n", argv[0]);
        return 2;
    }
    const char *path = direct ? "/dev/dma_heap/system" : "/dev/yudi-dma16";
    const int slots = direct ? 3 : SLOTS;
    int heap = open(path, O_RDONLY | O_CLOEXEC);
    if (heap < 0) {
        perror(path);
        return 2;
    }
    if (direct) printf("heap=%s\n", path);
    double start = time_ms();
    for (; count < slots; count++) {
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
    if (close(heap) < 0 && !error)
        error = errno;
    printf("slots=%d requested=%d bytes_each=%d allocation_ms=%.3f error=%s\n",
           count, slots, VIDEO_BYTES, end - start, error ? strerror(error) : "none");
    return error ? 1 : 0;
}
