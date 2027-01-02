// SPDX-License-Identifier: APSL-2.0
// Generated from the classes of the macOS 27.3 kernelcache. Do not edit.
// Slot numbers and PAC diversities are the kernelcache's; a return type is IOReturn where nothing says otherwise.
#pragma once
#include <IOKit/IOService.h>
#include <IOKit/IOInterruptEventSource.h>
#include <IOKit/IOFilterInterruptEventSource.h>
#include <IOKit/IOMemoryDescriptor.h>
#include <IOKit/IOTimerEventSource.h>
#include <IOKit/IODMACommand.h>
#include <stdint.h>

#pragma clang diagnostic push
#pragma clang diagnostic ignored "-Wmismatched-tags"
#pragma clang diagnostic ignored "-Woverloaded-virtual"

struct AppleUSBHostPort;
struct AppleUSBHostRequest;
struct AppleUSBVHCIDevice;
struct IOUSBHostDevice;
struct IOUSBHostIOSource;
struct IOUSBHostInterface;
struct IOUSBHostPipe { struct StandardUSBDescriptors; };
struct IOUSBHostStream;
enum tAppleUSBHostControllerFilterRequest : uint32_t;
enum tInternalUSBHostConnectionSpeed : uint32_t;
enum tRegisterHubFlags : uint32_t;
enum tUSBLPMExitLatency : uint32_t;
enum tUSBLinkState : uint32_t;
namespace StandardUSB { struct ConfigurationDescriptor; struct EndpointDescriptor; struct HubDescriptor; struct SuperSpeedHubDescriptor; }
namespace StandardUSBVHCI { struct VHCIMessage; }
class AppleUSBHostController;
class AppleUSBVHCI;
class AppleUSBVHCIMessageQueue;
class AppleUSBVHCIEventQueue;
class AppleUSBVHCIBufferQueue;

