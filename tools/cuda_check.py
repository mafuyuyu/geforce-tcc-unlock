#!/usr/bin/env python3
"""CUDA functional check: create a context and allocate/free 64 MiB on every GPU."""
import ctypes, sys

cuda = ctypes.WinDLL("nvcuda.dll")
rc = cuda.cuInit(0)
print(f"cuInit -> {rc}")
if rc != 0:
    sys.exit("cuInit failed")

n = ctypes.c_int()
cuda.cuDeviceGetCount(ctypes.byref(n))
print(f"CUDA devices: {n.value}\n")

fails = 0
for i in range(n.value):
    dev = ctypes.c_int()
    cuda.cuDeviceGet(ctypes.byref(dev), i)
    name = ctypes.create_string_buffer(256)
    cuda.cuDeviceGetName(name, 256, dev)
    nm = name.value.decode(errors="replace")

    ctx = ctypes.c_void_p()
    rc = cuda.cuCtxCreate_v2(ctypes.byref(ctx), 0, dev)
    if rc != 0:
        print(f"  [{i}] {nm:<26} context creation FAILED rc={rc}")
        fails += 1
        continue

    ptr = ctypes.c_void_p()
    rc = cuda.cuMemAlloc_v2(ctypes.byref(ptr), ctypes.c_size_t(64 << 20))
    if rc == 0:
        cuda.cuMemFree_v2(ptr)
    else:
        fails += 1
    print(f"  [{i}] {nm:<26} ctx+64MiB alloc -> {'OK' if rc == 0 else f'FAIL rc={rc}'}")
    cuda.cuCtxDestroy_v2(ctx)

print("\nResult:", "all passed" if fails == 0 else f"{fails} device(s) failed")
sys.exit(0 if fails == 0 else 1)
