# The XbSymbolDatabase scanner `xbsdb` builds (xbsdb.py; docs/xbsdb.md).
# XbSymbolDatabase comes in as a subproject at the CLI's pinned commit,
# built by its own CMake: added this way it builds the library only, with
# no CLI, unit test or install rules of its own.
cmake_minimum_required(VERSION 3.16)
project(xbr_xbsdb LANGUAGES C)

if(NOT XBSDB_SOURCE)
  message(FATAL_ERROR "set XBSDB_SOURCE to the XbSymbolDatabase checkout")
endif()
add_subdirectory(${XBSDB_SOURCE} xbsdb)

add_executable(xbr_xbsdb harness.c)
target_link_libraries(xbr_xbsdb libXbSymbolDatabase)
set_target_properties(xbr_xbsdb PROPERTIES C_STANDARD 11 C_STANDARD_REQUIRED ON)
