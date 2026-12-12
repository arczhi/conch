CXX ?= c++
CXXFLAGS ?= -std=c++17 -Wall -Wextra -Werror -O2

all: test

test_stock: stock.cpp test_stock.cpp stock.hpp
	$(CXX) $(CXXFLAGS) -o $@ stock.cpp test_stock.cpp

test: test_stock
	./test_stock

clean:
	rm -f test_stock

.PHONY: all test clean
