#
# Copyright (c) YugabyteDB, Inc.
#
# Licensed under the Apache License, Version 2.0 (the "License"); you may not use this file except
# in compliance with the License. You may obtain a copy of the License at
#
# http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software distributed under the License
# is distributed on an "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express
# or implied. See the License for the specific language governing permissions and limitations
# under the License.
#

import os
import re

from yugabyte_db_thirdparty.arch import is_building_for_aarch64, is_building_for_x86_64
from yugabyte_db_thirdparty.build_definition_helpers import *  # noqa


# Kernel families that must be compiled into the library. NumKong drops a family whose compiler
# probe fails, and the library then silently falls back to slower kernels at run time.
# Not diamond: its probe and kernels in 7.8.7 build with no compiler (fixed in NumKong 8.0).
REQUIRED_X86_64_TARGETS = ['haswell', 'skylake', 'icelake', 'genoa', 'sapphire']
REQUIRED_AARCH64_TARGETS = ['neon', 'neonhalf', 'neonsdot', 'neonbfdot']
# Apple CPUs have no SVE. macOS calls the architecture arm64, Linux aarch64.
REQUIRED_LINUX_AARCH64_TARGETS = ['sve', 'svehalf', 'svebfdot', 'svesdot', 'sve2']


class NumKongDependency(Dependency):
    def __init__(self) -> None:
        super(NumKongDependency, self).__init__(
            name='numkong',
            version='7.8.7',
            url_pattern='https://github.com/ashvardanian/NumKong/archive/refs/tags/v{0}.tar.gz',
            build_group=BuildGroup.POTENTIALLY_INSTRUMENTED)
        self.copy_sources = True
        self.patch_version = 1
        self.patch_strip = 0
        # Remove unused functions that cause errors on aarch64 builds:
        #   include/numkong/spatial/sve.h:68:21: error: builtin can only be called from a
        #   non-streaming function
        self.patches = ['numkong-remove-sve-rsqrt-helpers.patch']

    def build(self, builder: BuilderInterface) -> None:
        extra_cmake_args = [
            '-DCMAKE_BUILD_TYPE=Release',
            # libnumkong holds the kernels of every instruction set the compiler can target and
            # picks among them at run time (NK_DYNAMIC_DISPATCH). NK_MARCH_NATIVE stays off, so
            # the rest of the library targets the baseline CPU.
            '-DNK_BUILD_SHARED=ON',
            '-DNK_MARCH_NATIVE=OFF',
            '-DNK_BUILD_TEST=OFF',
            '-DNK_BUILD_BENCH=OFF',
            # Instrumented builds get their sanitizer flags from the thirdparty build.
            '-DNK_ENABLE_ASAN=OFF',
            '-DCCACHE_PROGRAM=OFF',
        ]
        builder.build_with_cmake(self, extra_cmake_args=extra_cmake_args)
        # No cache when --skip-build-invocations skipped CMake.
        if os.path.exists('CMakeCache.txt'):
            self.check_compiled_targets()

        # Installed for Clang C modules, which we don't use. It would be the only module map at the
        # top of the shared include directory.
        remove_path(os.path.join(self.get_install_prefix(builder), 'include', 'module.modulemap'))

    def check_compiled_targets(self) -> None:
        # The ISA probe results are cached as nk_target_<isa>_compiles.
        compiled = set()
        with open('CMakeCache.txt') as cmake_cache_file:
            for line in cmake_cache_file:
                match = re.match(r'^nk_target_([a-z0-9]+)_compiles:INTERNAL=1$', line.strip())
                if match:
                    compiled.add(match.group(1))
        log("NumKong kernel families compiled in: %s", ' '.join(sorted(compiled)))

        required = []
        if is_building_for_x86_64():
            required = REQUIRED_X86_64_TARGETS
        elif is_building_for_aarch64():
            required = REQUIRED_AARCH64_TARGETS + REQUIRED_LINUX_AARCH64_TARGETS
        elif is_macos():
            required = REQUIRED_AARCH64_TARGETS
        missing = [target for target in required if target not in compiled]
        if missing:
            fatal("NumKong kernel families not compiled: %s", ' '.join(missing))
