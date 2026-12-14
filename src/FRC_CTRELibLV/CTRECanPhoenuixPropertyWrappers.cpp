// FRC_CTRELibLV: the CTRELib add-on's helpers around Phoenix 6's C API (CTRE_PhoenixTools), which
// the CTRELib VIs otherwise call directly.
//
// LV_CTREStackCallback: c_ctre_phoenix6_report_error takes a callback that returns the call stack
// (and crashes without one), which LabVIEW can't create. This returns a callback that returns its
// param, so a VI passes its call chain as param and this function's result as the callback.
//
// LV_CTRETalonGetAttribute and LV_CTRETalonSetAttribute are for a property node class over Phoenix 6
// devices like REVlib's SPARK class (FRC_REVLibLV). Not implemented yet: every attribute returns
// mgNotSupported. A first draft that maps the attribute IDs (src/common/FRCPropIDs.h, CTREPropIDs)
// to Phoenix 6 signals is in git history (commit f32fcdf). Phoenix 6's C API headers are in CTRE's
// Maven artifact com.ctre.phoenix6:tools (headers classifier).

#include <stdint.h>
#include "extcode.h"

static const char *ReturnParam(void *param, int skipFrames) {
	(void)skipFrames;
	return param ? static_cast<const char *>(param) : "";
}

extern "C" uintptr_t LV_CTREStackCallback(void) {
	return reinterpret_cast<uintptr_t>(&ReturnParam);
}

extern "C" int32 LV_CTRETalonSetAttribute(void *hdl, int32 id, void *ptr) {
	(void)hdl;
	(void)id;
	(void)ptr;
	return mgNotSupported;
}

extern "C" int32 LV_CTRETalonGetAttribute(void *hdl, int32 id, void *ptr) {
	(void)hdl;
	(void)id;
	(void)ptr;
	return mgNotSupported;
}