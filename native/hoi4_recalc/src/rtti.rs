//! 多核 MSVC x64 RTTI 全量扫描器：
//! TypeDescriptor (`.?AV...@@`) -> RTTICompleteObjectLocator -> `.rdata`/`.data` vtable RVAs。

use crate::pe::{read_u32, read_u64, PeImage};
use rayon::prelude::*;
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, HashMap};

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct RttiStats {
    pub type_descriptors: usize,
    pub object_locators: usize,
    pub vtables: usize,
    pub classes: usize,
    pub decorated_classes: usize,
}

#[derive(Debug, Clone)]
pub struct RttiMap {
    pub stats: RttiStats,
    /// 精简类名（如 `CState`） -> 排序去重后的 vtable RVA 列表
    pub classes: BTreeMap<String, Vec<u32>>,
    /// 原始 MSVC 修饰名（如 `.?AVCState@@`） -> vtable RVA 列表
    pub decorated: BTreeMap<String, Vec<u32>>,
    /// vtable RVA -> 精简类名
    #[allow(dead_code)]
    pub vt_to_class: HashMap<u32, String>,
    /// vtable RVA -> MSVC RTTICompleteObjectLocator.offset（次基类相对完整对象的 this 偏移）
    pub vt_to_col_offset: HashMap<u32, u32>,
}

/// 将 MSVC 修饰名规约为与 `calling/rtti_win.py::plain_name` 完全一致的简明类名：
/// - `.?AVCState@@` -> `CState`
/// - `.?AUFoo@@` -> `Foo`
/// - `.?AV?$T@VArg@@@@` -> `T`
pub fn plain_name(decorated: &str) -> String {
    let s = if let Some(rest) = decorated.strip_prefix(".?AV") {
        rest
    } else if let Some(rest) = decorated.strip_prefix(".?AU") {
        rest
    } else {
        decorated
    };
    if let Some(rest) = s.strip_prefix("?$") {
        return rest.split('@').next().unwrap_or(rest).to_string();
    }
    let first = s.split("@@").next().unwrap_or(s);
    first.split('@').next().unwrap_or(first).to_string()
}

/// 扫描 PE 镜像的全部 MSVC RTTI（与 `research/windows/rtti_win.py` 算法同源，多核加速）。
pub fn scan_rtti(pe: &PeImage) -> RttiMap {
    let data = &pe.data;
    let ib = pe.meta.image_base;
    let ib_end = ib.saturating_add(pe.meta.size_of_image as u64);

    // 1. 扫描 TypeDescriptor（匹配 `.?AV...@@`，与 rtti_win.py 保持 100% 口径对齐）
    let mut tds: HashMap<u32, String> = HashMap::with_capacity(32_768);
    let mut i = 0usize;
    while i + 6 < data.len() {
        if let Some(rel) = data[i..].windows(4).position(|w| w == b".?AV") {
            let start = i + rel;
            i = start + 4;
            let Some(nul_rel) = data[start..data.len().min(start + 320)]
                .iter()
                .position(|&b| b == 0)
            else {
                continue;
            };
            let name_bytes = &data[start..start + nul_rel];
            if name_bytes.len() < 6 || name_bytes.len() > 300 || !name_bytes.ends_with(b"@@") {
                continue;
            }
            let Some(str_rva) = pe.off2rva(start) else {
                continue;
            };
            if str_rva < 0x10 {
                continue;
            }
            let td_rva = str_rva - 0x10;
            let Some(pvf) = pe.u64_at(td_rva) else {
                continue;
            };
            if pvf < ib || pvf >= ib_end {
                continue;
            }
            let name = String::from_utf8_lossy(name_bytes).into_owned();
            tds.insert(td_rva, name);
        } else {
            break;
        }
    }

    // 2. 并行扫描全部节（4 字节对齐）中的 RTTICompleteObjectLocator:
    //    +0x00 signature == 1 (x64)
    //    +0x04 offset (该虚表对应子对象相对完整对象首地址的 this 偏移)
    //    +0x0C pTypeDescriptor (RVA) in tds
    //    +0x14 pSelf (RVA) == col_rva
    let cols_vec: Vec<(u32, u32, u32)> = pe
        .meta
        .sections
        .par_iter()
        .filter(|s| s.name == ".rdata" || s.name == ".data")
        .flat_map(|s| {
            let start = s.raw as usize;
            let len = (s.rawsize as usize).min(data.len().saturating_sub(start));
            if len < 0x18 {
                return Vec::new();
            }
            let blob = &data[start..start + len];
            let mut found = Vec::new();
            let mut off = 0usize;
            while off + 0x18 <= blob.len() {
                if read_u32(blob, off) == 1 {
                    let col_rva = s.va + off as u32;
                    let self_rva = read_u32(blob, off + 0x14);
                    if self_rva == col_rva {
                        let td_rva = read_u32(blob, off + 0x0C);
                        if tds.contains_key(&td_rva) {
                            let this_off = read_u32(blob, off + 0x04);
                            found.push((col_rva, td_rva, this_off));
                        }
                    }
                }
                off += 4;
            }
            found
        })
        .collect();

    let mut cols: HashMap<u32, (u32, u32)> = HashMap::with_capacity(cols_vec.len());
    let mut col_va_to_rva: HashMap<u64, u32> = HashMap::with_capacity(cols_vec.len());
    for (col_rva, td_rva, this_off) in cols_vec {
        cols.insert(col_rva, (td_rva, this_off));
        col_va_to_rva.insert(ib + col_rva as u64, col_rva);
    }

    // 3. 并行扫描 `.rdata` 与 `.data`（8 字节对齐）中指向 COL 的槽位 -> 下一槽位 (+8) 即 vtable RVA
    let vt_hits: Vec<(u32, u32)> = pe
        .meta
        .sections
        .par_iter()
        .filter(|s| s.name == ".rdata" || s.name == ".data")
        .flat_map(|s| {
            let start = s.raw as usize;
            let len = (s.rawsize as usize).min(data.len().saturating_sub(start));
            let blob = &data[start..start + len];
            let mut found = Vec::new();
            let mut off = 0usize;
            while off + 8 <= blob.len() {
                let val = read_u64(blob, off);
                if let Some(&col_rva) = col_va_to_rva.get(&val) {
                    let vt_rva = s.va + off as u32 + 8;
                    found.push((vt_rva, col_rva));
                }
                off += 8;
            }
            found
        })
        .collect();

    let mut classes: BTreeMap<String, Vec<u32>> = BTreeMap::new();
    let mut decorated: BTreeMap<String, Vec<u32>> = BTreeMap::new();
    let mut vt_to_class: HashMap<u32, String> = HashMap::with_capacity(vt_hits.len());
    let mut vt_to_col_offset: HashMap<u32, u32> = HashMap::with_capacity(vt_hits.len());

    for (vt_rva, col_rva) in vt_hits {
        if let Some(&(td_rva, this_off)) = cols.get(&col_rva) {
            if let Some(dec) = tds.get(&td_rva) {
                let pn = plain_name(dec);
                decorated.entry(dec.clone()).or_default().push(vt_rva);
                classes.entry(pn.clone()).or_default().push(vt_rva);
                vt_to_class.insert(vt_rva, pn);
                vt_to_col_offset.insert(vt_rva, this_off);
            }
        }
    }

    for v in classes.values_mut() {
        v.sort_unstable();
        v.dedup();
    }
    for v in decorated.values_mut() {
        v.sort_unstable();
        v.dedup();
    }

    let stats = RttiStats {
        type_descriptors: tds.len(),
        object_locators: cols.len(),
        vtables: vt_to_class.len(),
        classes: classes.len(),
        decorated_classes: decorated.len(),
    };

    RttiMap {
        stats,
        classes,
        decorated,
        vt_to_class,
        vt_to_col_offset,
    }
}

