
#define STANDALONE
#include <wine/test.h>

extern void func_pdb(void);

const struct test winetest_testlist[] =
{
    { "pdb", func_pdb },
    { 0, 0 }
};
