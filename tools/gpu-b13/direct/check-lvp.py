#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Offline only. Render the same AIR pass on a CPU ICD with imported host memory.

Keep all emulation out of the KGSL executable. Reuse pipeline construction,
command recording, stride, submission, fence and destruction in xr_pass.cc.
"""
from pathlib import Path
import re
import sys


def generate(dest):
    src = Path(__file__).with_name('xr_pass.cc').read_text()

    def part(first, end, code):
        nonlocal src
        if src.count(first) != 1 or src.count(end) != 1:
            raise ValueError(f"ambiguous fixture substitution {first!r} to {end!r}")
        i = src.index(first)
        j = src.index(end, i)
        src = src[:i] + code + src[j:]

    part('#include "tu_device.h"', '#include <cstdio>', '''#include <vulkan/vulkan.h>
#include <cstring>
#include <sys/mman.h>
''')
    part('    const vk_device_dispatch_table *d{};', '    VkBuffer vb{}', '')
    src = src.replace('    void *mapped{};', '''    void *mapped{};
    void *host = MAP_FAILED;
    size_t length = 0;
''')
    part('        auto *p = tu_physical_device_from_handle', '        vk_common_GetPhysicalDeviceMemoryProperties', '''        VkPhysicalDeviceProperties props_cpu{};
        vkGetPhysicalDeviceProperties(gpu, &props_cpu);
        if (props_cpu.deviceType != VK_PHYSICAL_DEVICE_TYPE_CPU) return false;
        fprintf(stderr, "offline software oracle %s\\n", props_cpu.deviceName);
''')
    part('        const char *extensions[]', '        dc.pNext = &rendering;', '''        const char *ext = VK_EXT_EXTERNAL_MEMORY_HOST_EXTENSION_NAME;
        dc.enabledExtensionCount = 1;
        dc.ppEnabledExtensionNames = &ext;
''')
    part('        d = &tu_device_from_handle', '        d->GetDeviceQueue', '')
    part('        VkMemoryFdPropertiesKHR info', '        CHECK(d->BindBufferMemory(device, plane', '''        backing.length = st.st_size;
        backing.host = mmap(nullptr, backing.length, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
        if (backing.host == MAP_FAILED) return false;
        auto query = reinterpret_cast<PFN_vkGetMemoryHostPointerPropertiesEXT>(
            vkGetDeviceProcAddr(device, "vkGetMemoryHostPointerPropertiesEXT"));
        if (!query) return false;
        VkMemoryHostPointerPropertiesEXT info{VK_STRUCTURE_TYPE_MEMORY_HOST_POINTER_PROPERTIES_EXT};
        CHECK(query(device, type, backing.host, &info));
        unsigned bits = info.memoryTypeBits & req.memoryTypeBits;
        if (!bits) return false;
        VkImportMemoryHostPointerInfoEXT im{VK_STRUCTURE_TYPE_IMPORT_MEMORY_HOST_POINTER_INFO_EXT};
        im.handleType = type;
        im.pHostPointer = backing.host;
        VkMemoryAllocateInfo ai{VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO};
        ai.pNext = &im;
        ai.allocationSize = backing.length;
        ai.memoryTypeIndex = __builtin_ctz(bits);
        CHECK(vkAllocateMemory(device, &ai, nullptr, &backing.memory));
''')
    src = src.replace('VK_EXTERNAL_MEMORY_HANDLE_TYPE_DMA_BUF_BIT_EXT',
                      'VK_EXTERNAL_MEMORY_HANDLE_TYPE_HOST_ALLOCATION_BIT_EXT')
    src = src.replace('if (a.memory) d->FreeMemory(device, a.memory, nullptr);',
                      'if (a.memory) d->FreeMemory(device, a.memory, nullptr);\n'
                      '        if (a.host != MAP_FAILED) munmap(a.host, a.length);')
    # The CPU model has a single queue family with no external GPU owner.
    src = re.sub(r'        (?:if \(external >= 0\) )?transfer_ownership\(cmd, [^;]+;', '', src)
    src = src.replace('r->d->DestroyShaderModule', 'vkDestroyShaderModule')
    src = re.sub(r'\b(?:tu_|vk_common_|d->)([A-Z]\w*)(?:<A7XX>)?\(', r'vk\1(', src)
    if 'tu_Cmd' in src or 'vk_common_' in src or 'd->' in src:
        raise ValueError("unhandled Mesa entry point")
    # Count retired work at the actual queue boundary, independently of
    # the number of client encoders or command-buffer completion messages.
    fence = "        CHECK(vkResetFences(device, 1, &retired));"
    if src.count(fence) != 1 or src.count("vkQueueSubmit2(") != 1:
        raise ValueError("review the model queue counters")
    src = src.replace(fence, fence + r"""
#if defined(YUDI_TU_SERVER) && defined(XR_CPU_AIR)
        fprintf(stderr, "model queue retired uploads=%u\n", uploads);
#endif""")
    dest.write_text(src)


if __name__ == "__main__":
    generate(Path(sys.argv[1]))
