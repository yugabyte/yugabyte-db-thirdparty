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
import shutil

from yugabyte_db_thirdparty.build_definition_helpers import *  # noqa
from yugabyte_db_thirdparty.env_helpers import EnvVarContext
from yugabyte_db_thirdparty.util import YB_THIRDPARTY_DIR


# DuckDB is consumed by the pg_duckdb PostgreSQL extension in the yugabyte-db repo. pg_duckdb relies
# on DuckDB's private headers (not just the public amalgamation), so the full src/include tree is
# shipped alongside libduckdb_bundle.a.

# DuckDB extensions to compile into the bundle. This must stay in sync with
# src/postgres/third-party-extensions/pg_duckdb/third_party/pg_duckdb_extensions.cmake in the
# yugabyte-db repo. httpfs is fetched from its own git repo during the DuckDB CMake configure step
# (it provides S3/HTTP read support that pg_duckdb depends on).
#
# APPLY_PATCHES is the one intentional divergence from pg_duckdb's config: it tells DuckDB to run
# scripts/apply_extension_patches.py against <duckdb>/.github/patches/extensions/httpfs/ after
# fetching httpfs at the pinned commit. We use it to apply HTTPFS_PATCHES below.
PG_DUCKDB_EXTENSIONS_CMAKE = """\
duckdb_extension_load(json)
duckdb_extension_load(icu)
duckdb_extension_load(httpfs
    GIT_URL https://github.com/duckdb/duckdb-httpfs
    GIT_TAG 9c7d34977b10346d0b4cbbde5df807d1dab0b2bf
    APPLY_PATCHES
)
"""

# Patches applied to the fetched httpfs sources (in patches/, applied with `patch -p1`).
#
# httpfs is not part of the DuckDB tarball -- it is git-fetched by CMake during the configure step.
# So the usual `self.patches` mechanism can't reach it (that runs against the extracted tarball,
# before httpfs exists). Rather than maintaining a fork of duckdb-httpfs just to carry this fix, we
# use DuckDB's own APPLY_PATCHES hook (above), which applies these patches right after the fetch.
# This keeps the upstream GIT_URL/GIT_TAG pin intact and the fix self-contained as a reviewable
# patch.
#
# duckdb-httpfs-cachedfile-gethandle-out-of-line: CachedFile::GetHandle() is defined inline in
# http_state.hpp where CachedFileHandle is still incomplete, so instantiating its returned
# unique_ptr<CachedFileHandle> destructor is ill-formed. clang+libc++ rejects this under full-LTO
# (and would on other instantiation paths / compiler bumps). Moving the body into http_state.cpp,
# where CachedFileHandle is complete, fixes it.
HTTPFS_PATCHES = ['duckdb-httpfs-cachedfile-gethandle-out-of-line.patch']


