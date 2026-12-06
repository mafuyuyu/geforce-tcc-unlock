#!/usr/bin/env python3
"""Report the real CUDA-visible VRAM of every GPU (queried inside a context)."""
import ctypes

cuda = ctypes.WinDLL("nvcuda.dll")
cuda.cuInit(0)
n = ctypes.c_int()
cuda.cuDeviceGetCount(ctypes.byref(n))

print(f"{'idx':<3} {'name':<26} {'total GiB':>10} {'free GiB':>10} {'usable%':>8}")
print("-" * 66)
for i in range(n.value):
    dev = ctypes.c_int()
    cuda.cuDeviceGet(ctypes.byref(dev), i)
    name = ctypes.create_string_buffer(256)
    cuda.cuDeviceGetName(name, 256, dev)

    ctx = ctypes.c_void_p()
    if cuda.cuCtxCreate_v2(ctypes.byref(ctx), 0, dev) != 0:
        print(f"{i:<3} {name.value.decode(errors='replace')}: ctx creation failed")
        continue

    total, free = ctypes.c_size_t(), ctypes.c_size_t()
    fn = getattr(cuda, "cuMemGetInfo_v2", None) or cuda.cuMemGetInfo
    rc = fn(ctypes.byref(free), ctypes.byref(total))
    if rc != 0:
        print(f"{i:<3} {name.value.decode(errors='replace')}: cuMemGetInfo rc={rc}")
    else:
        tg, fg = total.value / 2**30, free.value / 2**30
        pct = (fg / tg * 100) if tg else 0
        print(f"{i:<3} {name.value.decode(errors='replace'):<26} {tg:10.2f} {fg:10.2f} {pct:7.1f}%")
    cuda.cuCtxDestroy_v2(ctx)
