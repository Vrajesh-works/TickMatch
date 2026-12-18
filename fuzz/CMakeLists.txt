# libFuzzer targets. Needs Clang with the fuzzer runtime (apt: libclang-rt-*-dev).
#   cmake -S . -B build/fuzz -G Ninja -DCMAKE_CXX_COMPILER=clang++ -DTICKMATCH_BUILD_FUZZERS=ON
foreach(target lobster gateway)
    add_executable(tickmatch_fuzz_${target} fuzz_${target}.cpp)
    target_link_libraries(tickmatch_fuzz_${target} PRIVATE tickmatch::tickmatch)
    # The library and harness are compiled with fuzzer-no-link,address,undefined (top level
    # CMakeLists); only the fuzz executables link the libFuzzer driver.
    target_link_options(tickmatch_fuzz_${target} PRIVATE -fsanitize=fuzzer,address,undefined)
endforeach()

# Replay the committed corpus once as a regression test (no mutation, deterministic).
if(TICKMATCH_BUILD_TESTS)
    foreach(target lobster gateway)
        add_test(NAME fuzz.corpus.${target}
                 COMMAND tickmatch_fuzz_${target} ${CMAKE_CURRENT_SOURCE_DIR}/corpus/${target} -runs=0)
        set_tests_properties(fuzz.corpus.${target} PROPERTIES LABELS fuzz)
    endforeach()
endif()
