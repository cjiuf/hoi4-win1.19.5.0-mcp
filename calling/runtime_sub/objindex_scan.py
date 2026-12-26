"""ObjectIndex 底层内存扫描引擎、RSS/堆裁剪与区域序列化辅助模块。"""
from __future__ import annotations

import re
import sys
from array import array

# 缓存 Win32 GetProcessMemoryInfo 与 Linux malloc_trim 句柄，避免在扫描循环里重复加载 DLL
_WIN_RSS_FN = None
_WIN_RSS_INIT = False
_LIBC_TRIM_FN = None
_LIBC_TRIM_INIT = False


def init_win_rss():
    """初始化并缓存 Windows 工作集内存查询函数。"""
    global _WIN_RSS_FN, _WIN_RSS_INIT
    if _WIN_RSS_INIT:
        return _WIN_RSS_FN
    _WIN_RSS_INIT = True
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        import ctypes.wintypes as wt

        class _PMC(ctypes.Structure):
            _fields_ = [
                ("cb", wt.DWORD), ("PageFaultCount", wt.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        psapi = ctypes.WinDLL("psapi")
        k32 = ctypes.WinDLL("kernel32")
        k32.GetCurrentProcess.restype = ctypes.c_void_p
        psapi.GetProcessMemoryInfo.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(_PMC),
            ctypes.c_ulong,
        ]
        cur_proc = k32.GetCurrentProcess()
        pmc = _PMC()
        pmc_cb = ctypes.sizeof(_PMC)
        pmc.cb = pmc_cb

        def _get():
            if psapi.GetProcessMemoryInfo(cur_proc, ctypes.byref(pmc), pmc_cb):
                return int(pmc.WorkingSetSize) // (1024 * 1024)
            return 0

        _WIN_RSS_FN = _get
    except (OSError, AttributeError, ValueError):
        _WIN_RSS_FN = None
    return _WIN_RSS_FN


def rss_mb() -> int:
    """读取当前进程常驻内存（MB）。"""
    if sys.platform == "win32":
        fn = init_win_rss()
        if fn is None:
            return 0
        try:
            return fn()
        except OSError:
            return 0
    try:
        with open("/proc/self/status", encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("VmRSS"):
                    return int(line.split()[1]) // 1024
    except (OSError, ValueError, IndexError):
        return 0
    return 0


def trim_heap() -> None:
    """在 Linux 下将空闲堆页归还操作系统，防止 RSS 持续攀升。"""
    global _LIBC_TRIM_FN, _LIBC_TRIM_INIT
    if sys.platform == "win32":
        return
    if not _LIBC_TRIM_INIT:
        _LIBC_TRIM_INIT = True
        try:
            import ctypes
            _LIBC_TRIM_FN = ctypes.CDLL("libc.so.6").malloc_trim
        except (OSError, AttributeError):
            _LIBC_TRIM_FN = None
    if _LIBC_TRIM_FN is not None:
        try:
            _LIBC_TRIM_FN(0)
        except OSError:
            return


def read_chunk(proc, addr: int, buf: bytearray, n: int) -> int:
    """优先使用 try_read_into 零拷贝读入缓冲；兼容仅提供 try_read 的测试替身。"""
    fn = getattr(proc, "try_read_into", None)
    if fn is not None:
        return fn(addr, buf, n)
    data = proc.try_read(addr, n)
    if not data:
        return 0
    got = len(data)
    buf[:got] = data
    return got


def proc_start_ticks(pid: int) -> int:
    """获取进程创建时间指纹，防止重启后同 PID 被操作系统复用导致误读旧缓存。"""
    if not pid:
        return 0
    if sys.platform == "win32":
        try:
            import ctypes
            import ctypes.wintypes as wt
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            h = k32.OpenProcess(0x1000, False, int(pid))
            if not h:
                return 0
            try:
                ct, et, kt, ut = wt.FILETIME(), wt.FILETIME(), wt.FILETIME(), wt.FILETIME()
                if k32.GetProcessTimes(
                    h, ctypes.byref(ct), ctypes.byref(et),
                    ctypes.byref(kt), ctypes.byref(ut),
                ):
                    return (ct.dwHighDateTime << 32) | ct.dwLowDateTime
            finally:
                k32.CloseHandle(h)
        except (OSError, AttributeError, ValueError):
            return 0
        return 0
    try:
        with open("/proc/%d/stat" % int(pid), encoding="utf-8") as f:
            return int(f.read().rsplit(")", 1)[1].split()[19])
    except (OSError, ValueError, IndexError):
        return 0


def plain_cls_name(name: str) -> str:
    """剥离 Linux Itanium 长度前缀（如 '22CNationalFocusDatabase' -> 'CNationalFocusDatabase'）。"""
    return re.sub(r"^\d+", "", name or "")


def pack_regions(region_set) -> bytes:
    """把 {(start, end), ...} 紧凑序列化为 uint64 扁平字节流。"""
    if not region_set:
        return b""
    flat = array("Q")
    for s, e in sorted(region_set):
        flat.append(int(s))
        flat.append(int(e))
    return flat.tobytes()


def unpack_regions(raw: bytes) -> set:
    """反序列化 pack_regions 生成的 uint64 区域字节流。"""
    if not raw:
        return set()
    flat = array("Q")
    flat.frombytes(raw)
    return {(flat[i], flat[i + 1]) for i in range(0, len(flat) - 1, 2)}


def _try_fastmem_flat(proc, region_list, want_vptrs, max_hits: int, chunk_size: int):
    try:
        import fastmem as _fm
        return _fm.scan_vptrs_flat(
            proc, region_list, want_vptrs,
            max_hits=max_hits, chunk_mb=max(1, chunk_size >> 20),
        )
    except Exception:
        return None


def _try_fastmem_arrays(proc, regions, target_list, max_per_class=None, chunk_mb: int = 4):
    try:
        import fastmem as _fm
        kw = {"chunk_mb": chunk_mb}
        if max_per_class is not None:
            kw["max_per_class"] = max_per_class
        return _fm.scan_vtables_arrays(proc, regions, target_list, **kw)
    except Exception:
        return None


def _match_chunk_vptrs(np, arr, targets, lo: int, hi: int, single: bool, t0):
    if single:
        return np.nonzero(arr == t0)[0]
    cand = np.nonzero((arr >= lo) & (arr <= hi))[0]
    if not cand.size:
        return cand
    vals = arr[cand]
    pos = np.clip(np.searchsorted(targets, vals), 0, targets.size - 1)
    return cand[targets[pos] == vals]


def scan_regions_for_vptrs(
    proc,
    region_list,
    want_vptrs,
    np_loader,
    max_hits: int = 5000,
    chunk_size: int = 4 << 20,
):
    """复用固定缓冲扫描指定区域内任意个 8 字节对齐 vptr；可用时自动切至 Rust 多核扩展。"""
    if not region_list or not want_vptrs:
        return []
    fast = _try_fastmem_flat(proc, region_list, want_vptrs, max_hits, chunk_size)
    if fast is not None:
        return fast
    np = np_loader()
    targets = np.array(sorted({int(v) for v in want_vptrs}), dtype=np.uint64)
    lo, hi = int(targets[0]), int(targets[-1])
    single, t0 = targets.size == 1, targets[0]
    buf = bytearray(chunk_size)
    mv = memoryview(buf)
    hits = []
    for rg in region_list:
        a = (rg["start"] + 7) & ~7
        end = rg["end"]
        while a < end:
            n = min(chunk_size, end - a) & ~7
            if n <= 0:
                break
            got = read_chunk(proc, a, buf, n) & ~7
            if got >= 8:
                arr = np.frombuffer(mv[:got], dtype=np.uint64)
                idx = _match_chunk_vptrs(np, arr, targets, lo, hi, single, t0)
                if idx.size:
                    room = max_hits - len(hits)
                    take = idx[:room] if idx.size >= room else idx
                    hits.extend((np.int64(a) + take.astype(np.int64) * np.int64(8)).tolist())
                    if idx.size >= room:
                        del arr
                        return hits
                del arr
            a += n
    return hits


def merge_hits(out, base_addr: int, cand_idx, vals, targets, np, max_per_class=None) -> int:
    """向量化分组并按 vtable 批量追加到 array('q')，替代百万次 Python 循环。"""
    idx = np.clip(np.searchsorted(targets, vals), 0, targets.size - 1)
    good = targets[idx] == vals
    if not np.any(good):
        return 0
    g_vals = vals[good]
    g_addrs = np.int64(base_addr) + cand_idx[good].astype(np.int64) * np.int64(8)
    if g_vals.size > 1:
        order = np.argsort(g_vals, kind="mergesort")
        g_vals = g_vals[order]
        g_addrs = g_addrs[order]
    uniq, starts = np.unique(g_vals, return_index=True)
    ends = np.append(starts[1:], g_vals.size)
    added = 0
    for v_u64, s_i, e_i in zip(uniq.tolist(), starts.tolist(), ends.tolist()):
        lst = out.get(v_u64)
        if lst is None:
            lst = out[v_u64] = array("q")
        end_i = e_i if max_per_class is None else min(e_i, s_i + max(0, max_per_class - len(lst)))
        if end_i > s_i:
            lst.frombytes(g_addrs[s_i:end_i].tobytes())
            added += end_i - s_i
    return added


def scan_vtables_into(
    proc,
    regions,
    target_list,
    np_loader,
    out=None,
    max_per_class=None,
    progress=None,
    mem_limit_mb=None,
    chunk_size: int = 4 << 20,
    rss_fn=None,
    trim_fn=None,
):
    """将指定区域内的目标 vtable 命中写入 `out` 字典，返回 `(out, added, aborted)`。"""
    is_fresh = out is None
    fast = _try_fastmem_arrays(proc, regions, target_list, max_per_class=max_per_class, chunk_mb=max(1, chunk_size >> 20))
    if fast is not None:
        if is_fresh:
            added = sum(len(v) for v in fast.values())
            return fast, added, False
        added = 0
        for vp, addrs in fast.items():
            lst = out.get(vp)
            if lst is None:
                out[vp] = addrs
            else:
                lst.extend(addrs)
            added += len(addrs)
        return out, added, False

    if out is None:
        out = {}
    if not target_list or not regions:
        return out, 0, False
    np = np_loader()
    targets = np.array(sorted(target_list), dtype=np.uint64)
    lo, hi = int(targets[0]), int(targets[-1])
    buf = bytearray(chunk_size)
    mv = memoryview(buf)
    rss_step = 64 << 20
    bytes_since_rss = 0
    added = 0
    aborted = False
    rss_reader = rss_fn or rss_mb
    trimmer = trim_fn or trim_heap

    for ri, rg in enumerate(regions):
        if aborted:
            break
        if progress:
            progress(ri, len(regions))
        a = (rg["start"] + 7) & ~7
        end = rg["end"]
        while a < end:
            n = min(chunk_size, end - a) & ~7
            if n <= 0:
                break
            got = read_chunk(proc, a, buf, n) & ~7
            if got >= 8:
                arr = np.frombuffer(mv[:got], dtype=np.uint64)
                cand = np.nonzero((arr >= lo) & (arr <= hi))[0]
                if cand.size:
                    vals = arr[cand]
                    added += merge_hits(out, a, cand, vals, targets, np, max_per_class)
                    del vals
                del cand, arr
            a += n
            if mem_limit_mb is not None:
                bytes_since_rss += n
                if bytes_since_rss >= rss_step:
                    bytes_since_rss = 0
                    trimmer()
                    if rss_reader() > mem_limit_mb:
                        aborted = True
                        break
    return out, added, aborted
