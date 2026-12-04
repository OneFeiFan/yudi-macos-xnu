# SPDX-License-Identifier: GPL-3.0
cmake_minimum_required(VERSION 3.16)
project(macbridge C)
set(ANLAND_DIR "/root/anland" CACHE PATH "Path to the Anland source tree")
include("${ANLAND_DIR}/libdisplay_producer/producer.cmake")
anland_add_producer_target(display_producer STATIC)
add_executable(mac-anland-bridge mac-anland-bridge.c)
target_link_libraries(mac-anland-bridge PRIVATE display_producer m)
