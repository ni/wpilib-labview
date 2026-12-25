/*
 * REV's C API, loaded the first time it's called. REVLibDriver links against the HAL and other
 * WPILib libraries, which only the wpilib add-on has, so it loads only once the HAL is loaded.
 * LabVIEW loads a Call Library Function Node's library when it loads the VI, in no fixed order:
 * VIs that called REVLibDriver directly were broken whenever it came first. REVlib's VIs call
 * these functions instead, which have REV's names and prototypes (REVLibFunctions.inc, generated
 * by scripts/rev_wrappers.py). By the first call, SPARK Open Brushless.vi has initialized the HAL.
 *
 * Before REVLibDriver, this loads the libraries REVLibDriver loads by name while it runs:
 * REVLibWpi (c_REVLib_RunDaemon) and, on desktops, spark_flex_sim (REV's simulated SPARK firmware,
 * which c_Spark_Create loads). Windows doesn't find them in REVLibDriver's folder that way:
 * REVLib then dereferenced the null it got back, or aborted LabVIEW. It aborts without the
 * firmware anywhere, so on a desktop REV doesn't build it for (Linux arm64), REV isn't loaded.
 *
 * If REV's libraries can't be loaded, a function returns kHALError (the HAL isn't loaded) or
 * kError, c_REVLib_ErrorFromCode returns why, and the next call tries again. A function
 * REVLibDriver doesn't have returns kNotImplemented.
 */
#include <atomic>
#include <cstdio>
#include <mutex>
#include <set>
#include <string>

#include <rev/CANSparkDriver.h>
#include <rev/REVLibDaemon.h>

#ifdef _WIN32
#include <windows.h>
#else
#include <dlfcn.h>
#include <unistd.h>
#endif

namespace {

// rev::REVLibError's values
constexpr c_REVLib_ErrorCode kError = 1;
constexpr c_REVLib_ErrorCode kNotImplemented = 3;
constexpr c_REVLib_ErrorCode kHALError = 4;

#if defined(_WIN32)
const char *const kHal = "wpiHal.dll";
const char *const kDriver = "REVLibDriver.dll";
const char *const kWpiDriver = "REVLibWpi.dll";
const char *const kSimFirmware = "spark_flex_sim.dll";
#elif defined(__APPLE__)
const char *const kHal = "libwpiHal.dylib";
const char *const kDriver = "libREVLibDriver.dylib";
const char *const kWpiDriver = "libREVLibWpi.dylib";
const char *const kSimFirmware = "libspark_flex_sim.dylib";
#else
const char *const kHal = "libwpiHal.so";
const char *const kDriver = "libREVLibDriver.so";
const char *const kWpiDriver = "libREVLibWpi.so";
const char *const kSimFirmware = "libspark_flex_sim.so";
#endif

std::mutex loading;
void *driver = nullptr;  // REVLibDriver, once loaded
std::string failure;     // why it couldn't be
std::set<std::string> reported;

void Report(const std::string &message) {
	if (reported.insert(message).second)
		std::fprintf(stderr, "FRC_REVLibLV: %s\n", message.c_str());
}

#ifdef _WIN32
std::wstring Widen(const std::string &s) {
	return std::wstring(s.begin(), s.end());  // the file names are ASCII
}

std::wstring Folder() {
	HMODULE self = NULL;
	wchar_t path[MAX_PATH];
	if (!GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS | GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,
	                        reinterpret_cast<LPCWSTR>(&Report), &self))
		return L"";
	DWORD n = GetModuleFileNameW(self, path, MAX_PATH);
	if (!n || n >= MAX_PATH)
		return L"";
	std::wstring folder(path, n);
	return folder.substr(0, folder.find_last_of(L'\\') + 1);
}

[[maybe_unused]] bool Exists(const char *name) {
	return GetFileAttributesW((Folder() + Widen(name)).c_str()) != INVALID_FILE_ATTRIBUTES;
}

void *Load(const char *name, std::string *why) {
	HMODULE lib = LoadLibraryExW((Folder() + Widen(name)).c_str(), NULL, LOAD_WITH_ALTERED_SEARCH_PATH);
	if (!lib)
		*why = std::string(name) + ": error " + std::to_string(GetLastError());
	return lib;
}

void *Symbol(void *lib, const char *name) {
	return reinterpret_cast<void *>(GetProcAddress(static_cast<HMODULE>(lib), name));
}

