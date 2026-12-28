/*
 * The functions behind a CAN Motor property (the wpilib add-on's FRCCANDevice.rc): a vendor's get and set
 * functions, which FRC_CANMotorLV calls for the motors that vendor's open VIs register.
 */
#pragma once

#include <stdint.h>

#include "extcode.h"

#ifdef __cplusplus
extern "C" {
#endif

/* Gets or sets the property `id` (FRCPropIDs.h) of the vendor's session: an MgErr or the vendor's error. */
typedef int32 (*CANMotorAttributeFn)(void *session, int32 id, void *value);

typedef struct {
	CANMotorAttributeFn get;
	CANMotorAttributeFn set;
} CANMotorOps;

#ifdef __cplusplus
}
#endif
