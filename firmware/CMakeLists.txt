cmake_minimum_required(VERSION 3.20)

# Cross build:  cmake -B build -G Ninja -DCMAKE_TOOLCHAIN_FILE=cmake/arm-none-eabi.cmake
project(sensor_node C)

set(CMAKE_C_STANDARD 11)
set(CMAKE_C_STANDARD_REQUIRED ON)
set(SAMPLE_HZ 50 CACHE STRING "BME280 sample rate in Hz")

set(MCU_FLAGS -mcpu=cortex-m4 -mthumb -mfloat-abi=soft)

add_executable(sensor_node.elf
    src/startup.c
    src/main.c
    src/i2c.c
    src/uart_tx.c
    src/bme280.c
    src/protocol.c
)
target_include_directories(sensor_node.elf PRIVATE include)
target_compile_definitions(sensor_node.elf PRIVATE SAMPLE_HZ=${SAMPLE_HZ}u)
target_compile_options(sensor_node.elf PRIVATE
    ${MCU_FLAGS} -Os -g3 -Wall -Wextra -Werror -ffunction-sections -fdata-sections)
target_link_options(sensor_node.elf PRIVATE
    ${MCU_FLAGS} -T${CMAKE_SOURCE_DIR}/stm32f401re.ld
    -nostartfiles --specs=nano.specs --specs=nosys.specs
    -Wl,--gc-sections -Wl,-Map=sensor_node.map -Wl,--print-memory-usage)

add_custom_command(TARGET sensor_node.elf POST_BUILD
    COMMAND ${CMAKE_OBJCOPY} -O binary sensor_node.elf sensor_node.bin
    COMMAND ${CMAKE_SIZE} sensor_node.elf
    COMMENT "Making sensor_node.bin")