bool HalLoaded() {
	return GetModuleHandleA(kHal) != NULL;
}
#else
std::string Folder() {
	Dl_info info;
	if (!dladdr(reinterpret_cast<void *>(&Report), &info) || !info.dli_fname)
		return "";
	std::string path(info.dli_fname);
	size_t slash = path.find_last_of('/');
	return slash == std::string::npos ? "" : path.substr(0, slash + 1);
}

[[maybe_unused]] bool Exists(const char *name) {
	return access((Folder() + name).c_str(), F_OK) == 0;
}

void *Load(const char *name, std::string *why) {
	void *lib = dlopen((Folder() + name).c_str(), RTLD_NOW | RTLD_LOCAL);
	if (!lib) {
		const char *error = dlerror();
		*why = error ? error : name;
	}
	return lib;
}

void *Symbol(void *lib, const char *name) {
	return dlsym(lib, name);
}

bool HalLoaded() {
	void *hal = dlopen(kHal, RTLD_NOW | RTLD_NOLOAD);
	if (hal)
		dlclose(hal);
	return hal != nullptr;
}
#endif

// REVLibDriver's function name, or null with the error code to return
void *RevSymbol(const char *name, c_REVLib_ErrorCode *err) {
	std::lock_guard<std::mutex> lock(loading);
	if (!driver) {
		std::string why;
#ifdef FRC_SYSTEMCORE
		// The robot has real SPARKs: REV doesn't build spark_flex_sim for it
		bool helpers = Load(kWpiDriver, &why);
#else
		// A desktop simulates SPARKs, and c_Spark_Create aborts LabVIEW without spark_flex_sim, which REV
		// doesn't build for every desktop (Linux arm64)
		bool helpers = Load(kWpiDriver, &why);
		if (helpers && !Exists(kSimFirmware)) {
			why = std::string("REV doesn't simulate SPARKs on this platform: no ") + kSimFirmware;
			helpers = false;
		}
		helpers = helpers && Load(kSimFirmware, &why);
#endif
		driver = helpers ? Load(kDriver, &why) : nullptr;
		if (!driver) {
			bool hal = HalLoaded();
			*err = hal ? kError : kHALError;
			failure = hal ? "REVLib couldn't be loaded (" + why + ")"
			              : "REVLib needs WPILib's HAL, which isn't loaded yet: open the SPARK with SPARK Open "
			                "Brushless.vi, which initializes it (" + why + ")";
			Report(failure);
			return nullptr;
		}
		failure.clear();
	}
	void *sym = Symbol(driver, name);
	if (!sym) {
		*err = kNotImplemented;
		Report(std::string("REVLibDriver doesn't have ") + name);
	}
	return sym;
}

void RevSetStatus(c_REVLib_ErrorCode *status, c_REVLib_ErrorCode err) {
	if (status)
		*status = err;
}

// What c_REVLib_ErrorFromCode returns when it can't be called: a copy per thread, which stays valid
// while the caller copies it
const char *RevFailureMessage(c_REVLib_ErrorCode) {
	thread_local std::string message;
	std::lock_guard<std::mutex> lock(loading);
	message = failure.empty() ? "REVLibDriver doesn't have c_REVLib_ErrorFromCode" : failure;
	return message.c_str();
}

}  // namespace

#define REV_FORWARD(ret, name, params, args, failed)                          \
	extern "C" ret name params {                                              \
		using Fn = ret(*) params;                                             \
		static std::atomic<Fn> rev_cache{nullptr};                            \
		Fn rev_fn = rev_cache.load(std::memory_order_acquire);                \
		if (!rev_fn) {                                                        \
			c_REVLib_ErrorCode rev_err = 0;                                   \
			rev_fn = reinterpret_cast<Fn>(RevSymbol(#name, &rev_err));        \
			if (!rev_fn)                                                      \
				return failed;                                                \
			rev_cache.store(rev_fn, std::memory_order_release);               \
		}                                                                     \
		return rev_fn args;                                                   \
	}

#define REV_FORWARD_VOID(name, params, args)                                  \
	extern "C" void name params {                                             \
		using Fn = void(*) params;                                            \
		static std::atomic<Fn> rev_cache{nullptr};                            \
		Fn rev_fn = rev_cache.load(std::memory_order_acquire);                \
		if (!rev_fn) {                                                        \
			c_REVLib_ErrorCode rev_err = 0;                                   \
			rev_fn = reinterpret_cast<Fn>(RevSymbol(#name, &rev_err));        \
			if (!rev_fn)                                                      \
				return;                                                       \
			rev_cache.store(rev_fn, std::memory_order_release);               \
		}                                                                     \
		rev_fn args;                                                          \
	}

#include "REVLibFunctions.inc"