impl RttiMap {
    pub fn first_vt(&self, cls: &str) -> Option<u32> {
        self.classes.get(cls).and_then(|v| v.first().copied())
    }

    pub fn vts(&self, cls: &str) -> Option<&[u32]> {
        self.classes.get(cls).map(|v| v.as_slice())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::pe::build_test_pe;

    #[test]
    fn plain_name_normalizes_msvc_decorated_names() {
        assert_eq!(plain_name(".?AVCState@@"), "CState");
        assert_eq!(plain_name(".?AUSShipData@@"), "SShipData");
        assert_eq!(plain_name(".?AV?$CArray@H@@"), "CArray");
        assert_eq!(plain_name(".?AVInner@Outer@@"), "Inner");
        assert_eq!(plain_name("PlainRaw"), "PlainRaw");
    }

    #[test]
    fn scan_rtti_resolves_primary_and_secondary_vtables_in_synthetic_pe() {
        let ib = 0x14000_0000u64;
        let rdata_va = 0x2000u32;
        let mut rdata = vec![0u8; 0x300];

        // 1) TypeDescriptor @ RVA 0x2020 (off 0x20):
        //    +0x00 pVFTable (需落在 [ib, ib+size_of_image))
        //    +0x10 name = ".?AVCState@@\0"
        let td_off = 0x20usize;
        let td_rva = rdata_va + td_off as u32;
        rdata[td_off..td_off + 8].copy_from_slice(&(ib + 0x2000).to_le_bytes());
        let name = b".?AVCState@@\0";
        rdata[td_off + 0x10..td_off + 0x10 + name.len()].copy_from_slice(name);

        // 2) 主 COL @ RVA 0x2080 (offset = 0) & 次基类 COL @ RVA 0x20A0 (offset = 0x18)
        let write_col = |buf: &mut [u8], off: usize, this_off: u32| {
            let col_rva = rdata_va + off as u32;
            buf[off..off + 4].copy_from_slice(&1u32.to_le_bytes()); // signature = 1 (x64)
            buf[off + 0x04..off + 0x08].copy_from_slice(&this_off.to_le_bytes());
            buf[off + 0x0C..off + 0x10].copy_from_slice(&td_rva.to_le_bytes());
            buf[off + 0x14..off + 0x18].copy_from_slice(&col_rva.to_le_bytes());
        };
        write_col(&mut rdata, 0x80, 0x0);
        write_col(&mut rdata, 0xA0, 0x18);

        // 3) vtable[-1] 指向 COL VA -> vtable RVA 为槽位 + 8
        rdata[0x100..0x108].copy_from_slice(&(ib + 0x2080).to_le_bytes()); // vt1 = 0x2108
        rdata[0x140..0x148].copy_from_slice(&(ib + 0x20A0).to_le_bytes()); // vt2 = 0x2148

        let pe = build_test_pe(&[], &rdata, &[]);
        let rtti = scan_rtti(&pe);

        assert_eq!(rtti.stats.type_descriptors, 1);
        assert_eq!(rtti.stats.object_locators, 2);
        assert_eq!(rtti.stats.vtables, 2);
        assert_eq!(rtti.stats.classes, 1);
        assert_eq!(rtti.first_vt("CState"), Some(0x2108));
        assert_eq!(rtti.vts("CState"), Some(&[0x2108, 0x2148][..]));
        assert_eq!(rtti.vt_to_col_offset.get(&0x2108), Some(&0));
        assert_eq!(rtti.vt_to_col_offset.get(&0x2148), Some(&0x18));
    }
}
