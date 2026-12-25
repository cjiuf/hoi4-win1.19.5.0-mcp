//! 多核 Windows PE 序列化器（`CPersistent::WriteMembers`）自动字段偏移反推引擎。
//!
//! 原理（0 硬编码地址，跨版本自适配）：
//!   1. 统计全量 RTTI 虚表 `vt[+0x08]` 的投票最高入口，即为 `CPersistent::Write` 公共基类包装；
//!   2. 所有共享该 `vt[+0x08]` 的类均为 `CPersistent` 持久化子类，其 `vt[+0x10]` 即为
//!      `WriteMembers(this=rcx, writer=rdx)`；
//!   3. 用 `iced-x86` 反汇编 `WriteMembers`，自动跟踪 `this` 与 `writer` 寄存器别名，
//!      识别以下三种 Paradox 序列化惯用法，提取 `(token_id, offset, kind)`：
//!        - 形态 A（直接标量/内嵌对象）：`mov/movzx/movsx/lea r8/r8d, [this+off]` + `mov edx, tok` + `call ...`
//!        - 形态 B（CPdxArray 数组块）：`cmp dword [this+off+0xC], 0` + `mov edx, tok` + `call ...`
//!        - 形态 C（指针子对象块）：`mov reg, [this+off]` + `test reg, reg` + `mov edx, tok` + `call ...`

use crate::commands::read_vt_slot;
use crate::pe::PeImage;
use crate::rtti::RttiMap;
use iced_x86::{Decoder, DecoderOptions, Instruction, Mnemonic, OpKind, Register};
use rayon::prelude::*;
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, HashMap};

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SerializedField {
    pub offset: u32,
    pub token_id: u32,
    pub kind: String, // "u8" | "i16" | "i32" | "i64" | "lea" | "array"
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SerializerSummary {
    pub persistent_write_rva: Option<u32>,
    pub persistent_classes: usize,
    pub extracted_classes: usize,
    pub total_fields: usize,
}

#[derive(Debug, Clone)]
pub struct SerializerCatalogue {
    pub summary: SerializerSummary,
    /// 类名 -> 按 offset 升序去重后的序列化字段列表
    pub fieldmaps: BTreeMap<String, Vec<SerializedField>>,
}

fn reg_slot(reg: Register) -> Option<usize> {
    match reg.full_register() {
        Register::RAX => Some(0),
        Register::RCX => Some(1),
        Register::RDX => Some(2),
        Register::RBX => Some(3),
        Register::RSP => Some(4),
        Register::RBP => Some(5),
        Register::RSI => Some(6),
        Register::RDI => Some(7),
        Register::R8 => Some(8),
        Register::R9 => Some(9),
        Register::R10 => Some(10),
        Register::R11 => Some(11),
        Register::R12 => Some(12),
        Register::R13 => Some(13),
        Register::R14 => Some(14),
        Register::R15 => Some(15),
        _ => None,
    }
}

fn mem_kind(insn: &Instruction) -> &'static str {
    if insn.mnemonic() == Mnemonic::Lea {
        return "lea";
    }
    match insn.memory_size().size() {
        1 => "u8",
        2 => "i16",
        4 => "i32",
        8 => "i64",
        _ => match insn.op0_register().size() {
            1 => "u8",
            2 => "i16",
            4 => "i32",
            _ => "i64",
        },
    }
}

