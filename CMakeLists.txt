cmake_minimum_required(VERSION 3.20)
project(DemonlistTracker LANGUAGES CXX)

if(NOT WIN32)
    message(FATAL_ERROR "The native console requires Windows and the Windows SDK.")
endif()

add_executable(demonlist-console
    native/main.cpp
    native/common.cpp
    native/browser.cpp
    native/global.cpp)
target_compile_features(demonlist-console PRIVATE cxx_std_17)
target_compile_definitions(demonlist-console PRIVATE NOMINMAX WIN32_LEAN_AND_MEAN UNICODE _UNICODE)
target_link_libraries(demonlist-console PRIVATE winsqlite3 icu)
if(MSVC)
    target_compile_options(demonlist-console PRIVATE /W4 /utf-8 /permissive-)
    set_property(TARGET demonlist-console PROPERTY MSVC_RUNTIME_LIBRARY "MultiThreaded$<$<CONFIG:Debug>:Debug>")
endif()
set_property(TARGET demonlist-console PROPERTY RUNTIME_OUTPUT_DIRECTORY "$<1:${CMAKE_BINARY_DIR}>")
