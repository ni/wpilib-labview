

#ifdef _WIN32
#define EXPORT_FUNC __declspec(dllexport) __cdecl
#ifndef _WIN64
#pragma pack(push, 1)
#endif
#elif defined(__linux__) || defined(__APPLE__)
#define EXPORT_FUNC
#endif


#define __STDC_LIMIT_MACROS
#include <stdint.h>
#include <cstdint>
#include "extcode.h"
#include "status_code.h"
// #include "udrefnumexports.h" internal header

// Property nodes for Phoenix 6 devices (the CTREPhoenix and CTRETalon classes in resource/objmgr), over CTRE's C API
// in CTRE_PhoenixTools, which this loads from its own folder: the add-on's resource folder, where the
// CTRELib VIs load it from too.
//
// A device's open VI (TalonFX_open.vi, ...) opens a session with LV_CTREPhoenixOpen (the CAN bus name,
// the device hash from c_ctre_phoenix6_encode_device and the device's name) and registers it as the
// CTREPhoenix refnum it returns, which every CTRELib VI and property node takes. The VIs get the device
// back with LV_CTREPhoenixDevice; LabVIEW passes the session to LV_CTREPhoenixGetAttribute and
// LV_CTREPhoenixSetAttribute; LV_CTREPhoenixClose frees it.
//
// Properties that are Phoenix 6 configs are read with c_ctre_phoenix6_get_configs and written with
// c_ctre_phoenix6_set_configs, serialized as the type CTRE uses for the SPN (ctre_config_types.h);
// the others are status signals, read with c_ctre_phoenix6_get_signal. A property with no
// Phoenix 6 equivalent returns mgNotSupported.


// parameter IDs, or propertyIDs were adopted from REV since they were implemented first.
// They are being used as a base class propID, but haven't renamed stuff or abstracted it yet.


// c_ctre_phoenix6_report_error takes a callback that returns the call stack (and crashes without
// one), which LabVIEW can't create. This returns a callback that returns its param, so a VI passes
// its call chain as param and this function's result as the callback.
static const char *ReturnParam(void *param, int skipFrames) {
	(void)skipFrames;
	return param ? static_cast<const char *>(param) : "";
}

extern "C" uintptr_t LV_CTREStackCallback(void) {
	return reinterpret_cast<uintptr_t>(&ReturnParam);
}



#include <math.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#ifdef _WIN32
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#else
#include <dlfcn.h>
#endif
#include <rev/CANCommonParameters.h>
#include <rev/CANSparkParameters.h>
#include "FRCPropIDs.h"
#include "CANMotorOps.h"
#include "ctre_config_types.h"
#include "ctre_native_props.h"

static_assert(sizeof(paramInfo) / sizeof(paramInfo[0]) == kDetachedEncoderDeviceID + 1,
		"paramInfo needs one entry per property ID up to kDetachedEncoderDeviceID");

// Phoenix 6's C API (ctre/phoenix6/networking/interfaces in CTRE's tools headers)
typedef int (*GetConfigsFn)(int context, const char *network, int deviceHash, double timeoutSeconds, char **str,
		bool useDid);
typedef int (*SetConfigsFn)(int context, const char *network, int deviceHash, double timeoutSeconds,
		const char *values, uint32_t value_len, bool futureProofConfigs, bool overrideIfDuplicate, bool useDid);
typedef int (*SerializeDoubleFn)(int spn, double value, char **str);
typedef int (*SerializeIntFn)(int spn, int value, char **str);
typedef int (*SerializeBoolFn)(int spn, bool value, char **str);
typedef int (*DeserializeDoubleFn)(int spn, const char *str, uint32_t strlen, double *val);
typedef int (*DeserializeIntFn)(int spn, const char *str, uint32_t strlen, int *val);
typedef int (*DeserializeBoolFn)(int spn, const char *str, uint32_t strlen, bool *val);
typedef int (*FreeMemoryFn)(char *str);
typedef int (*RequestFollowerFn)(const char *canbus, uint32_t ecuEncoding, double updateFrequency, int LeaderID,
		int MotorAlignment, bool EnableDynamicStatorCurrentLimit, bool EnableDynamicSupplyCurrentLimit,
		bool StatorCurrentLimitEnable, bool SupplyCurrentLimitEnable, double StatorCurrentLimit,
		double SupplyCurrentLimit, double SupplyCurrentLowerLimit, double SupplyCurrentLowerTime);

// c_ctre_phoenix6_get_signal's signal and result (SignalValues and ReturnValues in phoenix6's
// phoenix_native.py, whose field names these use apart from case: check_ctre_wrappers.py compares them)
struct CTRESignal {
	const char *network;
	uint32_t deviceHash;
	uint32_t spn;
};
struct CTRESignalValue {
	double outValue;
	uint32_t unitsKey;
	const char *units;
	double hwTimestampSeconds;
	double swTimestampSeconds;
	double ecuTimestampSeconds;
	int error;
};
// ctypes lays them out naturally; every target the shim builds them for is 64-bit
static_assert(sizeof(void *) == 8, "CTRESignal and CTRESignalValue are laid out for 64-bit targets");
static_assert(offsetof(CTRESignal, deviceHash) == 8 && offsetof(CTRESignal, spn) == 12 && sizeof(CTRESignal) == 16,
		"CTRESignal must be laid out as phoenix6's SignalValues");
static_assert(offsetof(CTRESignalValue, unitsKey) == 8 && offsetof(CTRESignalValue, units) == 16 &&
				offsetof(CTRESignalValue, hwTimestampSeconds) == 24 &&
				offsetof(CTRESignalValue, swTimestampSeconds) == 32 &&
				offsetof(CTRESignalValue, ecuTimestampSeconds) == 40 && offsetof(CTRESignalValue, error) == 48 &&
				sizeof(CTRESignalValue) == 56,
		"CTRESignalValue must be laid out as phoenix6's ReturnValues");
typedef int (*GetSignalsFn)(size_t count, const CTRESignal *signals, CTRESignalValue *values, bool waitForUpdate,
		double timeoutSeconds);
typedef int (*SetUpdateFrequencyForAllFn)(int context, const CTRESignal *signals, size_t count, double frequencyHz,
		double timeoutSeconds);

// The clusters c_ctre_phoenix6_get_signal.vi passes for them, which can't hold the CAN bus name
struct LVSignal {
	uint32_t deviceHash;
	uint32_t spn;
};
struct LVSignalValue {
	double value;
	uint8_t units[10];
	double swTimestampSeconds;
	double hwTimestampSeconds;
	double ecuTimestampSeconds;
	int32_t error;
};
// c_ctre_phoenix6_SetUpdateFrequencyForAll.vi's signal: the CAN bus name as a LabVIEW string
struct LVNetworkSignal {
	LStrHandle network;
	LVSignal signal;
};

struct CTREApi {
	bool loaded;
	GetSignalsFn getSignals;
	SetUpdateFrequencyForAllFn setUpdateFrequencyForAll;
	GetConfigsFn getConfigs;
	SetConfigsFn setConfigs;
	SerializeDoubleFn serializeDouble;
	SerializeIntFn serializeInt;
	SerializeBoolFn serializeBool;
	DeserializeDoubleFn deserializeDouble;
	DeserializeIntFn deserializeInt;
	DeserializeBoolFn deserializeBool;
	FreeMemoryFn freeMemory;
	RequestFollowerFn requestFollower;
};

