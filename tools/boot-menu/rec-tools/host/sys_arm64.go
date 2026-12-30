// SPDX-License-Identifier: MIT
package main

// Calls that Go's frozen syscall package does not wrap.
const (
	sysNameToHandle, sysOpenByHandle = 264, 265
	sysFstatat, sysUnlinkat          = 79, 35
	sysUtimensat, sysSymlinkat       = 88, 36
)
