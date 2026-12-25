#include <stdio.h>
#include <stdlib.h>
#include <string.h>

unsigned invoice(unsigned quantity, unsigned unit_price, unsigned member) {
    unsigned total = quantity * unit_price;
    if (quantity >= 37)
        total -= (total * 73 + 500) / 1000;
    if (member)
        total -= (total * 29 + 500) / 1000;
    return total + (total * 83 + 500) / 1000 + 247;
}

unsigned balance(unsigned initial, unsigned deposit, unsigned periods) {
    unsigned value = initial;
    for (unsigned i = 1; i <= periods; ++i) {
        value += deposit + 13 * i;
        value += (value * 37 + 500) / 1000;
        if (i % 3 == 0)
            value -= 157;
    }
    return value;
}

int main(int argc, char **argv) {
    if (argc != 5)
        return 2;
    unsigned a = strtoul(argv[2], NULL, 10);
    unsigned b = strtoul(argv[3], NULL, 10);
    unsigned c = strtoul(argv[4], NULL, 10);
    if (!strcmp(argv[1], "invoice"))
        printf("%u\n", invoice(a, b, c));
    else if (!strcmp(argv[1], "balance"))
        printf("%u\n", balance(a, b, c));
    else
        return 2;
}
