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
target_link_libraries(demonlist-console PRIVATE icu)
set(SQLITE_AMALGAMATION "" CACHE PATH "SQLite source directory for portable builds")
if(SQLITE_AMALGAMATION)
    enable_language(C)
    target_sources(demonlist-console PRIVATE "${SQLITE_AMALGAMATION}/sqlite3.c")
    target_include_directories(demonlist-console PRIVATE "${SQLITE_AMALGAMATION}")
    target_compile_definitions(demonlist-console PRIVATE BUNDLED_SQLITE SQLITE_OMIT_LOAD_EXTENSION)
    set_source_files_properties("${SQLITE_AMALGAMATION}/sqlite3.c" PROPERTIES COMPILE_OPTIONS "/W0")
else()
    target_link_libraries(demonlist-console PRIVATE winsqlite3)
endif()

add_library(demonlist-http SHARED native/http.cpp)
target_compile_features(demonlist-http PRIVATE cxx_std_17)
target_compile_definitions(demonlist-http PRIVATE NOMINMAX WIN32_LEAN_AND_MEAN UNICODE _UNICODE)
target_link_libraries(demonlist-http PRIVATE winhttp)
foreach(target demonlist-console demonlist-http)
    if(MSVC)
        target_compile_options(${target} PRIVATE /W4 /utf-8 /permissive-)
        set_property(TARGET ${target} PROPERTY MSVC_RUNTIME_LIBRARY "MultiThreaded$<$<CONFIG:Debug>:Debug>")
    endif()
    set_property(TARGET ${target} PROPERTY RUNTIME_OUTPUT_DIRECTORY "$<1:${CMAKE_BINARY_DIR}>")
endforeach()