#ifdef _WIN32
static const char kCTRELibrary[] = "CTRE_PhoenixTools.dll";
#elif defined(__APPLE__)
static const char kCTRELibrary[] = "libCTRE_PhoenixTools.dylib";
#else
static const char kCTRELibrary[] = "libCTRE_PhoenixTools.so";
#endif

static const double kConfigTimeoutSeconds = 0.1; // CTRE's default for config calls
static const double kFollowerUpdateHz = 20; // CTRE's default for the Follower request

// CTRE_PhoenixTools from this library's folder
static void *LoadCTRE() {
#ifdef _WIN32
	HMODULE self = NULL;
	wchar_t path[MAX_PATH + sizeof kCTRELibrary];
	if(!GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS | GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,
			reinterpret_cast<LPCWSTR>(kCTRELibrary), &self))
		return NULL;
	DWORD n = GetModuleFileNameW(self, path, MAX_PATH);
	wchar_t *slash = n && n < MAX_PATH ? wcsrchr(path, L'\\') : NULL;
	if(!slash)
		return NULL;
	for(size_t i = 0; i < sizeof kCTRELibrary; i++)
		slash[1 + i] = static_cast<wchar_t>(kCTRELibrary[i]);
	return LoadLibraryExW(path, NULL, LOAD_WITH_ALTERED_SEARCH_PATH);
#else
	Dl_info info;
	if(!dladdr(kCTRELibrary, &info) || !info.dli_fname)
		return NULL;
	const char *slash = strrchr(info.dli_fname, '/');
	size_t dir = slash ? static_cast<size_t>(slash - info.dli_fname) + 1 : 0;
	char *path = static_cast<char *>(malloc(dir + sizeof kCTRELibrary));
	if(!path)
		return NULL;
	memcpy(path, info.dli_fname, dir);
	memcpy(path + dir, kCTRELibrary, sizeof kCTRELibrary);
	void *lib = dlopen(path, RTLD_NOW | RTLD_LOCAL);
	free(path);
	return lib;
#endif
}

template <typename T> static bool Symbol(void *lib, const char *name, T &fn) {
#ifdef _WIN32
	fn = reinterpret_cast<T>(GetProcAddress(static_cast<HMODULE>(lib), name));
#else
	fn = reinterpret_cast<T>(dlsym(lib, name));
#endif
	return fn != NULL;
}

static const CTREApi &Api() {
	static const CTREApi api = [] {
		CTREApi a = {};
		void *lib = LoadCTRE();
		const char *missing = NULL;
		auto need = [&](const char *name, auto &fn) {
			if(!missing && !Symbol(lib, name, fn))
				missing = name;
		};
		if(lib) {
			need("c_ctre_phoenix6_get_signal", a.getSignals);
			need("c_ctre_phoenix6_get_configs", a.getConfigs);
			need("c_ctre_phoenix6_set_configs", a.setConfigs);
			need("c_ctre_phoenix6_serialize_double", a.serializeDouble);
			need("c_ctre_phoenix6_serialize_int", a.serializeInt);
			need("c_ctre_phoenix6_serialize_bool", a.serializeBool);
			need("c_ctre_phoenix6_deserialize_double", a.deserializeDouble);
			need("c_ctre_phoenix6_deserialize_int", a.deserializeInt);
			need("c_ctre_phoenix6_deserialize_bool", a.deserializeBool);
			need("c_ctre_phoenix6_free_memory", a.freeMemory);
			need("c_ctre_phoenix6_RequestControlFollower", a.requestFollower);
			a.loaded = !missing;
			// LV_CTREGetSignal and LV_CTRESetUpdateFrequencyForAll check their own, so a CTRE without
			// what the property nodes need doesn't stop them
			Symbol(lib, "c_ctre_phoenix6_get_signal", a.getSignals);
			Symbol(lib, "c_ctre_phoenix6_SetUpdateFrequencyForAll", a.setUpdateFrequencyForAll);
		}
		if(!lib)
			DbgPrintf("FRC_CTRELibLV: can't load %s next to this library", kCTRELibrary);
		else if(missing)
			DbgPrintf("FRC_CTRELibLV: %s has no %s", kCTRELibrary, missing);
		return a;
	}();
	return api;
}

// The session behind a CTREPhoenix refnum: one device on one CAN bus
struct CTREDevice {
	char network[64];
	uint32_t hash;
	followType follow; // the last FollowerModeInfo set, since a device can't report its leader
	char name[128]; // the device's name in the VIs' error messages, such as "talon fx (rio)"
	uint8_t model; // the bit of its model in kCTREModels (ctre_native_props.h), or 0 if the name has none
};

// CTRE status codes: negative is an error, positive a warning
static int32 CTREError(int status) {
	return status < 0 ? status : OK;
}

static int ConfigType(uint32_t spn) {
	size_t lo = 0, hi = sizeof kCTREConfigTypes / sizeof kCTREConfigTypes[0];
	while(lo < hi) {
		size_t mid = (lo + hi) / 2;
		if(kCTREConfigTypes[mid].spn < spn)
			lo = mid + 1;
		else
			hi = mid;
	}
	return lo < sizeof kCTREConfigTypes / sizeof kCTREConfigTypes[0] && kCTREConfigTypes[lo].spn == spn
			? kCTREConfigTypes[lo].type : kCTRENotConfig;
}

// The latest values of up to 16 status signals
static int32 ReadSignals(const CTREDevice *dev, uint32_t n, const uint32_t *spns, double *values) {
	const CTREApi &api = Api();
	if(!api.loaded)
		return fNotFound;
	if(n > 16)
		return mgArgErr;
	CTRESignal in[16];
	CTRESignalValue out[16] = {};
	for(uint32_t i = 0; i < n; i++)
		in[i] = {dev->network, dev->hash, spns[i]};
	int status = api.getSignals(n, in, out, false, 0);
	for(uint32_t i = 0; i < n; i++) {
		values[i] = out[i].outValue;
		if(status >= 0 && out[i].error < 0)
			status = out[i].error; // the call worked (perhaps with a warning), but a signal failed
	}
	return CTREError(status);
}

// The device's configs, fetched once per property read: each get_configs waits for the device, so a
// cluster of configs (such as PIDF gains) reads them all from one fetch
struct ConfigSnapshot {
	char *str = NULL;
	int status = 0;
	bool fetched = false;
	ConfigSnapshot() = default;
	ConfigSnapshot(const ConfigSnapshot &) = delete;
	ConfigSnapshot &operator=(const ConfigSnapshot &) = delete;
	~ConfigSnapshot() {
		if(str)
			Api().freeMemory(str);
	}
};

static int32 ReadConfig(const CTREDevice *dev, uint32_t spn, int type, double *value, ConfigSnapshot *snap) {
	const CTREApi &api = Api();
	if(!api.loaded)
		return fNotFound;
	if(!snap->fetched) {
		snap->status = api.getConfigs(0, dev->network, static_cast<int>(dev->hash), kConfigTimeoutSeconds, &snap->str,
				false);
		snap->fetched = true;
	}
	int status = snap->status;
	*value = 0;
	if(status >= 0 && snap->str) {
		uint32_t len = static_cast<uint32_t>(strlen(snap->str));
		int i = 0;
		bool b = false;
		switch(type) {
			case kCTREDouble:
			status = api.deserializeDouble(static_cast<int>(spn), snap->str, len, value);
			break;
			case kCTREInt:
			status = api.deserializeInt(static_cast<int>(spn), snap->str, len, &i);
			*value = i;
			break;
			default:
			status = api.deserializeBool(static_cast<int>(spn), snap->str, len, &b);
			*value = b;
			break;
		}
	}
	// a config this kind of device doesn't have
	if(status == NOT_FOUND)
		return mgNotSupported;
	return CTREError(status);
}

