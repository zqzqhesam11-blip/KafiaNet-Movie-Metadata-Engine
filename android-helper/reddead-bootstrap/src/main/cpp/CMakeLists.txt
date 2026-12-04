cmake_minimum_required(VERSION 3.31.6)
project(kafianet_red_dead_bridge LANGUAGES C CXX)

include(FetchContent)

# Pin the upstream BSD-2-Clause libadrenotools release commit and its pinned
# linkernsbypass submodule; do not fetch a moving branch or reuse AGPL code.
FetchContent_Declare(
    libadrenotools
    GIT_REPOSITORY https://github.com/bylaws/libadrenotools.git
    GIT_TAG 8fae8ce254dfc1344527e05301e43f37dea2df80
    GIT_SHALLOW FALSE
    GIT_SUBMODULES lib/linkernsbypass
    GIT_SUBMODULES_RECURSE TRUE
)
FetchContent_MakeAvailable(libadrenotools)

find_package(bytehook REQUIRED CONFIG)
find_package(shadowhook REQUIRED CONFIG)

add_library(kafianet_red_dead_bridge SHARED red_dead_bridge.cpp)

target_compile_features(kafianet_red_dead_bridge PRIVATE cxx_std_20)
target_compile_options(kafianet_red_dead_bridge PRIVATE -Wall -Wextra -Werror=return-type)
target_link_options(kafianet_red_dead_bridge PRIVATE "-Wl,-z,max-page-size=16384")
target_include_directories(kafianet_red_dead_bridge PRIVATE
    "${libadrenotools_SOURCE_DIR}/include"
)
target_link_libraries(kafianet_red_dead_bridge PRIVATE
    adrenotools
    bytehook::bytehook
    shadowhook::shadowhook
    android
    log
    dl
)