class AppleUSBHostController : public IOService {
    OSDeclareAbstractStructors(AppleUSBHostController)
public:
    struct CreatePipeArgs;
    struct tControllerDidTerminateArguments;
    virtual void free() override;                                                                                                                          // 22 0xedc5
    virtual bool init(OSDictionary*) override;                                                                                                             // 77 0x43aa
    virtual IOReturn setProperties(OSObject*) override;                                                                                                    // 100 0x7c85
    virtual bool didTerminate(IOService*, unsigned int, bool*) override;                                                                                   // 133 0x4577
    virtual void systemWillShutdown(unsigned int) override;                                                                                                // 135 0x1a4e
    virtual void registerService(unsigned int) override;                                                                                                   // 188 0x7d59
    virtual bool start(IOService*) override;                                                                                                               // 190 0x3c68
    virtual void stop(IOService*) override;                                                                                                                // 191 0xb085
    virtual bool open(IOService*, unsigned int, void*) override;                                                                                           // 192 0x4529
    virtual void close(IOService*, unsigned int) override;                                                                                                 // 193 0x639f
    virtual bool handleOpen(IOService*, unsigned int, void*) override;                                                                                     // 195 0x55eb
    virtual void handleClose(IOService*, unsigned int) override;                                                                                           // 196 0xe933
    virtual bool handleIsOpen(IOService const*) const override;                                                                                            // 197 0xaec3
    virtual bool terminate(unsigned int) override;                                                                                                         // 198 0x5ec5
    virtual bool matchPropertyTable(OSDictionary*, int*) override;                                                                                         // 205 0xa27f
    virtual bool attach(IOService*) override;                                                                                                              // 212 0x9be9
    virtual IOWorkLoop * getWorkLoop() const override;                                                                                                     // 215 0x638e
    virtual IOReturn message(unsigned int, IOService*, void*) override;                                                                                    // 236 0x7f14
    virtual void PMstop() override;                                                                                                                        // 249 0xa343
    virtual IOReturn setPowerState(unsigned long, IOService*) override;                                                                                    // 259 0x699e
    virtual unsigned long maxCapabilityForDomainState(unsigned long) override;                                                                             // 260 0x2b52
    virtual unsigned long initialPowerStateForDomainState(unsigned long) override;                                                                         // 261 0xf40e
    virtual IOReturn powerStateWillChangeTo(unsigned long, unsigned long, IOService*) override;                                                            // 263 0x0f88
    virtual IOReturn powerStateDidChangeTo(unsigned long, unsigned long, IOService*) override;                                                             // 264 0x8700
    virtual IOReturn getSystemWakeTime();                                                                                                                  // 272 0x6065
    virtual IOReturn openGated(IOService*, unsigned int, void*);                                                                                           // 273 0x8739
    virtual IOReturn closeGated(IOService*, unsigned int);                                                                                                 // 274 0xbf88
    virtual IOReturn controllerRegistered(void*, IOService*, IONotifier*);                                                                                 // 275 0x7aa3
    virtual IOReturn controllerRegisteredThreadCall(thread_call*);                                                                                         // 276 0xf231
    virtual IOReturn didTerminateThreadCall(AppleUSBHostController::tControllerDidTerminateArguments*);                                                    // 277 0x8698
    virtual IOReturn didTerminateThreadCallGated(IOService*, unsigned int);                                                                                // 278 0x170b
    virtual IOReturn stopThreadCall(thread_call*);                                                                                                         // 279 0x66d4
    virtual IOReturn stopThreadCallCompleteGated();                                                                                                        // 280 0xe07d
    virtual IOReturn stopThreadCallGated();                                                                                                                // 281 0x4f67
    virtual IOReturn forcePower(unsigned long, unsigned int);                                                                                              // 282 0xdc7c
    virtual IOReturn getHardwareState() const;                                                                                                             // 283 0xef32
    virtual IOReturn setPowerStateGated(unsigned long, IOService*);                                                                                        // 284 0xf753
    virtual IOReturn powerStateDidChangeToGated(unsigned long, unsigned long, IOService*);                                                                 // 285 0x4812
    virtual IOReturn lowerOnePowerStateTo(unsigned long);                                                                                                  // 286 0xe947
    virtual IOReturn raiseOnePowerStateTo(unsigned long);                                                                                                  // 287 0x772e
    virtual IOReturn forcePowerGated(unsigned long, unsigned int);                                                                                         // 288 0x1ce8
    virtual IOReturn pmStopThreadCall(thread_call*);                                                                                                       // 289 0xf06d
    virtual IOReturn setPowerFloor(unsigned long);                                                                                                         // 290 0x0b1f
    virtual IOReturn setPowerFloorGated(unsigned long);                                                                                                    // 291 0x6414
    virtual IOReturn defaultPowerState() const;                                                                                                            // 292 0x4c77
    virtual IOReturn maxPowerState() const;                                                                                                                // 293 0xb039
    virtual IOReturn applyTunablesData(IOMemoryDescriptor*, OSData*) const;                                                                                // 294 0x9966
    virtual IOReturn tryAddressLock();                                                                                                                     // 295 0x4138
    virtual IOReturn releaseAddressLock();                                                                                                                 // 296 0x919e
    virtual IOReturn createDevice(tInternalUSBHostConnectionSpeed, unsigned int, unsigned int) = 0;                                                        // 297 0x8346
    virtual IOReturn destroyDevice(IOUSBHostDevice*) = 0;                                                                                                  // 298 0xc314
    virtual IOReturn createIOUSBHostDevice(tInternalUSBHostConnectionSpeed, unsigned short, unsigned int);                                                 // 299 0x0327
    virtual IOReturn registerHub(IOUSBHostDevice*, StandardUSB::HubDescriptor const*, tRegisterHubFlags);                                                  // 300 0xb5b0
    virtual IOReturn registerHub(IOUSBHostDevice*, StandardUSB::SuperSpeedHubDescriptor const*);                                                           // 301 0x1c4d
    virtual IOReturn unregisterHub(IOUSBHostDevice*);                                                                                                      // 302 0xe65f
    virtual IOReturn registerHubGated(IOUSBHostDevice*, StandardUSB::HubDescriptor const*, tRegisterHubFlags);                                             // 303 0x9a6a
    virtual IOReturn registerSuperSpeedHubGated(IOUSBHostDevice*, StandardUSB::SuperSpeedHubDescriptor const*);                                            // 304 0xe570
    virtual IOReturn unregisterHubGated(IOUSBHostDevice*);                                                                                                 // 305 0xd645
    virtual IOReturn createPipe(StandardUSB::EndpointDescriptor const*, StandardUSB::ConfigurationDescriptor const*, IOUSBHostDevice*, IOUSBHostInterface*); // 306 0x8ee0
    virtual IOReturn io(AppleUSBHostRequest*);                                                                                                             // 307 0x4900
    virtual IOReturn abortPipe(IOUSBHostPipe*, int, IOService*);                                                                                           // 308 0x9497
    virtual IOReturn clearPipeStall(IOUSBHostPipe*);                                                                                                       // 309 0x1759
    virtual IOReturn suspendPipes(IOUSBHostDevice*);                                                                                                       // 310 0xafbd
    virtual IOReturn resumePipes(IOUSBHostDevice*);                                                                                                        // 311 0x3958
    virtual IOReturn adjustPipe(IOUSBHostPipe*, IOUSBHostPipe::StandardUSBDescriptors&);                                                                   // 312 0xbb6e
    virtual IOReturn closePipe(IOUSBHostPipe*);                                                                                                            // 313 0x637e
    virtual IOReturn enableStreams(IOUSBHostPipe*);                                                                                                        // 314 0x2acd
    virtual IOReturn disableStreams(IOUSBHostPipe*);                                                                                                       // 315 0x6283
    virtual IOReturn createStream(IOUSBHostDevice*, IOUSBHostPipe*, unsigned int);                                                                         // 316 0x50bc
    virtual IOReturn abortStream(IOUSBHostStream*, int);                                                                                                   // 317 0xbb0d
    virtual IOReturn closeStream(IOUSBHostStream*);                                                                                                        // 318 0x353f
    virtual IOReturn enablePacketFilter(void (*)(AppleUSBHostController*, AppleUSBHostRequest*), void (*)(AppleUSBHostController*, AppleUSBHostRequest*)); // 319 0xb0dc
    virtual IOReturn disablePacketFilter();                                                                                                                // 320 0xa6ba
    virtual IOReturn filterPacket(AppleUSBHostRequest*, int, tAppleUSBHostControllerFilterRequest);                                                        // 321 0xf2cb
    virtual IOReturn createPipeGated(AppleUSBHostController::CreatePipeArgs*, IOUSBHostPipe*&) = 0;                                                        // 322 0x4c95
    virtual IOReturn ioGated(AppleUSBHostRequest*) = 0;                                                                                                    // 323 0x1071
    virtual IOReturn abortPipeGated(IOUSBHostPipe*, int, IOService*) = 0;                                                                                  // 324 0x3105
    virtual IOReturn clearPipeStallGated(IOUSBHostPipe*) = 0;                                                                                              // 325 0x16e0
    virtual IOReturn suspendPipesGated(IOUSBHostDevice*) = 0;                                                                                              // 326 0x634a
    virtual IOReturn resumePipesGated(IOUSBHostDevice*) = 0;                                                                                               // 327 0x59ff
    virtual IOReturn adjustPipeGated(IOUSBHostPipe*, IOUSBHostPipe::StandardUSBDescriptors&) = 0;                                                          // 328 0x11c1
    virtual IOReturn closePipeGated(IOUSBHostPipe*) = 0;                                                                                                   // 329 0x3239
    virtual IOReturn enableStreamsGated(IOUSBHostPipe*) = 0;                                                                                               // 330 0xd49b
    virtual IOReturn disableStreamsGated(IOUSBHostPipe*) = 0;                                                                                              // 331 0xf31f
    virtual IOReturn createStreamGated(IOUSBHostDevice*, IOUSBHostPipe*, unsigned int, IOUSBHostStream*&) = 0;                                             // 332 0x5d25
    virtual IOReturn abortStreamGated(IOUSBHostStream*, int) = 0;                                                                                          // 333 0xe375
    virtual IOReturn closeStreamGated(IOUSBHostStream*) = 0;                                                                                               // 334 0xd872
    virtual IOReturn createIOBuffer(unsigned int, unsigned long long);                                                                                     // 335 0xcbe1
    virtual IOReturn getDMACommand(unsigned int, unsigned int) = 0;                                                                                        // 336 0x6263
    virtual IOReturn returnDMACommand(IODMACommand*);                                                                                                      // 337 0x3dc9
    virtual IOReturn getDMASpecification();                                                                                                                // 338 0x64a0
    virtual IOReturn getBufferSpecification();                                                                                                             // 339 0x3089
    virtual IOReturn getMapperSpecification();                                                                                                             // 340 0x8c14
    virtual IOReturn alignedMapper(IODMACommand::Segment64, unsigned int, bool);                                                                           // 341 0x4dd9
    virtual IOReturn getBufferOptions(unsigned int) const;                                                                                                 // 342 0x9873
    virtual IOReturn deferBufferTeardown(IOBufferMemoryDescriptor*);                                                                                       // 343 0x5a71
    virtual IOReturn copyMapper();                                                                                                                         // 344 0x27a5
    virtual IOReturn currentMicroframe(unsigned long long&, unsigned long long&);                                                                          // 345 0x41b3
    virtual IOReturn referenceMicroframe(unsigned long long&, unsigned long long&);                                                                        // 346 0x3b6f
    virtual IOReturn getCompanionPort(AppleUSBHostPort*, unsigned int);                                                                                    // 347 0xf318
    virtual IOReturn getCompanionController(unsigned int, unsigned char);                                                                                  // 348 0x3928
    virtual IOReturn allocateDownstreamBusCurrent(IOService*, unsigned int&, unsigned int&);                                                               // 349 0xadbc
    virtual IOReturn getLPMExitLatency(unsigned int, tUSBLinkState, tUSBLPMExitLatency, unsigned int&);                                                    // 350 0x373e
    virtual IOReturn adjustDeviceMaxExitLatency(IOUSBHostDevice*, unsigned int);                                                                           // 351 0xdc07
    virtual IOReturn setMaximumPortLinkSpeed(unsigned int, tInternalUSBHostConnectionSpeed);                                                               // 352 0x75b9
    virtual IOReturn getBusNumber() const;                                                                                                                 // 353 0x8a33
    virtual IOReturn createRequestPool(IOWorkLoop*, IOUSBHostIOSource*);                                                                                   // 354 0x639b
    virtual IOReturn getCompanionControllerGated(unsigned int, unsigned char, AppleUSBHostController*&);                                                   // 355 0x8851
    virtual IOReturn allocateDownstreamBusCurrentGated(IOService*, unsigned int&, unsigned int&, int&);                                                    // 356 0x1b1c
    virtual IOReturn getLPMExitLatencyGated(unsigned int, tUSBLinkState, tUSBLPMExitLatency, unsigned int&);                                               // 357 0x460f
    virtual IOReturn adjustDeviceMaxExitLatencyGated(IOUSBHostDevice*, unsigned int);                                                                      // 358 0x392e
    virtual IOReturn generateBusNumber(unsigned char&);                                                                                                    // 359 0x31cc
    virtual IOReturn createPorts();                                                                                                                        // 360 0x80d8
    virtual IOReturn filterOccurred(IOFilterInterruptEventSource*) = 0;                                                                                    // 361 0x728e
    virtual IOReturn interruptOccurred(IOInterruptEventSource*, int) = 0;                                                                                  // 362 0x3b70
    virtual void hardwareException(unsigned int);                                                                                                          // 363 0xa179
    virtual IOReturn hardwareExceptionThreadCall(unsigned int);                                                                                            // 364 0xbc13
    virtual IOReturn hardwareExceptionThreadCallGated(unsigned int);                                                                                       // 365 0x2700
    virtual IOReturn stringFromHardwareException(unsigned int);                                                                                            // 366 0x39c8
    virtual IOReturn addMapperReference();                                                                                                                 // 367 0x4824
    virtual IOReturn tryAddMapperReference();                                                                                                              // 368 0x02fe
    virtual IOReturn removeMapperReference();                                                                                                              // 369 0x9f9c
    virtual IOReturn blockMapperReference();                                                                                                               // 370 0xa631
    virtual IOReturn unblockMapperReference();                                                                                                             // 371 0xca8d
    virtual IOReturn enableMapper();                                                                                                                       // 372 0x30c3
    virtual IOReturn disableMapper();                                                                                                                      // 373 0x21c5
    virtual IOReturn addClockReference();                                                                                                                  // 374 0xd5d5
    virtual IOReturn removeClockReference();                                                                                                               // 375 0xad34
    virtual IOReturn enableClock();                                                                                                                        // 376 0xf823
    virtual IOReturn disableClock();                                                                                                                       // 377 0xefe8
    virtual IOReturn serializeStatistics(void*, OSSerialize*);                                                                                             // 378 0x9d8d
    virtual IOReturn serializeStatisticsGated(OSDictionary*, OSSerialize*);                                                                                // 379 0x7a56
    virtual IOReturn updatePowerStatistics();                                                                                                              // 380 0x53dd
    virtual IOReturn getRawMicroFrameCount() = 0;                                                                                                          // 381 0xc4b4
    virtual IOReturn makeMicroframeNumber(unsigned long long, unsigned long long) const = 0;                                                               // 382 0x1374
    virtual IOReturn generateRawReferenceMicroframe(unsigned long long&) = 0;                                                                              // 383 0x0ada
    virtual IOReturn getNvramOptions();                                                                                                                    // 384 0x251b
    uint8_t _AppleUSBHostControllerState[0x600 - sizeof(IOService)];
};
static_assert(sizeof(AppleUSBHostController) == 0x600, "AppleUSBHostController instance size");
enum : unsigned {AppleUSBHostControllerSlots = 385};

