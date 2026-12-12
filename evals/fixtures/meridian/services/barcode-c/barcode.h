/*
 * Barcode helpers: EAN-13 check digit, normalisation, comparison.
 *
 * Store scanners emit three shapes: 13 digits, 12 digits (missing check digit), and 13 digits
 * with surrounding spaces. All three must be accepted. One wrong check digit and a whole pallet
 * will not scan in, so the rule here must match GS1: weight 1 on odd positions from the left, weight 3 on even ones.
 */

#ifndef MERIDIAN_BARCODE_H
#define MERIDIAN_BARCODE_H

#include <stddef.h>

#define BC_OK 0
#define BC_ERR_NULL -1
#define BC_ERR_LEN -2
#define BC_ERR_DIGIT -3
#define BC_ERR_CHECKSUM -4

/* Returns the check digit 0-9, or a negative error code. Input must be 12 digits. */
int bc_ean13_check_digit(const char *digits12);

/* Append the check digit. out must hold at least 14 bytes. */
int bc_ean13_complete(const char *input, char *out, size_t out_len);

/* Validate a 13-digit code. */
int bc_ean13_valid(const char *code13);

/* Strip spaces and hyphens, returning a 13-digit code with its check digit. */
int bc_normalize(const char *raw, char *out, size_t out_len);

/* Compare after normalisation, so codes line up with the catalog. */
int bc_equal(const char *a, const char *b);

#endif