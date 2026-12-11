# Arm cross-compiler + host compiler for the firmware build and C unit tests.
FROM ubuntu:24.04
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        gcc-arm-none-eabi libnewlib-arm-none-eabi cmake ninja-build gcc libc6-dev \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /src
