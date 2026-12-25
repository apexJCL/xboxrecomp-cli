/* xbr_xbsdb: scan an XBE with XbSymbolDatabase and print what it finds as
 * tab-separated rows for xbsdb.py (which owns the format):
 *   db   <database version, hex>
 *   lib  <name> <build> <qfe>                 one per XBE library entry
 *   sym  <lib> <signature build> <fun|var|unk> <callconv|-> <name> <0xVA> <params>
 * The scan calls follow XbSymbolDatabase's own src/cli/main.c (MIT). */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <libXbSymbolDatabase.h>

static void on_message(xb_output_message flag, const char* msg)
{
    (void)flag;
    fprintf(stderr, "xbsdb: %s\n", msg);
}

static void on_symbol(const char* library_str, uint32_t library_flag, uint32_t xref_index,
                      const char* symbol_str, xbaddr address, uint32_t build_version,
                      uint32_t symbol_type, uint32_t call_type, uint32_t param_count,
                      const XbSDBSymbolParam* param_list)
{
    (void)library_flag;
    (void)xref_index;
    int fun = symbol_type == symbol_function;
    printf("sym\t%.8s\t%u\t%s\t%s\t%s\t0x%08x\t", library_str, build_version,
           fun ? "fun" : symbol_type == symbol_variable ? "var" : "unk",
           fun ? XbSDB_CallingConventionToString(call_type) : "-", symbol_str, address);
    for (unsigned i = 0; fun && i < param_count; i++) {
        if (param_list[i].type == param_void)
            break;
        printf("%s%s %s", i ? ", " : "", XbSDB_ParamToString(param_list[i].type),
               param_list[i].name);
    }
    printf("\n");
}

int main(int argc, char** argv)
{
    if (argc != 2) {
        fprintf(stderr, "usage: %s default.xbe\n", argv[0]);
        return 2;
    }
    FILE* f = fopen(argv[1], "rb");
    if (!f) {
        fprintf(stderr, "cannot open %s\n", argv[1]);
        return 1;
    }
    fseek(f, 0, SEEK_END);
    long size = ftell(f);
    rewind(f);
    unsigned char* xbe = size > 0 ? malloc((size_t)size) : NULL;
    if (!xbe || fread(xbe, 1, (size_t)size, f) != (size_t)size || memcmp(xbe, "XBEH", 4) != 0) {
        fprintf(stderr, "%s is not an XBE\n", argv[1]);
        return 1;
    }
    fclose(f);
    XbSDB_SetOutputMessage(&on_message);
    printf("db\t%x\n", XbSDB_LibraryVersion());

    XbSDBLibraryHeader libs = { .count = XbSDB_GenerateLibraryFilter(xbe, NULL) };
    libs.filters = malloc(libs.count * sizeof(XbSDBLibrary));
    XbSDBSectionHeader sects = { .count = XbSDB_GenerateSectionFilter(xbe, NULL, 1) };
    sects.filters = malloc(sects.count * sizeof(XbSDBSection));
    if ((libs.count && !libs.filters) || (sects.count && !sects.filters))
        return 1;
    XbSDB_GenerateLibraryFilter(xbe, &libs);
    XbSDB_GenerateSectionFilter(xbe, &sects, 1);
    for (unsigned i = 0; i < libs.count; i++)
        printf("lib\t%.8s\t%u\t%u\n", libs.filters[i].name, libs.filters[i].build_version,
               libs.filters[i].qfe_version);

    XbSDBContextHandle ctx;
    if (!XbSDB_CreateContext(&ctx, on_symbol, libs, sects, XbSDB_GetKernelThunkAddress(xbe))) {
        fprintf(stderr, "XbSDB_CreateContext failed\n");
        return 1;
    }
    XbSDBContext_ScanManual(ctx);
    XbSDBContext_ScanAllLibraryFilter(ctx);
    XbSDBContext_RegisterXRefs(ctx);
    XbSDBContext_Release(ctx);
    free(libs.filters);
    free(sects.filters);
    free(xbe);
    return 0;
}
