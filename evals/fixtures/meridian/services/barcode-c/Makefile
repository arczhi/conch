CC ?= cc
CFLAGS ?= -std=c11 -Wall -Wextra -Werror -O2

all: test

test_barcode: barcode.c test_barcode.c barcode.h
	$(CC) $(CFLAGS) -o $@ barcode.c test_barcode.c

test: test_barcode
	./test_barcode

clean:
	rm -f test_barcode

.PHONY: all test clean
