/* Tests for the barcode module. No third-party framework: an assertion failure prints to stderr */

#include "barcode.h"

#include <stdio.h>
#include <string.h>

static int failures = 0;
static int checks = 0;

static void check(int cond, const char *what) {
    checks++;
    if (!cond) {
        failures++;
        fprintf(stderr, "FAIL: %s\n", what);
    }
}

static void check_eq_int(int got, int want, const char *what) {
    checks++;
    if (got != want) {
        failures++;
        fprintf(stderr, "FAIL: %s (got %d, want %d)\n", what, got, want);
    }
}

static void test_check_digit(void) {
    /* 690123456789 -> check digit 2 */
    check_eq_int(bc_ean13_check_digit("690123456789"), 2, "check digit of 690123456789");
    /* 400638133393 -> 1 (GS1 official example) */
    check_eq_int(bc_ean13_check_digit("400638133393"), 1, "check digit of 400638133393");
}

static void test_check_digit_errors(void) {
    check_eq_int(bc_ean13_check_digit(NULL), BC_ERR_NULL, "null input");
    check_eq_int(bc_ean13_check_digit("123"), BC_ERR_LEN, "short input");
    check_eq_int(bc_ean13_check_digit("69012345678a"), BC_ERR_DIGIT, "non digit");
}

static void test_complete(void) {
    char out[14];
    check_eq_int(bc_ean13_complete("400638133393", out, sizeof(out)), BC_OK, "complete ok");
    check(strcmp(out, "4006381333931") == 0, "completed value");
}

static void test_complete_rejects_short_buffer(void) {
    char small[10];
    check_eq_int(bc_ean13_complete("400638133393", small, sizeof(small)), BC_ERR_LEN, "small buffer");
}

static void test_valid(void) {
    check_eq_int(bc_ean13_valid("4006381333931"), BC_OK, "valid code");
    check_eq_int(bc_ean13_valid("4006381333932"), BC_ERR_CHECKSUM, "wrong check digit");
    check_eq_int(bc_ean13_valid("400638133393"), BC_ERR_LEN, "12 digits is not a valid ean13");
}

static void test_normalize(void) {
    char out[14];
    check_eq_int(bc_normalize(" 4006381-333931 ", out, sizeof(out)), BC_OK, "normalize with spaces and dash");
    check(strcmp(out, "4006381333931") == 0, "normalized value");
    check_eq_int(bc_normalize("4006381333931", out, sizeof(out)), BC_OK, "already normalized");
    check_eq_int(bc_normalize("abc", out, sizeof(out)), BC_ERR_DIGIT, "letters rejected");
    check_eq_int(bc_normalize("12345", out, sizeof(out)), BC_ERR_LEN, "too short rejected");
}

static void test_equal(void) {
    check(bc_equal("4006381333931", " 4006-3813-33931 "), "equal after normalize");
    check(!bc_equal("4006381333931", "4006381333932"), "different codes");
    check(!bc_equal("garbage", "4006381333931"), "invalid side is not equal");
}

int main(void) {
    test_check_digit();
    test_check_digit_errors();
    test_complete();
    test_complete_rejects_short_buffer();
    test_valid();
    test_normalize();
    test_equal();

    if (failures) {
        fprintf(stderr, "%d/%d checks failed\n", failures, checks);
        return 1;
    }
    printf("barcode: %d checks passed\n", checks);
    return 0;
}