// A config, or else a status signal
static int32 ReadSpn(const CTREDevice *dev, uint32_t spn, double *value, ConfigSnapshot *snap) {
	int type = ConfigType(spn);
	if(type != kCTRENotConfig)
		return ReadConfig(dev, spn, type, value, snap);
	return ReadSignals(dev, 1, &spn, value);
}

// A config; status signals are read-only. overrideIfDuplicate sends a value equal to the last one sent
// again, which actions such as setting the sensor position need (CTRE's set_position does the same).
// snap is the device's configs, fetched once for all the configs a property writes
static int32 WriteSpn(const CTREDevice *dev, uint32_t spn, double value, ConfigSnapshot *snap,
		bool overrideIfDuplicate = false) {
	const CTREApi &api = Api();
	if(!api.loaded)
		return fNotFound;
	int type = ConfigType(spn);
	if(type == kCTRENotConfig)
		return mgNotSupported;
	if(!overrideIfDuplicate) {
		// CTRE accepts and ignores a config this kind of device doesn't have, so check that it has this one,
		// to report the property as not supported as a read does. Other errors are left to the write.
		double current;
		if(ReadConfig(dev, spn, type, &current, snap) == mgNotSupported)
			return mgNotSupported;
	}
	char *str = NULL;
	int status;
	switch(type) {
		case kCTREDouble:
		status = api.serializeDouble(static_cast<int>(spn), value, &str);
		break;
		case kCTREInt:
		status = api.serializeInt(static_cast<int>(spn), static_cast<int>(lround(value)), &str);
		break;
		case kCTREBool:
		status = api.serializeBool(static_cast<int>(spn), value != 0, &str);
		break;
		default:
		return mgNotSupported;
	}
	if(status >= 0 && str)
		// Not future-proof: that would set every config this doesn't list back to its default
		status = api.setConfigs(0, dev->network, static_cast<int>(dev->hash), kConfigTimeoutSeconds, str,
				static_cast<uint32_t>(strlen(str)), false, overrideIfDuplicate, false);
	if(str)
		api.freeMemory(str);
	return CTREError(status);
}

static double FromLV(c_REVLib_ParameterType type, const void *ptr) {
	switch(type) {
		case kInt32:
		return *static_cast<const int32 *>(ptr);
		case kUint32:
		return *static_cast<const uInt32 *>(ptr);
		case kFloat32:
		return *static_cast<const float32 *>(ptr);
		default:
		return *static_cast<const LVBoolean *>(ptr) ? 1 : 0;
	}
}

static void ToLV(c_REVLib_ParameterType type, double value, void *ptr) {
	switch(type) {
		case kInt32:
		*static_cast<int32 *>(ptr) = static_cast<int32>(lround(value));
		break;
		case kUint32:
		*static_cast<uInt32 *>(ptr) = value > 0 ? static_cast<uInt32>(llround(value)) : 0;
		break;
		case kFloat32:
		*static_cast<float32 *>(ptr) = static_cast<float32>(value);
		break;
		default:
		*static_cast<LVBoolean *>(ptr) = value != 0;
		break;
	}
}

// Properties whose LabVIEW values aren't Phoenix 6's: the enums the CTREPhoenix class shows are REV's,
// and the hard limit modes are two Phoenix configs. A value without an equivalent is mgNotSupported.

// "Closed Loop Control Sensor": only "Main Encoder" (1) has a Phoenix equivalent, the rotor sensor (0)
static const double kLVMainEncoder = 1, kPhoenixRotorSensor = 0;

// CAN Motor's PIDF gains are a SPARK's, in its velocity-loop units: duty cycle per RPM of error (kP), per
// RPM·ms (kI), duty cycle·ms per RPM (kD), and volts per RPM (kF). A Talon's, for its duty-cycle requests,
// are duty cycle per rotation per second of error, per rotation (rps·s), duty cycle·s per rps, and duty
// cycle per rps; its kV is a duty cycle of a nominal 12 V. A Talon gain is the SPARK's times these.
static const float32 kTalonPerSparkP = 60;          // RPM per rps
static const float32 kTalonPerSparkI = 60 * 1000;   // RPM·ms per rps·s
static const float32 kTalonPerSparkD = 60.0f / 1000; // (s per ms) * (RPM per rps)
static const float32 kTalonPerSparkF = 60.0f / 12;   // (RPM per rps) / 12 V

// "Control Type" (read-only) from Phoenix's ControlModeValue: -1 for modes REV's enum has nothing like
static int LVControlType(int mode) {
	switch(mode) {
		case 3: case 7: return 0; // DutyCycleOut: Duty Cycle
		case 5: case 9: case 13: case 17: case 21: return 1; // Velocity*: Velocity
		case 11: case 15: return 2; // VoltageOut: Voltage
		case 4: case 8: case 12: case 16: case 20: return 3; // Position*: Position
		case 19: return 4; // TorqueCurrentFOC: Current
		case 6: case 10: case 14: case 18: case 22: case 33: case 34: case 35: case 36: case 37:
			return 5; // MotionMagic*, MotionMagicExpo*: MaxMotion Position
		case 28: case 29: case 30: case 31: case 32: return 6; // MotionMagicVelocity*: MaxMotion Velocity
		default: return -1;
	}
}

static bool IsHardLimitMode(int32 id) {
	return id == c_Spark_kHardLimitFwdEn || id == c_Spark_kHardLimitRevEn;
}

// "Forward/Reverse Enable": Move (0), Stop (1), Set Sensor (2), Stop & Set Sensor (3) are the limit
// enable (bit 0) and the position autoset enable (bit 1)
static uint32_t HardLimitAutosetSpn(int32 id) {
	return id == c_Spark_kHardLimitFwdEn ? CONFIG_FORWARD_LIMIT_AUTOSET_POS_ENABLE : CONFIG_REVERSE_LIMIT_AUTOSET_POS_ENABLE;
}

static int32 WriteHardLimitMode(const CTREDevice *dev, int32 id, uInt32 mode, ConfigSnapshot *snap) {
	if(mode > 3)
		return mgArgErr;
	int32 err = WriteSpn(dev, paramInfo[id].spn, (mode & 1) ? 1 : 0, snap);
	if(err == OK)
		err = WriteSpn(dev, HardLimitAutosetSpn(id), (mode & 2) ? 1 : 0, snap);
	return err;
}

static int32 ReadHardLimitMode(const CTREDevice *dev, int32 id, uInt32 *mode, ConfigSnapshot *snap) {
	double enable = 0, autoset = 0;
	int32 err = ReadSpn(dev, paramInfo[id].spn, &enable, snap);
	if(err == OK)
		err = ReadSpn(dev, HardLimitAutosetSpn(id), &autoset, snap);
	if(err == OK)
		*mode = (enable != 0 ? 1 : 0) | (autoset != 0 ? 2 : 0);
	return err;
}

// "Limit Reached": the switch's state (ClosedToGround 0, Open 1) is the reached state for its type
// (NormallyOpen 0 is reached when closed, NormallyClosed 1 when open)
static int32 ReadLimitReached(const CTREDevice *dev, uint32_t stateSpn, uint32_t typeSpn, void *ptr,
		ConfigSnapshot *snap) {
	double state = 0, type = 0;
	int32 err = ReadSignals(dev, 1, &stateSpn, &state);
	if(err == OK)
		err = ReadSpn(dev, typeSpn, &type, snap);
	*(uInt8*)ptr = err == OK && state == type;
	return err;
}

