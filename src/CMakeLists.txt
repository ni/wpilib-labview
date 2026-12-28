# Builds the native shim libraries that the add-ons' VIs call:
#   FRC_NetworkTablesLV  (wpilib add-on)  NetworkTables, MrcLib, and data log wrappers
#   FRC_CANMotorLV       (wpilib add-on)  CAN Motor property nodes, for any vendor's registered motor
#   FRC_REVLibLV         (REVlib add-on)  REV's C API, loaded when first called, and SPARK
#                                         configuration parameter wrappers
#   FRC_CTRELibLV        (CTRELib add-on) Phoenix 6 property node wrappers
#
# Configure with -DDEPS=build/deps/<platform>, filled by
# `python scripts/fetch_natives.py --build-deps <platform>`; scripts/build-shims.sh does both.
# The libraries install to <prefix>/<add-on>/1/resource/.
cmake_minimum_required(VERSION 3.20)
project(wpilib_labview_shims LANGUAGES C CXX)

set(DEPS "" CACHE PATH "Headers and link libraries from fetch_natives.py --build-deps")
if(NOT IS_DIRECTORY "${DEPS}/include" OR NOT IS_DIRECTORY "${DEPS}/lib")
  message(FATAL_ERROR "Set DEPS to build/deps/<platform> (see scripts/fetch_natives.py --build-deps)")
endif()

set(CMAKE_C_STANDARD 11)
set(CMAKE_CXX_STANDARD 17)
set(CMAKE_POSITION_INDEPENDENT_CODE ON)

if(MSVC)
  add_compile_definitions(_CRT_SECURE_NO_WARNINGS)
  # Same warnings NI's build turned off for these sources
  add_compile_options(/wd4005 /wd4244 /wd4267 /wd4985 /wd4996)
elseif(CMAKE_SYSTEM_NAME STREQUAL "Linux")
  add_compile_options(-Wno-psabi)
endif()

# A library from DEPS/lib, or empty if this platform doesn't have it
function(find_dep var name)
  find_library(${var} NAMES ${name} PATHS "${DEPS}/lib" NO_DEFAULT_PATH NO_CMAKE_FIND_ROOT_PATH)
endfunction()

# A shared library exporting exactly the functions in <dir>/<name>.exports
function(lv_shim name dir addon)
  add_library(${name} SHARED ${ARGN})
  target_include_directories(${name} PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}/cintools" "${DEPS}/include")

  file(STRINGS "${CMAKE_CURRENT_SOURCE_DIR}/${dir}/${name}.exports" lines)
  list(FILTER lines EXCLUDE REGEX "^[ \t]*(\\[.*)?$")
  list(TRANSFORM lines STRIP)
  set(exports "${CMAKE_CURRENT_BINARY_DIR}/${name}.exports")
  if(WIN32)
    list(JOIN lines "\n  " body)
    file(WRITE "${exports}.def" "EXPORTS\n  ${body}\n")
    target_sources(${name} PRIVATE "${exports}.def" "${CMAKE_CURRENT_SOURCE_DIR}/common/lvapi_win.c")
  elseif(APPLE)
    list(TRANSFORM lines PREPEND "_")
    list(JOIN lines "\n" body)
    file(WRITE "${exports}.txt" "${body}\n")
    # LabVIEW's functions come from the process that loads the library
    target_link_options(${name} PRIVATE -undefined dynamic_lookup
                        "LINKER:-exported_symbols_list,${exports}.txt")
    set_target_properties(${name} PROPERTIES INSTALL_RPATH "@loader_path" BUILD_WITH_INSTALL_RPATH ON
                          INSTALL_NAME_DIR "@rpath")
  else()
    list(JOIN lines ";\n    " body)
    file(WRITE "${exports}.map" "{\n  global:\n    ${body};\n  local: *;\n};\n")
    target_link_options(${name} PRIVATE "LINKER:--version-script=${exports}.map")
    # Find the libraries next to this one in the add-on's resource folder
    set_target_properties(${name} PROPERTIES INSTALL_RPATH "$ORIGIN" BUILD_WITH_INSTALL_RPATH ON)
  endif()

  install(TARGETS ${name}
          RUNTIME DESTINATION "${addon}/1/resource"
          LIBRARY DESTINATION "${addon}/1/resource")
endfunction()

lv_shim(FRC_NetworkTablesLV FRC_NetworkTablesLV wpilib
        FRC_NetworkTablesLV/NT4Shim.c
        FRC_NetworkTablesLV/MRCShims.cpp)
find_dep(NTCOREFFI ntcoreffi)
find_dep(MRCLIB MrcLib)
if(NOT NTCOREFFI OR NOT MRCLIB)
  message(FATAL_ERROR "ntcoreffi or MrcLib is missing from ${DEPS}/lib")
endif()
target_link_libraries(FRC_NetworkTablesLV PRIVATE "${NTCOREFFI}" "${MRCLIB}" ${CMAKE_DL_LIBS})
if(WIN32)
  target_link_libraries(FRC_NetworkTablesLV PRIVATE ws2_32)
endif()

# The CAN Motor property node class's functions, which call the vendor of each registered motor
lv_shim(FRC_CANMotorLV FRC_CANMotorLV wpilib
        FRC_CANMotorLV/CANMotor.cpp)
target_include_directories(FRC_CANMotorLV PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}/common")

lv_shim(FRC_REVLibLV FRC_REVLibLV REVlib
        FRC_REVLibLV/REVCanSparkPropertyWrappers.cpp FRC_REVLibLV/REVLibLoader.cpp)
target_include_directories(FRC_REVLibLV PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}/FRC_REVLibLV/include"
                           "${CMAKE_CURRENT_SOURCE_DIR}/common")
# Loads REVLibDriver when it's first called (REVLibLoader.cpp), so it links to nothing of REV's
target_link_libraries(FRC_REVLibLV PRIVATE ${CMAKE_DL_LIBS})
if(FRC_SYSTEMCORE)
  # Real SPARKs: no simulated firmware to load
  target_compile_definitions(FRC_REVLibLV PRIVATE FRC_SYSTEMCORE)
endif()

# Loads CTRE_PhoenixTools at run time from its own folder, so it links to nothing of CTRE's; it
# uses REV's headers for the SPARK property IDs that CTRELib's property nodes share
lv_shim(FRC_CTRELibLV FRC_CTRELibLV CTRELib
        FRC_CTRELibLV/CTRECanPhoenuixPropertyWrappers.cpp)
target_include_directories(FRC_CTRELibLV PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}/FRC_CTRELibLV/include"
                           "${CMAKE_CURRENT_SOURCE_DIR}/common")
target_link_libraries(FRC_CTRELibLV PRIVATE ${CMAKE_DL_LIBS})
