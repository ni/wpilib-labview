// FRC_CTRELibLV: the CTRELib add-on's attribute wrappers, for a property node class over Phoenix 6
// devices like REVlib's SPARK class (FRC_REVLibLV). Not implemented yet: every attribute returns
// mgNotSupported. No VI calls these yet; the CTRELib VIs call CTRE_PhoenixTools directly.
//
// A first draft that maps the attribute IDs (src/common/FRCPropIDs.h, CTREPropIDs) to Phoenix 6
// signals is in git history (commit f32fcdf). Phoenix 6's C API headers are in CTRE's Maven
// artifact com.ctre.phoenix6:tools (headers classifier).

#include <stdint.h>
#include "extcode.h"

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