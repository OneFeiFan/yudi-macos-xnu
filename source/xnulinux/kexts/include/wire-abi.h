// SPDX-License-Identifier: BSD-2-Clause-Patent
// Bytes between a driver of macOS and a program of REC that has the hardware.
// Bluetooth: whole H4 packets of the running controller, yudi-bt at the other
// end. USB: the frames of XnuUsb, for xnu-usb.
#pragma once
#define YUDI_LINUX64_WIRE 834
#define WIRE_ABI 0x32524957U /* WIR2 */
enum { WIRE_BLUETOOTH, WIRE_USB, WIRES };
enum {
    WIRE_STATUS = 1,    // done: bytes that wait to be received
    WIRE_RECEIVE,
    WIRE_SEND,          // all of it or nothing
    WIRE_SEND_SOME,     // what there is room for
};
struct wire_call {
    __UINT32_TYPE__ abi, op;
    void *data;
    __UINT32_TYPE__ size;       // of data
    __UINT32_TYPE__ done;
    __UINT32_TYPE__ session;    // another one each time REC's end opens, 0: nobody is there
    __UINT8_TYPE__ address[6];  // Bluetooth: as it is written, most significant first
    __UINT8_TYPE__ wire;
    __UINT8_TYPE__ reserved;
};
