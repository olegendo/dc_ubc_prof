CXX = g++
CXXFLAGS = -std=gnu++17 -O1 -g -Wall -Wextra -fsanitize=address,undefined \
	-fno-sanitize-recover -I.
T = ../../target

check: test_core
	./test_core

test_core: test_core.cc mock.h registers.h $(wildcard $(T)/*.[ch])
	$(CXX) $(CXXFLAGS) -o $@ test_core.cc

clean:
	-rm -f test_core
