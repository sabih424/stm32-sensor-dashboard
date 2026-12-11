*** Comments ***
Robot Framework tests for the firmware, run headless in Renode:
    renode-test renode/tests/sensor_node.robot
The firmware ELF must be built first (firmware/build/sensor_node.elf).

Frame layout (little-endian): AA 55 | len 0E | type 01 | seq u32 | ts_ms u32 |
temp i32 (0.01 C) | pressure u32 | humidity u32 | dropped u16 | crc16.
The tests match the leading 16 bytes of a frame (header + temperature),
which are fully determined by the firmware and the temperature set here.

*** Variables ***
${REPL}                 ${CURDIR}/../nucleo_f401re.repl
${ELF}                  ${CURDIR}/../../firmware/build/sensor_node.elf
${UART}                 sysbus.usart2

*** Keywords ***
Create Machine
    Execute Command         mach create "nucleo"
    Execute Command         machine LoadPlatformDescription @${REPL}
    Execute Command         sysbus LoadELF @${ELF}
    Execute Command         i2c1.bme280 Temperature 22.5
    Execute Command         i2c1.bme280 Humidity 45
    Execute Command         i2c1.bme280 Pressure 148.6
    Create Terminal Tester  ${UART}  binaryMode=true  defaultPauseEmulation=true

*** Test Cases ***
Should Send First Frame With Seq 0, Board Time 20 ms And 22.50 C
    Create Machine
    # AA 55, len 14, type 1, seq 0, ts_ms 20 (0x14), temp 2250 (0x08CA)
    Wait For Bytes On Uart  aa 55 0e 01 00 00 00 00 14 00 00 00 ca 08 00 00  timeout=2

Should Sample Every 20 ms With Consecutive Sequence Numbers
    Create Machine
    Wait For Bytes On Uart  aa 55 0e 01 00 00 00 00 14 00 00 00 ca 08 00 00  timeout=2
    Wait For Bytes On Uart  aa 55 0e 01 01 00 00 00 28 00 00 00 ca 08 00 00  timeout=1
    Wait For Bytes On Uart  aa 55 0e 01 02 00 00 00 3c 00 00 00 ca 08 00 00  timeout=1
    # seq 49 at 1000 ms: still exactly on the 20 ms grid after one second
    Wait For Bytes On Uart  aa 55 0e 01 31 00 00 00 e8 03 00 00 ca 08 00 00  timeout=2

Should Report A New Temperature Set On The Sensor
    Create Machine
    Wait For Bytes On Uart  aa 55 0e 01 00 00 00 00 14 00 00 00 ca 08 00 00  timeout=2
    Execute Command         i2c1.bme280 Temperature -5.75
    # -575 = 0xFFFFFDC1 as int32: firmware handles negative temperatures
    Wait For Bytes On Uart  c1 fd ff ff  timeout=1

Should Not Drop Samples Over Ten Seconds
    Create Machine
    # seq 499 is sampled at 10000 ms (0x2710) only if no frame was skipped
    Wait For Bytes On Uart  aa 55 0e 01 f3 01 00 00 10 27 00 00 ca 08 00 00  timeout=11