// A property made of several: fields without a Phoenix 6 equivalent are skipped, the first other
// error is the result, and it's mgNotSupported only if no field is supported
struct Compound {
	int32 err = OK;
	bool supported = false;
	void add(int32 fieldErr) {
		if(fieldErr == mgNotSupported)
			return;
		supported = true;
		if(err == OK)
			err = fieldErr;
	}
	int32 result() const {
		return supported ? err : mgNotSupported;
	}
};

extern "C" {

extern "C" int32 LV_CTREPhoenixOpen(const char *network, uint32_t deviceHash, const char *name, uintptr_t *session) {
	if(!session)
		return mgArgErr;
	*session = 0;
	if(!network || strlen(network) >= sizeof(CTREDevice::network))
		return mgArgErr;
	if(!Api().loaded)
		return fNotFound;
	CTREDevice *dev = static_cast<CTREDevice *>(calloc(1, sizeof(CTREDevice)));
	if(!dev)
		return mFullErr;
	strcpy(dev->network, network);
	dev->hash = deviceHash;
	snprintf(dev->name, sizeof dev->name, "%s", name ? name : "");
	// The model is the name up to " (bus)". CTRE answers for a config or signal another model has (a
	// Talon FXS's on a Talon FX) with a value, so the native properties check the model themselves.
	const char *end = strstr(dev->name, " (");
	size_t len = end ? static_cast<size_t>(end - dev->name) : strlen(dev->name);
	for(size_t i = 0; i < sizeof kCTREModels / sizeof kCTREModels[0]; i++)
		if(strlen(kCTREModels[i]) == len && strncmp(dev->name, kCTREModels[i], len) == 0)
			dev->model = static_cast<uint8_t>(1u << i);
	*session = reinterpret_cast<uintptr_t>(dev);
	return mgNoErr;
}

static MgErr SetLVString(LStrHandle str, const char *text) {
	size_t len = strlen(text);
	MgErr err = DSSetHandleSize(str, sizeof(int32) + len);
	if(err)
		return err;
	(*str)->cnt = static_cast<int32>(len);
	memcpy((*str)->str, text, len);
	return mgNoErr;
}

// The device a CTREPhoenix refnum's session was opened for, as the VIs' DeviceReference cluster holds it:
// the CAN bus name, the device hash from c_ctre_phoenix6_encode_device and the device's name.
extern "C" int32 LV_CTREPhoenixDevice(uintptr_t session, LStrHandle network, uint32_t *deviceHash, LStrHandle name) {
	const CTREDevice *dev = reinterpret_cast<const CTREDevice *>(session);
	if(!dev || !network || !deviceHash || !name)
		return mgArgErr;
	*deviceHash = dev->hash;
	MgErr err = SetLVString(network, dev->network);
	return err ? err : SetLVString(name, dev->name);
}

extern "C" int32 LV_CTREPhoenixClose(uintptr_t session) {
	free(reinterpret_cast<CTREDevice *>(session));
	return mgNoErr;
}

// c_ctre_phoenix6_get_signal for c_ctre_phoenix6_get_signal.vi, which every getter VI calls: CTRE's
// signals carry the CAN bus name as a pointer, so the VI passes it once. The VI passes one signal and one
// result, not arrays, so a count above 1 is refused. Returns CTRE's status, or a Phoenix 6 status code when
// it can't call CTRE.
extern "C" int32 LV_CTREGetSignal(uint32_t count, const LVSignal *signals, LVSignalValue *values,
		const char *network, uint8_t waitForUpdate, double timeoutSeconds) {
	if(!signals || !values || !network || count > 1)
		return INVALID_PARAM_VALUE;
	const CTREApi &api = Api();
	if(!api.getSignals)
		return LIBRARY_COULD_NOT_BE_LOADED;
	CTRESignal in = {network, signals->deviceHash, signals->spn};
	CTRESignalValue out = {};
	int status = api.getSignals(count, &in, &out, waitForUpdate != 0, timeoutSeconds);
	if(count) {
		values->value = out.outValue;
		memset(values->units, 0, sizeof values->units);
		if(out.units)
			strncpy(reinterpret_cast<char *>(values->units), out.units, sizeof values->units);
		values->swTimestampSeconds = out.swTimestampSeconds;
		values->hwTimestampSeconds = out.hwTimestampSeconds;
		values->ecuTimestampSeconds = out.ecuTimestampSeconds;
		values->error = out.error;
	}
	return status;
}

// c_ctre_phoenix6_SetUpdateFrequencyForAll for c_ctre_phoenix6_SetUpdateFrequencyForAll.vi, whose
// signal holds the CAN bus name as a LabVIEW string. The VI passes one signal, not an array, so a count
// above 1 is refused. Returns CTRE's status, or a Phoenix 6 status code when it can't call CTRE.
extern "C" int32 LV_CTRESetUpdateFrequencyForAll(int32 context, const LVNetworkSignal *signals, uint32_t count,
		double frequencyHz, double timeoutSeconds) {
	if(!signals || count > 1)
		return INVALID_PARAM_VALUE;
	const CTREApi &api = Api();
	if(!api.setUpdateFrequencyForAll)
		return LIBRARY_COULD_NOT_BE_LOADED;
	int32 len = count && signals->network ? LStrLen(*signals->network) : 0;
	char *name = static_cast<char *>(malloc(static_cast<size_t>(len) + 1));
	if(!name)
		return RESOURCE_NOT_AVAILABLE;
	if(len)
		memcpy(name, LStrBuf(*signals->network), len);
	name[len] = '\0';
	CTRESignal in = {name, 0, 0};
	if(count) {
		in.deviceHash = signals->signal.deviceHash;
		in.spn = signals->signal.spn;
	}
	int status = api.setUpdateFrequencyForAll(context, &in, count, frequencyHz, timeoutSeconds);
	free(name);
	return status;
}

// Copies a string CTRE allocated (c_ctre_phoenix6_serialize_*) into a LabVIEW byte array, like MoveBlock
// (same parameters) but stopping at its end and zeroing the rest: MoveBlock read the array's whole size
// from the string, past the end of CTRE's allocation. Returns the string's length copied.
extern "C" int32 LV_CTRECopyString(const char *src, uint8_t *dst, intptr_t size) {
	if(!dst || size <= 0)
		return 0;
	size_t n = static_cast<size_t>(size), len = 0;
	if(src)
		while(len < n && src[len])
			len++;
	if(len)
		memcpy(dst, src, len);
	memset(dst + len, 0, n - len);
	return static_cast<int32>(len);
}

extern "C" int32 LV_CTREPhoenixGetAttribute(CTREDevice *hdl, int32 id, void *ptr);

// CTRELib's native Phoenix 6 properties (Configs:..., Signals:...; ctre_native_props.h)
static const CTRENativeProp *FindNative(int32 id) {
	size_t lo = 0, hi = sizeof kCTRENativeProps / sizeof kCTRENativeProps[0];
	while(lo < hi) {
		size_t mid = (lo + hi) / 2;
		if(kCTRENativeProps[mid].id < id)
			lo = mid + 1;
		else
			hi = mid;
	}
	return lo < sizeof kCTRENativeProps / sizeof kCTRENativeProps[0] && kCTRENativeProps[lo].id == id
			? &kCTRENativeProps[lo] : NULL;
}

static double FromLVNative(uint8_t type, const void *ptr) {
	switch(type) {
		case kNativeF64:
		return *static_cast<const float64 *>(ptr);
		case kNativeI32:
		return *static_cast<const int32 *>(ptr);
		case kNativeU32:
		return *static_cast<const uInt32 *>(ptr);
		default:
		return *static_cast<const LVBoolean *>(ptr) ? 1 : 0;
	}
}

static void ToLVNative(uint8_t type, double value, void *ptr) {
	switch(type) {
		case kNativeF64:
		*static_cast<float64 *>(ptr) = value;
		break;
		case kNativeI32:
		*static_cast<int32 *>(ptr) = static_cast<int32>(lround(value));
		break;
		case kNativeU32:
		*static_cast<uInt32 *>(ptr) = value > 0 ? static_cast<uInt32>(llround(value)) : 0;
		break;
		default:
		*static_cast<LVBoolean *>(ptr) = value != 0;
		break;
	}
}

// A signal phoenix6 reads from one of several SPNs, such as a closed-loop value in the units of the active
// control: the one the device updated last
static int32 ReadLatestSignal(const CTREDevice *dev, const CTRENativeProp &prop, double *value) {
	const CTREApi &api = Api();
	if(!api.loaded)
		return fNotFound;
	CTRESignal in[3];
	CTRESignalValue out[3] = {};
	for(uint8_t i = 0; i < prop.count; i++)
		in[i] = {dev->network, dev->hash, prop.spns[i]};
	int status = api.getSignals(prop.count, in, out, false, 0);
	if(status < 0)
		return CTREError(status);
	int best = -1;
	for(int i = 0; i < prop.count; i++)
		if(out[i].error >= 0 && (best < 0 || out[i].swTimestampSeconds > out[best].swTimestampSeconds))
			best = i;
	if(best < 0)
		return CTREError(out[0].error);
	*value = out[best].outValue;
	return OK;
}

static int32 GetNative(const CTREDevice *dev, const CTRENativeProp &prop, void *ptr, ConfigSnapshot *snap) {
	if(dev->model && !(prop.devices & dev->model))
		return mgNotSupported;
	double value = 0;
	int32 err;
	if(prop.kind == kNativeConfig) {
		int type = ConfigType(prop.spns[0]);
		err = type == kCTRENotConfig ? mgNotSupported : ReadConfig(dev, prop.spns[0], type, &value, snap);
	}
	else if(prop.count > 1)
		err = ReadLatestSignal(dev, prop, &value);
	else
		err = ReadSignals(dev, 1, prop.spns, &value);
	if(err == OK)
		ToLVNative(prop.type, value, ptr);
	return err;
}

static int32 SetNative(const CTREDevice *dev, const CTRENativeProp &prop, const void *ptr, ConfigSnapshot *snap) {
	if(dev->model && !(prop.devices & dev->model))
		return mgNotSupported;
	if(prop.kind != kNativeConfig) {
		// a signal is read-only, unless its configurator sets it (a position): sent with override, so the
		// same value sent again still sets it
		return prop.setSpn ? WriteSpn(dev, prop.setSpn, FromLVNative(prop.type, ptr), snap, true) : mgNotSupported;
	}
	return WriteSpn(dev, prop.spns[0], FromLVNative(prop.type, ptr), snap);
}

static int32 SetAttribute(CTREDevice *hdl, int32 id, void *ptr, ConfigSnapshot *snap) {
	int32 revErr = OK;

	if(!hdl || !ptr || id < 0) {
		DbgPrintf("failed ");
		return mgArgErr; // need to map
	}
	if(id >= kCTRENativeBase) {
		const CTRENativeProp *prop = FindNative(id);
		return prop ? SetNative(hdl, *prop, ptr, snap) : mgNotSupported;
	}


	// this property directly maps to a common property, so use the above table
	if(id <= kDetachedEncoderDeviceID ) { // better with a sentinel
			DbgPrintf("SET id %d", id);
		const private_parameter_table_entry_t &param = paramInfo[id];
		if(param.type == kUnused || param.spn == 0) {
			// no Phoenix 6 equivalent
			DbgPrintf("SET unknown or default");
			return mgNotSupported;
		}
		if(IsHardLimitMode(id))
			return WriteHardLimitMode(hdl, id, *(uInt32*)ptr, snap);
		double value = FromLV(param.type, ptr);
		if(id == c_Spark_kClosedLoopControlSensor) {
			if(value != kLVMainEncoder)
				return mgNotSupported;
			value = kPhoenixRotorSensor;
		}
		revErr = WriteSpn(hdl, param.spn, value, snap);
		DbgPrintf("SET spn %u %f", param.spn, value);
	}
	else { // property wraps other function calls or aggregates multiple properties into a cluster
		int32 slotOfst = 0;
		Compound all;

		DbgPrintf("SET compound %d", id);
		switch(static_cast<int32>(id)) {
			case 0x200: { // VoltageCompensation -- Spark Voltage Compensation.ctl
				vCompType *vc = (vCompType*)ptr;
				all.add(SetAttribute(hdl, c_Spark_kVoltageCompensationMode, &(vc->mode), snap));
				all.add(SetAttribute(hdl, c_Spark_kCompensatedNominalVoltage, &(vc->nominal), snap));
				revErr = all.result();
			}
			break;
			case 0x205: {// FollowerModeInfo	-- cluster {2, "Leader CAN ID"=uL, "Inverted"=bool}
				followType *follow = (followType*)ptr;
				const CTREApi &api = Api();
				if(!api.loaded)
					return fNotFound;
				// c_ctre_phoenix6_RequestControlFollower(): MotorAlignment 0 is Aligned, 1 Opposed; then the FD
				// current limits as CTRE's FDCurrentLimitsParams defaults them (dynamic limits off)
				revErr = CTREError(api.requestFollower(hdl->network, hdl->hash, kFollowerUpdateHz,
						static_cast<int>(follow->leader), follow->invert ? 1 : 0, false, false, true, true, 0, 0, 0, 0));
				if(revErr == OK)
					hdl->follow = *follow;
			}
			break;

			case 0x217: { // EncoderPositionValue
				float32 pos = *(float32*)ptr;
				revErr = WriteSpn(hdl, TALON_FX_SET_SENSOR_POSITION, pos, snap, true);
			}
			break;
			case 0x220: // AltEncoderPositionValue
				// a Talon FX has no alternate encoder
				revErr = mgNotSupported;
			break;

			case 0x213: // PIDF_3
				slotOfst ++;
			case 0x20f: // PIDF_2
				slotOfst ++;
			case 0x20b: // PIDF_1
				slotOfst ++;
			case 0x207: { // PIDF_0	-- cluster { 4, "kP" = fD, "kI" = fD, "kD"=fD, "kF"=fD }
				// in a SPARK's velocity-loop units (the CAN Motor property's): converted to the Talon's
				PIDFType tune = *(PIDFType*)ptr;
				tune.kP *= kTalonPerSparkP;
				tune.kI *= kTalonPerSparkI;
				tune.kD *= kTalonPerSparkD;
				tune.kF *= kTalonPerSparkF;
				all.add(SetAttribute(hdl, (c_Spark_kP_0 + slotOfst*8), &(tune.kP), snap));
				all.add(SetAttribute(hdl, (c_Spark_kI_0 + slotOfst*8), &(tune.kI), snap));
				all.add(SetAttribute(hdl, (c_Spark_kD_0 + slotOfst*8), &(tune.kD), snap));
				all.add(SetAttribute(hdl, (c_Spark_kV_0 + slotOfst*8), &(tune.kF), snap));
				revErr = all.result();
			}
			break;

			case 0x214: // PIDOutRng_3
				slotOfst ++;
			case 0x210: // PIDOutRng_2
				slotOfst ++;
			case 0x20C: // PIDOutRng_1
				slotOfst ++;
			case 0x208: { // PIDOutRng_0	-- cluster { 2, "min" = fD, "max" = fD }
				PIDRngType *rng = (PIDRngType*)ptr;
				all.add(SetAttribute(hdl, (c_Spark_kOutputMin_0 + slotOfst*8), &(rng->min), snap));
				all.add(SetAttribute(hdl, (c_Spark_kOutputMax_0 + slotOfst*8), &(rng->max), snap));
				revErr = all.result();
			}
			break;

			case 0x215: // PIDAdv_3
				slotOfst ++;
			case 0x211: // PIDAdv_2
				slotOfst ++;
			case 0x20D: // PIDAdv_1
				slotOfst ++;
			case 0x209: { // PIDAdv_0	-- { 4, "i Zone" = fD, "max I Accum" = fD, "d Filter"=fD, "error Limit"=fD }
				PIDAdvType *adv = (PIDAdvType*)ptr;
				all.add(SetAttribute(hdl, (c_Spark_kIZone_0 + slotOfst*8), &(adv->iZone), snap));
				all.add(SetAttribute(hdl, (c_Spark_kIMaxAccum_0 + slotOfst*4), &(adv->maxI), snap));
				all.add(SetAttribute(hdl, (c_Spark_kDFilter_0 + slotOfst*8), &(adv->dFilter), snap));
				all.add(SetAttribute(hdl, (c_Spark_kAllowedClosedLoopError_0 + slotOfst*4), &(adv->errLimit), snap));
				revErr = all.result();
			}
			break;

			case 0x216: // PIDModel_3
				slotOfst ++;
			case 0x212: // PIDModel_2
				slotOfst ++;
			case 0x20E: // PIDModel_1
				slotOfst ++;
			case 0x20a: { // PIDModel_0	-- cluster { 5, "kS" = fD, "kA" = fD, "kG"=fD, "kCos"=fD, "Cos Ratio"=fD }
				PIDMdlType *model = (PIDMdlType*)ptr;
				all.add(SetAttribute(hdl, (c_Spark_kS_0 + slotOfst*5), &(model->kS), snap));
				all.add(SetAttribute(hdl, (c_Spark_kA_0 + slotOfst*5), &(model->kA), snap));
				all.add(SetAttribute(hdl, (c_Spark_kG_0 + slotOfst*5), &(model->kG), snap));
				all.add(SetAttribute(hdl, (c_Spark_kCos_0 + slotOfst*5), &(model->kCos), snap));
				all.add(SetAttribute(hdl, (c_Spark_kCosRatio_0 + slotOfst*5), &(model->kCosRatio), snap));
				revErr = all.result();
			}
			break;
			case 0x225: // MAXMotionConfig_3
				slotOfst ++;
			case 0x224: // MAXMotionConfig_2
				slotOfst ++;
			case 0x223: // MAXMotionConfig_1
				slotOfst ++;
			case 0x222: { // MAXMotionConfig_0	-- cluster {5, "Cruise Velocity"=fD, "Accel Limit"=fD, "Jerk Limit"=fD, "Goal Error"=fD, "Mode"=uL}
				MAXCfgType *mmCfg = (MAXCfgType*)ptr;
				all.add(SetAttribute(hdl, (c_Spark_kMAXMotionCruiseVelocity_0 + slotOfst*5), &(mmCfg->vel), snap));
				all.add(SetAttribute(hdl, (c_Spark_kMAXMotionMaxAccel_0 + slotOfst*5), &(mmCfg->accel), snap));
				all.add(SetAttribute(hdl, (c_Spark_kMAXMotionMaxJerk_0 + slotOfst*5), &(mmCfg->jerk), snap));
				all.add(SetAttribute(hdl, (c_Spark_kMAXMotionAllowedProfileError_0 + slotOfst*5), &(mmCfg->goal), snap));
				all.add(SetAttribute(hdl, (c_Spark_kMAXMotionPositionMode_0 + slotOfst*5), &(mmCfg->mode), snap));
				revErr = all.result();
			}
			break;

			default:
			revErr = mgNotSupported;
			break;
		}
	}

	return revErr;
}




// faults and warnings: the Phoenix 6 signal for each field of MotorFaultsType or MotorWarnType, or 0
static const uint32_t kFaultSpns[8] = { // other, Motor Type, Sensor, CAN, Temp, GateDrv, Esc EEProm, Firmware
	FAULT_HARDWARE, 0, FAULT_TALONFX_MISSING_REMOTE_SENSOR, 0, FAULT_DEVICE_TEMP, FAULT_TALONFX_BRIDGE_SHORT, 0, 0};
static const uint32_t kStickyFaultSpns[8] = {
	STICKY_FAULT_HARDWARE, 0, STICKY_FAULT_TALONFX_MISSING_REMOTE_SENSOR, 0, STICKY_FAULT_DEVICE_TEMP,
	STICKY_FAULT_TALONFX_BRIDGE_SHORT, 0, 0};
static const uint32_t kWarningSpns[8] = { // Brownout, overCurrent, EscEEProm, Ext EEProm, Sensor, Stall, Has Reset, Other
	FAULT_TALONFX_BRIDGE_BROWNOUT, FAULT_TALONFX_STATOR_CURR_LIMIT, 0, 0, FAULT_TALONFX_FUSED_SENSOR_OUT_OF_SYNC, 0,
	FAULT_BOOT_DURING_ENABLE, FAULT_UNDERVOLTAGE};
static const uint32_t kStickyWarningSpns[8] = {
	STICKY_FAULT_TALONFX_BRIDGE_BROWNOUT, STICKY_FAULT_TALONFX_STATOR_CURR_LIMIT, 0, 0,
	STICKY_FAULT_TALONFX_FUSED_SENSOR_OUT_OF_SYNC, 0, STICKY_FAULT_BOOT_DURING_ENABLE, STICKY_FAULT_UNDERVOLTAGE};

// Eight Booleans from the signals that have one (the others are false)
static int32 ReadFlags(const CTREDevice *dev, const uint32_t (&spns)[8], LVBoolean *flags) {
	uint32_t wanted[8];
	double values[8];
	uint32_t n = 0;
	for(int i = 0; i < 8; i++)
		if(spns[i])
			wanted[n++] = spns[i];
	int32 err = ReadSignals(dev, n, wanted, values);
	n = 0;
	for(int i = 0; i < 8; i++)
		flags[i] = err == OK && spns[i] && values[n++] != 0;
	return err;
}

// One fetch of the device's configs serves every config a property writes (a cluster such as PIDF gains
// writes several), as for a read
extern "C" int32 LV_CTREPhoenixSetAttribute(CTREDevice *hdl, int32 id, void *ptr) {
	ConfigSnapshot snap;
	return SetAttribute(hdl, id, ptr, &snap);
}

// One status signal into a float32 property
static int32 ReadFloat(const CTREDevice *dev, uint32_t spn, void *ptr) {
	double value = 0;
	int32 err = ReadSignals(dev, 1, &spn, &value);
	*(float32*)ptr = static_cast<float32>(value);
	return err;
}

// One status signal compared with a value into a Boolean property
static int32 ReadIs(const CTREDevice *dev, uint32_t spn, double is, void *ptr) {
	double value = 0;
	int32 err = ReadSignals(dev, 1, &spn, &value);
	*(uInt8*)ptr = err == OK && value == is;
	return err;
}

static int32 GetAttribute(CTREDevice *hdl, int32 id, void *ptr, ConfigSnapshot *snap) {
	int32 revErr = OK;

	if(!hdl || !ptr || id < 0) {
		DbgPrintf("failed ");
		return mgArgErr; // need to map
	}
	if(id >= kCTRENativeBase) {
		const CTRENativeProp *prop = FindNative(id);
		return prop ? GetNative(hdl, *prop, ptr, snap) : mgNotSupported;
	}

	// this property directly maps to a REV property, so use the above table
	if(id <= kDetachedEncoderDeviceID ) { // better with a sentinel
		DbgPrintf("get id %d", id);

		// for valid propID, the encoded ID and CAN bus come from the refnum's session and the spn from
		// the table: a config read with c_ctre_phoenix6_get_configs, or a status signal
		const private_parameter_table_entry_t &param = paramInfo[id];
		if(param.type == kUnused || param.spn == 0) {
			// no Phoenix 6 equivalent
			DbgPrintf("get default or unused");
			return mgNotSupported;
		}
		if(IsHardLimitMode(id))
			return ReadHardLimitMode(hdl, id, (uInt32*)ptr, snap);
		double value = 0;
		revErr = ReadSpn(hdl, param.spn, &value, snap);
		if(revErr == OK && id == c_Spark_kClosedLoopControlSensor) {
			if(value != kPhoenixRotorSensor)
				return mgNotSupported;
			value = kLVMainEncoder;
		}
		if(revErr == OK && id == c_Spark_kControlType) {
			int type = LVControlType(static_cast<int>(value));
			if(type < 0)
				return mgNotSupported;
			value = type;
		}
		if(revErr == OK)
			ToLV(param.type, value, ptr);
		DbgPrintf("get spn %u %f", param.spn, value);
	}
	else { // property wraps other function calls or aggregates multiple properties into a cluster

	int32 slotOfst = 0;
	Compound all;


	DbgPrintf("get compount %d ", id);
	switch(static_cast<int32>(id)) {
		case 0x200: { // VoltageCompensation -- Spark Voltage Compensation.ctl
			vCompType *vc = (vCompType*)ptr;
			all.add(GetAttribute(hdl, c_Spark_kVoltageCompensationMode, &(vc->mode), snap));
			all.add(GetAttribute(hdl, c_Spark_kCompensatedNominalVoltage, &(vc->nominal), snap));
			revErr = all.result();
		}
		break;

		case 0x201: // MotorOutputCurrent
		// the motor's (stator) current, as a SPARK's output current; 1780 is the supply current
			revErr = ReadFloat(hdl, PRO_SUPPLY_AND_TEMP_STATOR_CURRENT, ptr);
		break;

		case 0x202: // MotorTemperature
		 // 1782 signal
			revErr = ReadFloat(hdl, PRO_SUPPLY_AND_TEMP_DEVICE_TEMP, ptr);
			break;

		case 0x203: // MotorBusVoltage
			revErr = ReadFloat(hdl, PRO_SUPPLY_AND_TEMP_SUPPLY_VOLTAGE, ptr);
			break;

		case 0x204: // MotorAppliedOutput
		// the duty cycle applied, like a SPARK's applied output
			revErr = ReadFloat(hdl, PRO_MOTOR_OUTPUT_DUTY_CYCLE, ptr);
		break;

		case 0x205: {// FollowerModeInfo	-- cluster {2, "Leader CAN ID"=uL, "Inverted"=bool}
			// the last one set through this refnum: Phoenix 6 doesn't report a follower's leader
			*(followType*)ptr = hdl->follow;
		}
		break;


		// REV pidf slots are 8 propIds apart, different from LV attrIDs
		case 0x213: // PIDF_3
			slotOfst ++;
		case 0x20f: // PIDF_2
			slotOfst ++;
		case 0x20b: // PIDF_1
			slotOfst ++;
		case 0x207: { // PIDF_0	-- cluster { 4, "kP" = fD, "kI" = fD, "kD"=fD, "kF"=fD }
			PIDFType *tune = (PIDFType*)ptr;
			all.add(GetAttribute(hdl, (c_Spark_kP_0 + slotOfst*8), &(tune->kP), snap));
			all.add(GetAttribute(hdl, (c_Spark_kI_0 + slotOfst*8), &(tune->kI), snap));
			all.add(GetAttribute(hdl, (c_Spark_kD_0 + slotOfst*8), &(tune->kD), snap));
			all.add(GetAttribute(hdl, (c_Spark_kV_0 + slotOfst*8), &(tune->kF), snap));
			// the Talon's gains in a SPARK's velocity-loop units (the CAN Motor property's)
			tune->kP /= kTalonPerSparkP;
			tune->kI /= kTalonPerSparkI;
			tune->kD /= kTalonPerSparkD;
			tune->kF /= kTalonPerSparkF;
			revErr = all.result();
		}
		break;

		case 0x214: // PIDOutRng_3
			slotOfst ++;
		case 0x210: // PIDOutRng_2
			slotOfst ++;
		case 0x20C: // PIDOutRng_1
			slotOfst ++;
		case 0x208: { // PIDOutRng_0	-- cluster { 2, "min" = fD, "max" = fD }
			PIDRngType *rng = (PIDRngType*)ptr;
			all.add(GetAttribute(hdl, (c_Spark_kOutputMin_0 + slotOfst*8), &(rng->min), snap));
			all.add(GetAttribute(hdl, (c_Spark_kOutputMax_0 + slotOfst*8), &(rng->max), snap));
			revErr = all.result();
		}
		break;

		case 0x215: // PIDAdv_3
			slotOfst ++;
		case 0x211: // PIDAdv_2
			slotOfst ++;
		case 0x20D: // PIDAdv_1
			slotOfst ++;
		case 0x209: { // PIDAdv_0	-- { 4, "i Zone" = fD, "max I Accum" = fD, "d Filter"=fD, "error Limit"=fD }
			PIDAdvType *adv = (PIDAdvType*)ptr;
			all.add(GetAttribute(hdl, (c_Spark_kIZone_0 + slotOfst*8), &(adv->iZone), snap));
			all.add(GetAttribute(hdl, (c_Spark_kIMaxAccum_0 + slotOfst*4), &(adv->maxI), snap));
			all.add(GetAttribute(hdl, (c_Spark_kDFilter_0 + slotOfst*8), &(adv->dFilter), snap));
			all.add(GetAttribute(hdl, (c_Spark_kAllowedClosedLoopError_0 + slotOfst*4), &(adv->errLimit), snap));
			revErr = all.result();
		}
		break;

		case 0x216: // PIDModel_3
			slotOfst ++;
		case 0x212: // PIDModel_2
			slotOfst ++;
		case 0x20E: // PIDModel_1
			slotOfst ++;
		case 0x20a: { // PIDModel_0	-- cluster { 5, "kS" = fD, "kA" = fD, "kG"=fD, "kCos"=fD, "Cos Ratio"=fD }
			PIDMdlType *model = (PIDMdlType*)ptr;
			all.add(GetAttribute(hdl, (c_Spark_kS_0 + slotOfst*5), &(model->kS), snap));
			all.add(GetAttribute(hdl, (c_Spark_kA_0 + slotOfst*5), &(model->kA), snap));
			all.add(GetAttribute(hdl, (c_Spark_kG_0 + slotOfst*5), &(model->kG), snap));
			all.add(GetAttribute(hdl, (c_Spark_kCos_0 + slotOfst*5), &(model->kCos), snap));
			all.add(GetAttribute(hdl, (c_Spark_kCosRatio_0 + slotOfst*5), &(model->kCosRatio), snap));
			revErr = all.result();
		}
		break;

		case 0x217: // EncoderPositionValue
		// 1786 signal or 1790 or maybe 1847: the mechanism's position, as TalonFX get_position
			revErr = ReadFloat(hdl, PRO_POS_AND_VEL_POSITION, ptr);
		break;

		case 0x218: // EncoderVelocityValue
			// in RPM, as a SPARK reports it (the CAN Motor property's unit); Phoenix 6 reports rotations per second
			revErr = ReadFloat(hdl, PRO_POS_AND_VEL_VELOCITY, ptr);
			*(float32*)ptr *= 60;
		break;

		case 0x22B: // DutyCyclePositionValue
		case 0x22C: // DutyCycleVelocityValue
		// a CANcoder's position (1953) and velocity (1952) are its own device's signals
			revErr = mgNotSupported;
		break;

		case 0x219: // LimitSwitchFwdValue
		// 1773: ClosedToGround (0) or Open (1)
			revErr = ReadLimitReached(hdl, FORWARD_LIMIT, CONFIG_FORWARD_LIMIT_TYPE, ptr, snap);
		break;

		case 0x21a: // LimitSwitchRevValue
		// 1774
			revErr = ReadLimitReached(hdl, REVERSE_LIMIT, CONFIG_REVERSE_LIMIT_TYPE, ptr, snap);
		break;

		case 0x21b: // SoftLimitForwardValue
		// the soft limit fault (1942 is the forward soft limit's threshold)
			revErr = ReadIs(hdl, FAULT_TALONFX_FORWARD_SOFT_LIMIT, 1, ptr);
		break;

		case 0x21c: // SoftLimitReverseValue
		// 1943
			revErr = ReadIs(hdl, FAULT_TALONFX_REVERSE_SOFT_LIMIT, 1, ptr);
		break;

		case 0x21d: // AnalogPositionValue
		case 0x21e: // AnalogVelocityValue
		case 0x21f: // AnalogVoltageValue
		// ctre phoenix doesn't support
			revErr = mgNotSupported;
		break;

		case 0x220: // AltEncoderPositionValue
		case 0x221: // AltEncoderVelocityValue
		// a Talon FX has no alternate encoder (a CANdi's quadrature input, 2427, is its own device's)
			revErr = mgNotSupported;
		break;

		case 0x225: // MAXMotionConfig_3
			slotOfst ++;
		case 0x224: // MAXMotionConfig_2
			slotOfst ++;
		case 0x223: // MAXMotionConfig_1
			slotOfst ++;
		case 0x222: { // MAXMotionConfig_0	-- cluster {5, "Cruise Velocity"=fD, "Accel Limit"=fD, "Jerk Limit"=fD, "Goal Error"=fD, "Mode"=uL}
			MAXCfgType *mmCfg = (MAXCfgType*)ptr;
			all.add(GetAttribute(hdl, (c_Spark_kMAXMotionCruiseVelocity_0 + slotOfst*5), &(mmCfg->vel), snap));
			all.add(GetAttribute(hdl, (c_Spark_kMAXMotionMaxAccel_0 + slotOfst*5), &(mmCfg->accel), snap));
			all.add(GetAttribute(hdl, (c_Spark_kMAXMotionMaxJerk_0 + slotOfst*5), &(mmCfg->jerk), snap));
			all.add(GetAttribute(hdl, (c_Spark_kMAXMotionAllowedProfileError_0 + slotOfst*5), &(mmCfg->goal), snap));
			all.add(GetAttribute(hdl, (c_Spark_kMAXMotionPositionMode_0 + slotOfst*5), &(mmCfg->mode), snap));
			revErr = all.result();
		}
		break;

		case 0x226: // MotorFaults	-- other, Motor Type, Sensor, CAN, Temp, GateDrv, Esc EEProm, Firmware
			revErr = ReadFlags(hdl, kFaultSpns, &((MotorFaultsType*)ptr)->other);
		break;
		case 0x227: // MotorStickyFaults -- "<vilib>:REV Custom Controls\Spark Faults2.ctl"
			revErr = ReadFlags(hdl, kStickyFaultSpns, &((MotorFaultsType*)ptr)->other);
		break;

		case 0x228: // MotorWarnings -- Brownout, overCurrent, EscEEProm, Ext EEProm, Sensor, Stall, Has Reset, Other
			revErr = ReadFlags(hdl, kWarningSpns, &((MotorWarnType*)ptr)->brown);
		break;

		case 0x229: // MotorStickyWarnings -- Brownout, overCurrent, EscEEProm, Ext EEProm, Sensor, Stall, Has Reset, Other
			revErr = ReadFlags(hdl, kStickyWarningSpns, &((MotorWarnType*)ptr)->brown);
		break;

		case 0x22A: { // MotorDetails	-- CANID, MajorVers, MinorVers, Type, InputMode, ProdID, kV, PolePairs, CommutationAdv
			MotorDetailsType *details = (MotorDetailsType*)ptr;
			*details = MotorDetailsType();
			all.add(GetAttribute(hdl, c_Spark_kCANID, &(details->can), snap));
			all.add(GetAttribute(hdl, c_Spark_kDeviceMajorVersion, &(details->major), snap));
			all.add(GetAttribute(hdl, c_Spark_kDeviceMinorVersion, &(details->minor), snap));
			all.add(GetAttribute(hdl, c_Spark_kMotorType, &(details->type), snap));
			all.add(GetAttribute(hdl, c_Spark_kInputMode, &(details->mode), snap));
			all.add(GetAttribute(hdl, c_Spark_kProductId, &(details->prod), snap));
			all.add(GetAttribute(hdl, c_Spark_kMotorKv, &(details->kV), snap));
			all.add(GetAttribute(hdl, c_Spark_kPolePairs, &(details->pairs), snap));
			all.add(GetAttribute(hdl, c_Spark_kCommutationAdvance, &(details->adv), snap));
			revErr = all.result();
		}
		break;
		default:
		// debugprintf or other, and return error ???
		revErr = mgNotSupported;
		break;
		}
	}

	return revErr;
}

extern "C" int32 LV_CTREPhoenixGetAttribute(CTREDevice *hdl, int32 id, void *ptr) {
	ConfigSnapshot snap;
	return GetAttribute(hdl, id, ptr, &snap);
}

// A CTRE Talon's functions for the CAN Motor property node class (FRC_CANMotorLV), which TalonFX_open.vi
// and TalonFXS_open.vi register
static int32 MotorGetAttribute(void *session, int32 id, void *value) {
	return LV_CTREPhoenixGetAttribute(static_cast<CTREDevice *>(session), id, value);
}

static int32 MotorSetAttribute(void *session, int32 id, void *value) {
	return LV_CTREPhoenixSetAttribute(static_cast<CTREDevice *>(session), id, value);
}

extern "C" uintptr_t LV_CTREPhoenixMotorOps(void) {
	static const CANMotorOps ops = {MotorGetAttribute, MotorSetAttribute};
	return reinterpret_cast<uintptr_t>(&ops);
}
}


#if defined(_WIN32) && !defined(_WIN64)
#pragma pack(pop)
#endif