fn parse_write_members(pe: &PeImage, fn_rva: u32, col_offset: u32) -> Vec<SerializedField> {
    let (begin, end) = pe.fn_bounds(fn_rva).unwrap_or((fn_rva, fn_rva + 0x1000));
    let len = (end.saturating_sub(begin) as usize).min(0x8000);
    let Some(bytes) = pe.read(begin, len) else {
        return Vec::new();
    };
    let mut dec = Decoder::with_ip(64, bytes, begin as u64, DecoderOptions::NONE);
    let mut insn = Instruction::default();

    // 记录哪些通用寄存器当前持有 `this` 或 `writer` 指针
    let mut is_this = [false; 16];
    let mut is_writer = [false; 16];
    is_this[1] = true; // RCX = this
    is_writer[2] = true; // RDX = writer

    let mut pend_r8: Option<(u32, &'static str, usize)> = None; // (offset, kind, ins_idx)
    let mut pend_arr: Option<(u32, usize)> = None; // (array_header_off, ins_idx)
    let mut pend_tok: Option<(u32, usize)> = None; // (token_id, ins_idx)
    let mut rcx_is_writer = false;

    let mut by_off: BTreeMap<u32, SerializedField> = BTreeMap::new();
    let mut idx: usize = 0;

    while dec.can_decode() && idx < 4000 {
        dec.decode_out(&mut insn);
        if insn.is_invalid() {
            break;
        }
        idx += 1;
        let m = insn.mnemonic();

        // 1. 寄存器间复制：跟踪 this / writer 别名（以及调用前 `mov rcx, rdi`）
        if m == Mnemonic::Mov
            && insn.op_count() == 2
            && insn.op0_kind() == OpKind::Register
            && insn.op1_kind() == OpKind::Register
        {
            if let (Some(dst), Some(src)) = (reg_slot(insn.op0_register()), reg_slot(insn.op1_register())) {
                // 仅对 64 位寄存器复制传播指针身份
                if insn.op0_register().size() == 8 && insn.op1_register().size() == 8 {
                    let st = is_this[src];
                    let sw = is_writer[src];
                    is_this[dst] = st;
                    is_writer[dst] = sw;
                    if dst == 1 {
                        rcx_is_writer = sw;
                    }
                } else {
                    is_this[dst] = false;
                    is_writer[dst] = false;
                }
            }
            continue;
        }

        // 2. 立即数写入 edx/rdx：捕获 Paradox LexerToken ID
        if m == Mnemonic::Mov
            && insn.op_count() == 2
            && insn.op0_kind() == OpKind::Register
            && reg_slot(insn.op0_register()) == Some(2)
            && matches!(
                insn.op1_kind(),
                OpKind::Immediate32 | OpKind::Immediate32to64 | OpKind::Immediate64 | OpKind::Immediate16
            )
        {
            let v = insn.immediate(1);
            if (1..=0x30000).contains(&v) {
                pend_tok = Some((v as u32, idx));
            } else {
                pend_tok = None;
            }
            is_this[2] = false;
            is_writer[2] = false;
            continue;
        }

        // 3. 形态 A：从 `[this + off]` 装入 `r8`（或 `lea r8, [this + off]`）
        if matches!(m, Mnemonic::Mov | Mnemonic::Movzx | Mnemonic::Movsx | Mnemonic::Movsxd | Mnemonic::Lea)
            && insn.op_count() == 2
            && insn.op0_kind() == OpKind::Register
            && insn.op1_kind() == OpKind::Memory
            && insn.memory_index() == Register::None
        {
            let dst_slot = reg_slot(insn.op0_register());
            let base_slot = reg_slot(insn.memory_base());
            if let (Some(ds), Some(bs)) = (dst_slot, base_slot) {
                if is_this[bs] {
                    let disp = insn.memory_displacement64();
                    if disp >= 0x08 && disp <= 0x4000 {
                        if ds == 8 {
                            pend_r8 = Some((disp as u32, mem_kind(&insn), idx));
                        }
                    }
                }
                // 写入了非保留寄存器，清除该寄存器的 this/writer 标记（若是 rbx/rbp 等且未被覆写则保持）
                if ds != bs {
                    is_this[ds] = false;
                    is_writer[ds] = false;
                    if ds == 1 {
                        rcx_is_writer = false;
                    }
                }
            }
            continue;
        }

        // 4. 形态 B：CPdxArray 判空 `cmp dword ptr [this + off + 0xC], 0`
        if m == Mnemonic::Cmp
            && insn.op_count() == 2
            && insn.op0_kind() == OpKind::Memory
            && insn.memory_index() == Register::None
            && matches!(insn.op1_kind(), OpKind::Immediate8 | OpKind::Immediate8to32 | OpKind::Immediate32)
            && insn.immediate(1) == 0
        {
            if let Some(bs) = reg_slot(insn.memory_base()) {
                if is_this[bs] {
                    let disp = insn.memory_displacement64();
                    if disp >= 0x14 && disp <= 0x4000 && (disp - 0x0C) % 8 == 0 && insn.memory_size().size() == 4 {
                        pend_arr = Some(((disp - 0x0C) as u32, idx));
                    }
                }
            }
            continue;
        }

        // 5. 函数调用结算：确认 `rcx == writer` 且近邻存在 `token_id`
        if m == Mnemonic::Call {
            if rcx_is_writer {
                if let Some((tok, tok_i)) = pend_tok {
                    if idx.saturating_sub(tok_i) <= 8 {
                        if let Some((off, kind, r8_i)) = pend_r8 {
                            if idx.saturating_sub(r8_i) <= 12 {
                                let full_off = off.saturating_add(col_offset);
                                by_off.entry(full_off).or_insert(SerializedField {
                                    offset: full_off,
                                    token_id: tok,
                                    kind: kind.to_string(),
                                });
                            }
                        } else if let Some((arr_off, arr_i)) = pend_arr {
                            if idx.saturating_sub(arr_i) <= 10 {
                                let full_off = arr_off.saturating_add(col_offset);
                                by_off.entry(full_off).or_insert(SerializedField {
                                    offset: full_off,
                                    token_id: tok,
                                    kind: "array".to_string(),
                                });
                            }
                        }
                    }
                }
            }
            // 调用破坏易失寄存器（rax/rcx/rdx/r8/r9/r10/r11）
            for &v in &[0usize, 1, 2, 8, 9, 10, 11] {
                is_this[v] = false;
                is_writer[v] = false;
            }
            rcx_is_writer = false;
            pend_r8 = None;
            pend_arr = None;
            pend_tok = None;
        }
    }

    by_off.into_values().collect()
}

/// 扫描 PE 中所有 `CPersistent` 子类的 `WriteMembers`，自动提取结构化字段偏移表。
pub fn scan_serializers(pe: &PeImage, rtti: &RttiMap) -> SerializerCatalogue {
    // 1. 多数决自动定位 `CPersistent::Write`（全引擎共享的 vt[+0x08] 入口）
    let mut slot8_votes: HashMap<u32, usize> = HashMap::new();
    for vts in rtti.classes.values() {
        for &vt in vts {
            if let Some(s8) = read_vt_slot(pe, vt, 0x08) {
                *slot8_votes.entry(s8).or_insert(0) += 1;
            }
        }
    }
    let persistent_write = slot8_votes
        .into_iter()
        .max_by_key(|&(_, cnt)| cnt)
        .and_then(|(rva, cnt)| if cnt >= 100 { Some(rva) } else { None });

    let Some(pw_rva) = persistent_write else {
        return SerializerCatalogue {
            summary: SerializerSummary {
                persistent_write_rva: None,
                persistent_classes: 0,
                extracted_classes: 0,
                total_fields: 0,
            },
            fieldmaps: BTreeMap::new(),
        };
    };

    // 2. 收集全部 `vt[+0x08] == pw_rva` 的持久化类及其 `WriteMembers = vt[+0x10]`
    //    并附带 MSVC COL.offset，修正多重继承下 CPersistent 子对象相对完整对象的偏移。
    let mut targets: Vec<(String, u32, u32)> = Vec::new();
    for (cls, vts) in &rtti.classes {
        for &vt in vts {
            if read_vt_slot(pe, vt, 0x08) == Some(pw_rva) {
                if let Some(wm) = read_vt_slot(pe, vt, 0x10) {
                    let col_off = rtti.vt_to_col_offset.get(&vt).copied().unwrap_or(0);
                    targets.push((cls.clone(), wm, col_off));
                    break;
                }
            }
        }
    }
    let persistent_classes = targets.len();

    // 3. 多核并行反汇编所有类的 `WriteMembers`
    let parsed: Vec<(String, Vec<SerializedField>)> = targets
        .par_iter()
        .filter_map(|(cls, wm, col_off)| {
            let fields = parse_write_members(pe, *wm, *col_off);
            if fields.is_empty() {
                None
            } else {
                Some((cls.clone(), fields))
            }
        })
        .collect();

    let mut fieldmaps: BTreeMap<String, Vec<SerializedField>> = BTreeMap::new();
    let mut total_fields = 0usize;
    for (cls, fields) in parsed {
        total_fields += fields.len();
        fieldmaps.insert(cls, fields);
    }

    SerializerCatalogue {
        summary: SerializerSummary {
            persistent_write_rva: Some(pw_rva),
            persistent_classes,
            extracted_classes: fieldmaps.len(),
            total_fields,
        },
        fieldmaps,
    }
}