class AppleUSBVHCI : public AppleUSBHostController {
    OSDeclareAbstractStructors(AppleUSBVHCI)
public:
    struct tInterruptMask;
    struct tQueueIndex;
    virtual void free() override;                                                                                                                          // 22 0xedc5
    virtual void registerService(unsigned int) override;                                                                                                   // 188 0x7d59
    virtual bool start(IOService*) override;                                                                                                               // 190 0x3c68
    virtual unsigned long initialPowerStateForDomainState(unsigned long) override;                                                                         // 261 0xf40e
    virtual IOReturn powerStateWillChangeTo(unsigned long, unsigned long, IOService*) override;                                                            // 263 0x0f88
    virtual IOReturn stopThreadCallGated() override;                                                                                                       // 281 0x4f67
    virtual IOReturn lowerOnePowerStateTo(unsigned long) override;                                                                                         // 286 0xe947
    virtual IOReturn raiseOnePowerStateTo(unsigned long) override;                                                                                         // 287 0x772e
    virtual IOReturn defaultPowerState() const override;                                                                                                   // 292 0x4c77
    virtual IOReturn createDevice(tInternalUSBHostConnectionSpeed, unsigned int, unsigned int) override;                                                   // 297 0x8346
    virtual IOReturn destroyDevice(IOUSBHostDevice*) override;                                                                                             // 298 0xc314
    virtual IOReturn createPipeGated(AppleUSBHostController::CreatePipeArgs*, IOUSBHostPipe*&) override;                                                   // 322 0x4c95
    virtual IOReturn ioGated(AppleUSBHostRequest*) override;                                                                                               // 323 0x1071
    virtual IOReturn abortPipeGated(IOUSBHostPipe*, int, IOService*) override;                                                                             // 324 0x3105
    virtual IOReturn clearPipeStallGated(IOUSBHostPipe*) override;                                                                                         // 325 0x16e0
    virtual IOReturn suspendPipesGated(IOUSBHostDevice*) override;                                                                                         // 326 0x634a
    virtual IOReturn resumePipesGated(IOUSBHostDevice*) override;                                                                                          // 327 0x59ff
    virtual IOReturn adjustPipeGated(IOUSBHostPipe*, IOUSBHostPipe::StandardUSBDescriptors&) override;                                                     // 328 0x11c1
    virtual IOReturn closePipeGated(IOUSBHostPipe*) override;                                                                                              // 329 0x3239
    virtual IOReturn enableStreamsGated(IOUSBHostPipe*) override;                                                                                          // 330 0xd49b
    virtual IOReturn disableStreamsGated(IOUSBHostPipe*) override;                                                                                         // 331 0xf31f
    virtual IOReturn createStreamGated(IOUSBHostDevice*, IOUSBHostPipe*, unsigned int, IOUSBHostStream*&) override;                                        // 332 0x5d25
    virtual IOReturn abortStreamGated(IOUSBHostStream*, int) override;                                                                                     // 333 0xe375
    virtual IOReturn closeStreamGated(IOUSBHostStream*) override;                                                                                          // 334 0xd872
    virtual IOReturn getDMACommand(unsigned int, unsigned int) override;                                                                                   // 336 0x6263
    virtual IOReturn getDMASpecification() override;                                                                                                       // 338 0x64a0
    virtual IOReturn currentMicroframe(unsigned long long&, unsigned long long&) override;                                                                 // 345 0x41b3
    virtual IOReturn referenceMicroframe(unsigned long long&, unsigned long long&) override;                                                               // 346 0x3b6f
    virtual IOReturn generateBusNumber(unsigned char&) override;                                                                                           // 359 0x31cc
    virtual IOReturn createPorts() override;                                                                                                               // 360 0x80d8
    virtual IOReturn filterOccurred(IOFilterInterruptEventSource*) override;                                                                               // 361 0x728e
    virtual IOReturn interruptOccurred(IOInterruptEventSource*, int) override;                                                                             // 362 0x3b70
    virtual void hardwareException(unsigned int) override;                                                                                                 // 363 0xa179
    virtual IOReturn hardwareExceptionThreadCallGated(unsigned int) override;                                                                              // 365 0x2700
    virtual IOReturn stringFromHardwareException(unsigned int) override;                                                                                   // 366 0x39c8
    virtual IOReturn getRawMicroFrameCount() override;                                                                                                     // 381 0xc4b4
    virtual IOReturn makeMicroframeNumber(unsigned long long, unsigned long long) const override;                                                          // 382 0x1374
    virtual IOReturn generateRawReferenceMicroframe(unsigned long long&) override;                                                                         // 383 0x0ada
    virtual void manuallyProcessInterrupts(AppleUSBVHCI::tInterruptMask, bool);                                                                            // 385 0x5c0d
    virtual IOReturn createPort(unsigned int);                                                                                                             // 386 0xb957
    virtual void processInterrupts(AppleUSBVHCI::tInterruptMask, bool);                                                                                    // 387 0xe019 UNVERIFIED
    virtual IOReturn createCommandQueue();                                                                                                                 // 388 0x3706
    virtual AppleUSBVHCIMessageQueue* createMessageQueue(AppleUSBVHCI::tQueueIndex) = 0;                                                                   // 389 0x7817
    virtual AppleUSBVHCIEventQueue* createEventQueue(AppleUSBVHCI::tQueueIndex) = 0;                                                                       // 390 0x25fd
    virtual AppleUSBVHCIBufferQueue* createBufferQueue(StandardUSBVHCI::VHCIMessage const*) = 0;                                                           // 391 0x8fe6
    virtual IOReturn createTransferQueue(StandardUSBVHCI::VHCIMessage*);                                                                                   // 392 0x8345
    virtual IOReturn getAddressForDevice(IOUSBHostDevice*);                                                                                                // 393 0x59b7
    virtual IOReturn getAddressForDevice(AppleUSBVHCIDevice*);                                                                                             // 394 0x8eaa
    virtual IOReturn getRootPortNumber(unsigned int);                                                                                                      // 395 0xadf0
    uint8_t _AppleUSBVHCIState[0x790 - sizeof(AppleUSBHostController)];
};
static_assert(sizeof(AppleUSBVHCI) == 0x790, "AppleUSBVHCI instance size");
enum : unsigned {AppleUSBVHCISlots = 396};

