cmake_minimum_required(VERSION 3.20)

# Host build of the hardware-independent firmware modules + unit tests:
#   cmake -S firmware/test -B build-test && cmake --build build-test && ctest --test-dir build-test
project(sensor_node_host_tests C)

set(CMAKE_C_STANDARD 11)
enable_testing()

add_executable(test_firmware
    test_main.c
    ../src/protocol.c
    ../src/bme280.c
)
target_include_directories(test_firmware PRIVATE ../include)
target_compile_options(test_firmware PRIVATE -Wall -Wextra -Werror -fsanitize=address,undefined -fno-sanitize-recover=all)
target_link_options(test_firmware PRIVATE -fsanitize=address,undefined)

add_test(NAME firmware_unit_tests COMMAND test_firmware)
