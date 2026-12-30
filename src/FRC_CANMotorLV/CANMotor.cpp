/*
 * FRC_CANMotorLV: the get and set functions of the CAN Motor property node class (FRCCANDevice.rc in the
 * wpilib add-on). LabVIEW calls them for any vendor's motor, so each vendor's open VI registers its session
 * with that vendor's own get and set functions (LV_CANMotorRegister), and these call those. The vendor's
 * close VI unregisters it.
 */
#include <mutex>
#include <shared_mutex>
#include <unordered_map>

#include "CANMotorOps.h"

namespace {

// LabVIEW's "Refnum is not valid" error: the session isn't a registered motor
const int32 kNotAMotor = 1556;

// Property calls hold it shared for the whole vendor call, and (un)registering exclusively, so a close
// on another thread waits for the calls in progress before the vendor frees the session
std::shared_mutex lock;
std::unordered_map<uintptr_t, const CANMotorOps *> motors;

int32 Call(uintptr_t session, int32 id, void *value, bool set) {
	std::shared_lock<std::shared_mutex> guard(lock);
	auto motor = motors.find(session);
	if(motor == motors.end())
		return kNotAMotor;
	CANMotorAttributeFn fn = set ? motor->second->set : motor->second->get;
	return fn(reinterpret_cast<void *>(session), id, value);
}

} // namespace

// `motorOps` is the vendor's CANMotorOps (its LV_*MotorOps()), as LabVIEW passes a pointer
extern "C" int32 LV_CANMotorRegister(uintptr_t session, uintptr_t motorOps) {
	const CANMotorOps *ops = reinterpret_cast<const CANMotorOps *>(motorOps);
	if(!session || !ops || !ops->get || !ops->set)
		return mgArgErr;
	std::unique_lock<std::shared_mutex> guard(lock);
	motors[session] = ops;
	return mgNoErr;
}

extern "C" int32 LV_CANMotorUnregister(uintptr_t session) {
	std::unique_lock<std::shared_mutex> guard(lock);
	motors.erase(session);
	return mgNoErr;
}

extern "C" int32 LV_CANMotorGetAttribute(uintptr_t session, int32 id, void *value) {
	return Call(session, id, value, false);
}

extern "C" int32 LV_CANMotorSetAttribute(uintptr_t session, int32 id, void *value) {
	return Call(session, id, value, true);
}
