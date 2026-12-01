cmake_minimum_required(VERSION 3.20)
project(AzurCat LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

set(CAT_DATA_DIR "${CMAKE_CURRENT_SOURCE_DIR}/data/azur_lane/commander_cats")
set(CAT_ASSET_DIR "${CMAKE_CURRENT_SOURCE_DIR}/data")
set(CAT_USER_DIR "${CMAKE_CURRENT_SOURCE_DIR}/user_data")
set(CAT_WEB_DIR "${CMAKE_CURRENT_SOURCE_DIR}/GameGui/web")
find_package(Python3 COMPONENTS Interpreter REQUIRED)

set(CAT_CORE_SOURCES
    AzurLane/commander_cat_assessment.cpp
    AzurLane/commander_cat_embryo.cpp
    AzurLane/commander_cat_fleets.cpp
    AzurLane/commander_cat_database.cpp
    AzurLane/commander_cat_inventory.cpp
    AzurLane/commander_cat_model.cpp
    AzurLane/commander_cat_settings.cpp)
file(TO_CMAKE_PATH "${Python3_EXECUTABLE}" CAT_PYTHON_EXECUTABLE)

add_executable(azur_cat GameGui/cat_main.cpp ${CAT_CORE_SOURCES})
target_include_directories(azur_cat PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}/AzurLane")
target_compile_definitions(azur_cat PRIVATE
    AZUR_LANE_COMMANDER_CAT_DATA_DIR="${CAT_DATA_DIR}"
    GAME_USER_DATA_DIR="${CAT_USER_DIR}"
    GAME_GUI_WEB_DIR="${CAT_WEB_DIR}"
    GAME_DATA_DIR="${CAT_ASSET_DIR}"
    AZUR_LANE_WIKI_REFRESH_SCRIPT="${CMAKE_CURRENT_SOURCE_DIR}/tools/refresh_commander_cat_wiki_assets.py"
    AZUR_LANE_WIKI_REFRESH_PREVIEW="${CMAKE_CURRENT_SOURCE_DIR}/cache/commander_cat_wiki_refresh_preview.json"
    AZUR_LANE_PYTHON_EXECUTABLE="${CAT_PYTHON_EXECUTABLE}"
    AZUR_CAT_AUTOMATION_TOKEN_FILE="${CMAKE_CURRENT_SOURCE_DIR}/../automation/runtime/token.txt"
    GAME_GUI_DEFAULT_ROUTE="commander-cats")
if(WIN32)
    target_link_libraries(azur_cat PRIVATE ws2_32 shell32)
endif()

include(CTest)
if(BUILD_TESTING)
    add_executable(commander_cat_tests AzurLane/commander_cat_tests.cpp ${CAT_CORE_SOURCES})
    target_include_directories(commander_cat_tests PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}/AzurLane")
    target_compile_definitions(commander_cat_tests PRIVATE
        AZUR_LANE_COMMANDER_CAT_DATA_DIR="${CAT_DATA_DIR}")
    add_test(NAME commander_cat_tests COMMAND commander_cat_tests)
endif()

if(BUILD_TESTING)
 foreach(name commander_cat_embryo_tests commander_cat_fleets_tests)
  add_executable(${name} AzurLane/${name}.cpp ${CAT_CORE_SOURCES})
  target_include_directories(${name} PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}/AzurLane")
  target_compile_definitions(${name} PRIVATE AZUR_LANE_COMMANDER_CAT_DATA_DIR="${CAT_DATA_DIR}")
  add_test(NAME ${name} COMMAND ${name})
 endforeach()
 add_test(NAME commander_cat_golden_tests COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/GameGui/tests/commander_cat_golden_tests.py" $<TARGET_FILE:commander_cat_embryo_tests>)
 add_test(NAME fleet_plans_tests COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/GameGui/tests/fleet_plans_tests.py")
 add_test(NAME commander_cat_import_tests COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/GameGui/tests/commander_cat_import_tests.py")
endif()

if(BUILD_TESTING)
 add_test(NAME windows_sync_tests COMMAND "${Python3_EXECUTABLE}" -X utf8 "${CMAKE_CURRENT_SOURCE_DIR}/GameGui/tests/windows_sync_tests.py")
 add_test(NAME windows_http_tests COMMAND "${Python3_EXECUTABLE}" -X utf8 "${CMAKE_CURRENT_SOURCE_DIR}/GameGui/tests/windows_http_tests.py")
endif()