class AppleUSBVHCIMessageQueue : public OSObject {
    OSDeclareAbstractStructors(AppleUSBVHCIMessageQueue)
public:
    virtual bool init() override;                                                                                                                          // 21 0x4a6a
    virtual void enable();                                                                                                                                 // 39 0x7877
    virtual void disable();                                                                                                                                // 40 0x68ec
    virtual IOReturn sendMessage(StandardUSBVHCI::VHCIMessage const*, unsigned int) = 0;                                                                   // 41 0xcaf4
    virtual IOReturn indexIsPending(unsigned int) const;                                                                                                   // 42 0xc828
    virtual IOReturn transportPendingCount() const;                                                                                                        // 43 0x3258
    uint8_t _AppleUSBVHCIMessageQueueState[0x28 - sizeof(OSObject)];
};
static_assert(sizeof(AppleUSBVHCIMessageQueue) == 0x28, "AppleUSBVHCIMessageQueue instance size");
enum : unsigned {AppleUSBVHCIMessageQueueSlots = 44};

class AppleUSBVHCIEventQueue : public OSObject {
    OSDeclareAbstractStructors(AppleUSBVHCIEventQueue)
public:
    virtual bool init() override;                                                                                                                          // 21 0x4a6a
    virtual void enable();                                                                                                                                 // 39 0x1ae4
    virtual void disable();                                                                                                                                // 40 0x25d4
    virtual const StandardUSBVHCI::VHCIMessage* getNextEvent() = 0;                                                                                        // 41 0x9ef9
    uint8_t _AppleUSBVHCIEventQueueState[0x18 - sizeof(OSObject)];
};
static_assert(sizeof(AppleUSBVHCIEventQueue) == 0x18, "AppleUSBVHCIEventQueue instance size");
enum : unsigned {AppleUSBVHCIEventQueueSlots = 42};

