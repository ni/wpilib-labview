#include <extcode.h>
#include <string.h>
#include <wpi/nt/ntcore_c_types.h>
#include <wpi/nt/ntcore_c.h>
#include <wpi/util/string.h>
#include "mrclib/MrcLibTypes.h"
#include "mrclib/DsComms.h"
#include "mrclib/DsCommsControl.h"

#ifdef _WIN32
#define EXPORT_FUNC __declspec(dllexport) __cdecl
#ifndef _WIN64
#pragma pack(push, 1)
#endif
#elif defined(__linux__) || defined(__APPLE__)
#define EXPORT_FUNC
#else
#error "Unsupported platform"
#endif

#define MRC_String struct WPI_String
#define MRC_FreeString WPI_FreeString

// On a Systemcore robot, the LabVIEW on its desktop (the IDE) runs with systemcore-labview's
// robot-claim.so preloaded. Only one robot program runs at a time: the first to connect to the
// robot's system server (MrcLib's MainRobotApp client) has the place until that connection closes,
// and MrcLib has no call that gives it back, so the IDE kept it after its robot code stopped and a
// deployed program couldn't start. systemcore_robot_claim_release() closes the IDE's connections to
// the system server and refuses new ones; systemcore_robot_claim_allow() lets its clients connect
// again. Anywhere else (the deployed program's LabVIEW, desktops) the functions aren't there.
#if defined(__linux__)
#include <dlfcn.h>
static void CallRobotClaim(const char* name)
{
	void (*fn)(void) = (void (*)(void))dlsym(RTLD_DEFAULT, name);
	if (fn) {
		fn();
	}
}
#else
static void CallRobotClaim(const char*)
{
}
#endif

extern "C"
{

void EXPORT_FUNC LV_MRCStringToLVString(MRC_String* mrcString, LStrHandle valueHandle);
void EXPORT_FUNC LV_MRCStringToLVString(MRC_String* mrcString, LStrHandle valueHandle)
    {
        // intended for dealing with return values from MRCLib.
        // semantics are that return string is allocated and we need to copy to LV types, and free MRC allocation
        DSSetHandleSize((void*)valueHandle, mrcString->len - 1 + sizeof(LStr));
        (*(valueHandle))->cnt = mrcString->len;
        strncpy((char*)(*(valueHandle))->str, mrcString->str, mrcString->len);
        MRC_FreeString(mrcString);
    }


// Semantics are that we are wanting to share a string with MRC. They will not keep a pointer to it, but will either make
// their own copy which they own or they will reference during the call.
// We can either allocate a temp, and copy LV to temp, then pass it to them and call a cleanup on the temp,
// OR we can point to the LVString with the assumption that our VIs do not branch around and modify it while they are lookingMRC_Status
void EXPORT_FUNC LV_LVStringToMRCString(LStrHandle valueHandle, MRC_String* mrcString);
void EXPORT_FUNC LV_LVStringToMRCString(LStrHandle valueHandle, MRC_String* mrcString)
    {
        if(valueHandle) {
            mrcString->len = (*(valueHandle))->cnt;
            mrcString->str = (const char*)(*(valueHandle))->str;
        }
        else {
            mrcString->len = 0;
            mrcString->str = 0;
        }
    }

static Occurrence gMRCOccurrence = kNonOccurrence;

void MRC_CALLCONV LV_DSCallback(void);
void MRC_CALLCONV LV_DSCallback(void) {

	if(gMRCOccurrence != kNonOccurrence) {
		(void)Occur(gMRCOccurrence);
	}
}

MRC_Status EXPORT_FUNC LV_InstallDSCallback(Occurrence occurrence);
MRC_Status EXPORT_FUNC LV_InstallDSCallback(Occurrence occurrence)
{
	MRC_Status status = MRC_DsComms_SetNewDataCallback(LV_DSCallback);
	gMRCOccurrence = occurrence;
	return status;
}

// The Unreserve callback of LV_CodeStartMessage's node: the robot code stopped
MgErr EXPORT_FUNC LV_CodeStartCleanupProc(InstanceDataPtr *inst);
MgErr EXPORT_FUNC LV_CodeStartCleanupProc(InstanceDataPtr *inst)
{
	DbgPrintf("cleanup Code Start");
	MRC_Status status = MRC_DsCommsControl_SetHasUserCode(0);
	status = MRC_DsComms_SetNewDataCallback(nullptr);
	CallRobotClaim("systemcore_robot_claim_release");
	return status == MRC_STATUS_SUCCESS ? noErr : status;
}

// this dummy call exists so that we will call the cleanup also in this lib
MgErr EXPORT_FUNC LV_CodeStartMessage();
MgErr EXPORT_FUNC LV_CodeStartMessage()
{
	DbgPrintf("Code Start");
	CallRobotClaim("systemcore_robot_claim_allow");
	return noErr;
}


} // extern "C"

#if defined(_WIN32) && !defined(_WIN64)
#pragma pack(pop)
#endif