class DuckDBDependency(Dependency):
    def __init__(self) -> None:
        super(DuckDBDependency, self).__init__(
            name='duckdb',
            version='1.4.3',
            url_pattern='https://github.com/duckdb/duckdb/archive/refs/tags/v{0}.tar.gz',
            build_group=BuildGroup.POTENTIALLY_INSTRUMENTED,
            license='MIT')
        # DuckDB's own Makefile/CMake builds in-source (into build/release/), so build on a copy of
        # the extracted sources rather than polluting the downloaded tree.
        self.copy_sources = True
        # Patch applied to the extracted tarball before building. DuckDB's bundled ICU defines
        # reserved-identifier macros (_Sc etc.) that collide with clang's libc++ <algorithm> when
        # the unity build leaks them into a later TU; the patch undefs them.
        #
        # duckdb-brotli-cve-2026-111497 is DuckDB's port of the upstream Brotli decoder fix
        # (duckdb/duckdb#27791) to the vendored third_party/brotli. It is released only in DuckDB
        # 2.0.1, which pg_duckdb in yugabyte-db cannot build against yet; drop it when moving to
        # DuckDB >= 2.0.1.
        self.patches = [
            'duckdb-icu-undef-reserved-category-macros.patch',
            'duckdb-brotli-cve-2026-111497.patch',
            'duckdb-undefine-era.patch',
            'duckdb-thrift-TEnumIterator.patch',
        ]

    def build(self, builder: BuilderInterface) -> None:
        if not builder.prepare_for_build_tool_invocation(self):
            return

        log_prefix = builder.log_prefix(self)
        src_path = builder.fs_layout.get_source_path(self)

        # Materialize the extension config DuckDB's Makefile expects via EXTENSION_CONFIGS.
        ext_config_path = os.path.join(src_path, 'pg_duckdb_extensions.cmake')
        with open(ext_config_path, 'w') as ext_config_file:
            ext_config_file.write(PG_DUCKDB_EXTENSIONS_CMAKE)

        # Stage our httpfs patches where DuckDB's APPLY_PATCHES mechanism looks for them. After
        # FetchContent clones httpfs, DuckDB runs scripts/apply_extension_patches.py against this
        # directory, applying every *.patch with `patch -p1` in the fetched httpfs tree.
        httpfs_patch_dir = os.path.join(src_path, '.github', 'patches', 'extensions', 'httpfs')
        mkdir_p(httpfs_patch_dir)
        for patch_name in HTTPFS_PATCHES:
            shutil.copy(
                os.path.join(YB_THIRDPARTY_DIR, 'patches', patch_name),
                os.path.join(httpfs_patch_dir, patch_name))

        # httpfs needs OpenSSL. We do not use vcpkg here; instead we point DuckDB's find_package at
        # the OpenSSL we already built in thirdparty. OpenSSL is a COMMON dependency, so it lives in
        # installed/common, not in the per-build-type prefix. Search both (common first) so
        # find_package(OpenSSL) and any other find_package resolve correctly.
        common_dir = builder.fs_layout.tp_installed_common_dir
        cmake_vars = ' '.join([
            '-DCXX_EXTRA=-fvisibility=default',
            '-DBUILD_SHELL=0',
            '-DBUILD_PYTHON=0',
            '-DBUILD_UNITTESTS=0',
            '-DOPENSSL_ROOT_DIR=' + common_dir,
            # CMAKE_VARS is expanded unquoted into a shell `cmake ...` recipe in DuckDB's Makefile,
            # so the ';' list separator must be single-quoted or the shell would treat it as a
            # command terminator (DuckDB's Makefile uses the same single-quoting idiom elsewhere).
            "-DCMAKE_PREFIX_PATH='" + common_dir + ';' + builder.prefix + "'",
        ])

        build_env = {
            # Stamps the DuckDB version into the binary without requiring a git checkout.
            'OVERRIDE_GIT_DESCRIBE': 'v' + self.version,
            'GEN': 'ninja',
            'CMAKE_VARS': cmake_vars,
            # DuckDB enables ASan/UBSan by default (ENABLE_SANITIZER/ENABLE_UBSAN are ON in its
            # CMakeLists), which would instrument it even in release builds; DISABLE_SANITIZER=1
            # turns that off. As a result DuckDB is NOT sanitizer-instrumented in any build type,
            # including ASAN/TSAN -- its build doesn't apply the thirdparty-injected -fsanitize
            # flags (the ASAN/TSAN bundles carry no sanitize_address/sanitize_thread attributes).
            # Instrumenting it for sanitizer builds is tracked in issue #364.
            'DISABLE_SANITIZER': '1',
            'DISABLE_ASSERTIONS': '1',
            'EXTENSION_CONFIGS': ext_config_path,
        }

        with PushDir(src_path):
            # The bundle assembly step (`make bundle-library`) globs build/release/vcpkg_installed
            # for static libs. We don't use vcpkg, so create the directory empty to match the
            # ReleaseStatic build path pg_duckdb uses upstream.
            mkdir_p(os.path.join(src_path, 'build', 'release', 'vcpkg_installed'))
            with EnvVarContext(build_env):
                # `bundle-library` builds the `release` target and packs every static lib
                # (libduckdb_static.a, third_party/*, extensions, vcpkg) into libduckdb_bundle.a.
                builder.log_output(log_prefix, ['make', 'bundle-library'])

        self.install_artifacts(builder, src_path)

    def install_artifacts(self, builder: BuilderInterface, src_path: str) -> None:
        bundle_lib = os.path.join(src_path, 'build', 'release', 'libduckdb_bundle.a')
        if not os.path.exists(bundle_lib):
            raise IOError("Expected DuckDB bundle library not found: %s" % bundle_lib)
        mkdir_p(builder.prefix_lib)
        shutil.copy(bundle_lib, os.path.join(builder.prefix_lib, 'libduckdb_bundle.a'))

        # pg_duckdb compiles with:
        #   -isystem <duckdb>/src/include      (resolves duckdb.hpp and duckdb/<...>)
        #   -isystem <duckdb>/third_party/re2  (resolves re2/<...>)
        # Mirror those into dedicated include subdirs so pg_duckdb's Makefile can -isystem them
        # without clobbering other thirdparty headers.
        builder.copy_include_files(
            dep=self,
            rel_src_include_path='src/include',
            dest_include_path='duckdb_internal')
        builder.copy_include_files(
            dep=self,
            rel_src_include_path='third_party/re2',
            dest_include_path='duckdb_re2')