class AppleUSBVHCIBufferQueue : public OSObject {
    OSDeclareAbstractStructors(AppleUSBVHCIBufferQueue)
public:
    virtual bool init() override;                                                                                                                          // 21 0x4a6a
    virtual void free() override;                                                                                                                          // 22 0xedc5
    virtual void close();                                                                                                                                  // 39 0xc353
    virtual void registerCompletionAction(void (*)(OSObject*, void*), OSObject*, void*);                                                                   // 40 0x2ff8
    virtual IOReturn transferBuffer(IOMemoryDescriptor*, unsigned long long, unsigned long long, unsigned int) = 0;                                        // 41 0x98a9
    virtual IOReturn cancelBuffers() = 0;                                                                                                                  // 42 0x4bf8
    virtual uint32_t getPendingBufferCount(unsigned int) = 0;                                                                                              // 43 0xf63f
    virtual const StandardUSBVHCI::VHCIMessage* getNextEvent() = 0;                                                                                        // 44 0xd5fb
    virtual void checkForEvents() = 0;                                                                                                                     // 45 0xf0e0
    uint8_t _AppleUSBVHCIBufferQueueState[0x30 - sizeof(OSObject)];
};
static_assert(sizeof(AppleUSBVHCIBufferQueue) == 0x30, "AppleUSBVHCIBufferQueue instance size");
enum : unsigned {AppleUSBVHCIBufferQueueSlots = 46};

#pragma clang diagnostic pop
