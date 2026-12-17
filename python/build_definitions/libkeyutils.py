#
# Copyright (c) YugaByte, Inc.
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

import glob
from yugabyte_db_thirdparty.build_definition_helpers import *  # noqa


class LibKeyUtilsDependency(Dependency):
    def __init__(self) -> None:
        super(LibKeyUtilsDependency, self).__init__(
            'libkeyutils',
            '1.6.1-yb-1',
            'https://github.com/yugabyte/libkeyutils/archive/refs/tags/v{0}.tar.gz',
            BuildGroup.POTENTIALLY_INSTRUMENTED)
        self.copy_sources = True

    def build(self, builder: BuilderInterface) -> None:
        log_prefix = builder.log_prefix(self)
        builder.log_output(log_prefix, ['make'])
        builder.log_output(log_prefix, ['cp'] + glob.glob('*.h') + [builder.prefix_include])
        builder.log_output(
            log_prefix,
            ['cp'] +
            glob.glob('*.a') +
            glob.glob('*.so') +
            glob.glob('*.so.*') +
            [builder.prefix_lib])

    def get_additional_compiler_flags(self, builder: 'BuilderInterface') -> List[str]:
        extra_compiler_flags = []
        if (builder.compiler_choice.is_clang() and
                builder.compiler_choice.is_llvm_major_version_at_least(23)):
            extra_compiler_flags.append('-Wno-error=unused-but-set-global')
        return extra_compiler_flags

    def get_additional_ld_flags(self, builder: 'BuilderInterface') -> List[str]:
        flags = []
        if (builder.compiler_choice.is_linux_clang() and
                builder.compiler_choice.is_llvm_major_version_at_least(17)):
            # Workaround for https://github.com/madler/zlib/issues/856
            # Only on Linux; macOS Apple ld does not support --undefined-version.
            flags.append('-Wl,--undefined-version')
        return flags
