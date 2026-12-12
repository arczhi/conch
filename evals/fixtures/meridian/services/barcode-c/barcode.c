#include "barcode.h"

#include <ctype.h>
#include <string.h>

static int all_digits(const char *s, size_t n) {
    for (size_t i = 0; i < n; i++) {
        if (!isdigit((unsigned char)s[i])) {
            return 0;
        }
    }
    return 1;
}

int bc_ean13_check_digit(const char *digits12) {
    if (digits12 == NULL) {
        return BC_ERR_NULL;
    }
    if (strlen(digits12) != 12) {
        return BC_ERR_LEN;
    }
    if (!all_digits(digits12, 12)) {
        return BC_ERR_DIGIT;
    }
    int sum = 0;
    for (int i = 0; i < 12; i++) {
        int d = digits12[i] - '0';
        /* from the leftmost digit: weight 1 on odd positions, 3 on even ones */
        sum += (i % 2 == 0) ? d : d * 3;
    }
    return (10 - (sum % 10)) % 10;
}

int bc_ean13_complete(const char *input, char *out, size_t out_len) {
    if (input == NULL || out == NULL) {
        return BC_ERR_NULL;
    }
    if (out_len < 14) {
        return BC_ERR_LEN;
    }
    size_t n = strlen(input);
    if (n == 13) {
        if (!all_digits(input, 13)) {
            return BC_ERR_DIGIT;
        }
        memcpy(out, input, 14);
        return BC_OK;
    }
    if (n != 12) {
        return BC_ERR_LEN;
    }
    int check = bc_ean13_check_digit(input);
    if (check < 0) {
        return check;
    }
    memcpy(out, input, 12);
    out[12] = (char)('0' + check);
    out[13] = '\0';
    return BC_OK;
}

int bc_ean13_valid(const char *code13) {
    if (code13 == NULL) {
        return BC_ERR_NULL;
    }
    if (strlen(code13) != 13) {
        return BC_ERR_LEN;
    }
    if (!all_digits(code13, 13)) {
        return BC_ERR_DIGIT;
    }
    char first12[13];
    memcpy(first12, code13, 12);
    first12[12] = '\0';
    int check = bc_ean13_check_digit(first12);
    if (check < 0) {
        return check;
    }
    return (code13[12] - '0' == check) ? BC_OK : BC_ERR_CHECKSUM;
}

int bc_normalize(const char *raw, char *out, size_t out_len) {
    if (raw == NULL || out == NULL) {
        return BC_ERR_NULL;
    }
    char buf[32];
    size_t k = 0;
    for (size_t i = 0; raw[i] != '\0'; i++) {
        char c = raw[i];
        if (c == ' ' || c == '-' || c == '\t' || c == '\r' || c == '\n') {
            continue;
        }
        if (!isdigit((unsigned char)c)) {
            return BC_ERR_DIGIT;
        }
        if (k + 1 >= sizeof(buf)) {
            return BC_ERR_LEN;
        }
        buf[k++] = c;
    }
    buf[k] = '\0';
    if (k != 12 && k != 13) {
        return BC_ERR_LEN;
    }
    return bc_ean13_complete(buf, out, out_len);
}

int bc_equal(const char *a, const char *b) {
    char na[14];
    char nb[14];
    if (bc_normalize(a, na, sizeof(na)) != BC_OK) {
        return 0;
    }
    if (bc_normalize(b, nb, sizeof(nb)) != BC_OK) {
        return 0;
    }
    return strcmp(na, nb) == 0;
}