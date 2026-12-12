#include "barcode.h"

#include <stdio.h>

static int failures = 0;

static void check(int cond, const char *what) {
    if (!cond) {
        failures++;
        fprintf(stderr, "FAIL: %s\n", what);
    }
}

int main(void) {
    check(bc_ean13_check_digit("690123456789") == 2, "690... checksum is 2");
    check(bc_ean13_check_digit("400638133393") == 1, "400... checksum is 1");
    check(bc_ean13_valid("6901234567892") == BC_OK, "valid domestic code");
    check(bc_ean13_valid("4006381333931") == BC_OK, "valid import code");

    char out[14];
    check(bc_ean13_complete("690123456789", out, sizeof(out)) == BC_OK, "complete ok");
    check(out[12] == '2', "completed last digit");

    if (failures) {
        fprintf(stderr, "%d checks failed\n", failures);
        return 1;
    }
    printf("barcode bug test passed\n");
    return 0;
}
