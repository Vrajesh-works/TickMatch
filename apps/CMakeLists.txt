add_executable(tickmatch_replay tickmatch_replay.cpp)
target_link_libraries(tickmatch_replay PRIVATE tickmatch::tickmatch tickmatch_warnings)
install(TARGETS tickmatch_replay RUNTIME DESTINATION bin)

if(UNIX)
    add_executable(tickmatch_gateway tickmatch_gateway.cpp)
    target_link_libraries(tickmatch_gateway PRIVATE tickmatch::tickmatch tickmatch_warnings)
    install(TARGETS tickmatch_gateway RUNTIME DESTINATION bin)
endif()
