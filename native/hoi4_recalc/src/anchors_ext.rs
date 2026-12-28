//! 扩展跨版本静态锚点推导（`anchors_ext.rs`）：
//! 覆盖 Wave 4 国际市场/装备容器、全局数据库与运行时基础、编制费用辅助、
//! 和谈构造器以及集团军/作战计划辅助函数，零硬编码版本地址。

use crate::anchors::{decode_fn, ins_near_target, AnchorResult};
use crate::commands::{ActionSpec, CommandCatalogue};
use crate::pe::PeImage;
use crate::rtti::RttiMap;
use iced_x86::{Decoder, DecoderOptions, Instruction, Mnemonic, OpKind, Register};
use std::collections::{BTreeMap, HashMap, HashSet};

/// 从任意精确地址 `start_rva` 开始解码最多 `max_bytes` 字节（不回退到 `.pdata` 函数头）。
fn decode_range(pe: &PeImage, start_rva: u32, max_bytes: usize) -> Vec<Instruction> {
    let Some(bytes) = pe.read(start_rva, max_bytes) else {
        return Vec::new();
    };
    let mut dec = Decoder::with_ip(64, bytes, start_rva as u64, DecoderOptions::NONE);
    let mut out = Vec::new();
    let mut insn = Instruction::default();
    while dec.can_decode() {
        dec.decode_out(&mut insn);
        if insn.is_invalid() {
            break;
        }
        out.push(insn);
    }
    out
}

/// 收集函数中全部直接 `call` 目标（保持出现顺序）。
fn fn_direct_calls(pe: &PeImage, fn_rva: u32, max_bytes: usize) -> Vec<u32> {
    decode_fn(pe, fn_rva, max_bytes)
        .iter()
        .filter(|ins| ins.mnemonic() == Mnemonic::Call)
        .filter_map(ins_near_target)
        .collect()
}

/// 收集函数中全部直接 `call` / `jmp` 外部目标（排除函数体内跳转）。
fn fn_branch_targets(pe: &PeImage, fn_rva: u32, max_bytes: usize) -> Vec<(Mnemonic, u32)> {
    let (b, e) = pe.fn_bounds(fn_rva).unwrap_or((fn_rva, fn_rva + max_bytes as u32));
    decode_fn(pe, fn_rva, max_bytes)
        .iter()
        .filter(|ins| matches!(ins.mnemonic(), Mnemonic::Call | Mnemonic::Jmp))
        .filter_map(|ins| {
            let tgt = ins_near_target(ins)?;
            if tgt >= b && tgt < e {
                return None;
            }
            Some((ins.mnemonic(), tgt))
        })
        .collect()
}

/// 从 `OP_DELETE_SIZED` 跟踪无条件 `jmp` 链，定位单参 `operator delete(void*)`。
fn resolve_op_delete(pe: &PeImage, op_delete_sized: Option<u32>) -> Option<u32> {
    let mut cur = op_delete_sized?;
    let mut last_jmp: Option<u32> = None;
    for _ in 0..4 {
        let insns = decode_fn(pe, cur, 0x20);
        let first = insns.first()?;
        if first.mnemonic() == Mnemonic::Jmp {
            if let Some(tgt) = ins_near_target(first) {
                last_jmp = Some(tgt);
                cur = tgt;
                continue;
            }
        }
        break;
    }
    last_jmp
}

fn find_unique_fn_by_str(pe: &PeImage, needle: &str) -> Option<u32> {
    let rvas = pe.find_cstr_rvas(needle);
    if rvas.is_empty() {
        return None;
    }
    let wanted: HashSet<u32> = rvas.into_iter().collect();
    let leas = pe.scan_text_leas(&wanted);
    let mut fns: Vec<u32> = leas
        .values()
        .flatten()
        .map(|&s| pe.fn_start(s))
        .collect();
    fns.sort_unstable();
    fns.dedup();
    if fns.len() == 1 {
        Some(fns[0])
    } else {
        None
    }
}

/// 1. Wave 4 国际市场、装备容器与日期时钟（6 项）。
fn resolve_market_and_storage(
    pe: &PeImage,
    cmds: &CommandCatalogue,
    actions: &BTreeMap<String, ActionSpec>,
    g_gamestate: Option<u32>,
    fn_post: Option<u32>,
    out: &mut BTreeMap<String, AnchorResult>,
) {
    let mut eq_ctor: Option<u32> = None;
    let mut eq_add: Option<u32> = None;
    let mut fn_can_make: Option<u32> = None;
    let mut fn_make: Option<u32> = None;
    let mut gs_market: Option<u32> = None;
    let mut gs_date_tick: Option<u32> = None;

    if let (Some(pctor), Some(fp), Some(gs_rva)) = (
        actions.get("CRequestEquipmentPurchaseAction").and_then(|a| a.param_ctor),
        fn_post,
        g_gamestate,
    ) {
        let mut wanted = HashSet::new();
        wanted.insert(pctor);
        let callers = pe.scan_text_calls(&wanted);
        let mut cand_fns: Vec<u32> = callers
            .get(&pctor)
            .map(|sites| sites.iter().map(|&s| pe.fn_start(s)).collect())
            .unwrap_or_default();
        cand_fns.sort_unstable();
        cand_fns.dedup();

        // 唯一同时调用 CRequestEquipmentPurchaseAction::param_ctor 与 FN_POST 的控制台/脚本入口函数
        let mut dispatcher: Option<u32> = None;
        for &cfn in &cand_fns {
            let cs = fn_direct_calls(pe, cfn, 0x1800);
            if cs.contains(&fp) {
                dispatcher = Some(cfn);
                break;
            }
        }

        if let Some(dfn) = dispatcher {
            let insns = decode_fn(pe, dfn, 0x1800);
            let mut pctor_idx: Option<usize> = None;
            for (idx, ins) in insns.iter().enumerate() {
                if ins.mnemonic() == Mnemonic::Call && ins_near_target(ins) == Some(pctor) {
                    pctor_idx = Some(idx);
                    break;
                }
            }
            // 从 param_ctor 调用点往回：上一条直接 call 是 MakeContractDefinition；
            // 紧邻其前的 `mov edx, [rax + GS_DATE_TICK]`（读取 G_GAMESTATE）是 GS_DATE_TICK；
            // 再往前 `mov rdi, [rax + GS_INTERNATIONAL_MARKET]` + 紧接 call 是 CanMakeContractDefinition。
            if let Some(pidx) = pctor_idx {
                for j in (0..pidx).rev() {
                    if insns[j].mnemonic() == Mnemonic::Call {
                        if let Some(t) = ins_near_target(&insns[j]) {
                            fn_make = Some(t);
                            // 往前找最近的 `mov r32, [reg + disp]`（GS_DATE_TICK）
                            for k in (j.saturating_sub(24)..j).rev() {
                                let ik = &insns[k];
                                if ik.mnemonic() == Mnemonic::Mov
                                    && ik.op_count() == 2
                                    && ik.op0_kind() == OpKind::Register
                                    && ik.op0_register().size() == 4
                                    && ik.op1_kind() == OpKind::Memory
                                    && ik.memory_index() == Register::None
                                    && ik.memory_base() != Register::RSP
                                {
                                    let d = ik.memory_displacement64() as u32;
                                    if (0x200..=0x800).contains(&d) {
                                        // 确认之前 8 条指令内加载了 G_GAMESTATE
                                        let has_gs = insns[k.saturating_sub(8)..k].iter().any(|p| {
                                            p.is_ip_rel_memory_operand()
                                                && (p.ip_rel_memory_address() as u32) == gs_rva
                                        });
                                        if has_gs {
                                            gs_date_tick = Some(d);
                                            break;
                                        }
                                    }
                                }
                            }
                            break;
                        }
                    }
                }

                // 在 pctor 之前查找加载 G_GAMESTATE 后读取 `[reg + GS_INTERNATIONAL_MARKET]` 并立即调用 CanMakeContractDefinition
                for j in 0..pidx {
                    let ins = &insns[j];
                    if ins.mnemonic() == Mnemonic::Mov
                        && ins.op_count() == 2
                        && ins.op0_kind() == OpKind::Register
                        && ins.op0_register().size() == 8
                        && ins.op1_kind() == OpKind::Memory
                        && ins.memory_index() == Register::None
                        && ins.memory_base() != Register::RSP
                    {
                        let d = ins.memory_displacement64() as u32;
                        if (0x200..=0x800).contains(&d) && Some(d) != gs_date_tick {
                            let has_gs = insns[j.saturating_sub(6)..j].iter().any(|p| {
                                p.is_ip_rel_memory_operand()
                                    && (p.ip_rel_memory_address() as u32) == gs_rva
                            });
                            if has_gs {
                                // 后 8 条指令内的首个直接 call 为 CanMakeContractDefinition
                                for k in (j + 1)..(j + 10).min(pidx) {
                                    if insns[k].mnemonic() == Mnemonic::Call {
                                        if let Some(t) = ins_near_target(&insns[k]) {
                                            if Some(t) != fn_make {
                                                gs_market = Some(d);
                                                fn_can_make = Some(t);
                                                break;
                                            }
                                        }
                                    }
                                }
                                if fn_can_make.is_some() {
                                    break;
                                }
                            }
                        }
                    }
                }
            }

            // EQ_STORAGE_CTOR：识别 dfn 中被直接调用且具有「写 [rcx] 虚表 + 连续两次相同数组初始化调用」特征的构造器；
            // EQ_STORAGE_ADD：dfn 中调用的辅助填充函数，其首个 call 为 EQ_STORAGE_CTOR，最后一个 call 即 EQ_STORAGE_ADD。
            let top_calls = fn_direct_calls(pe, dfn, 0x1800);
            for &c in &top_calls {
                if looks_like_eq_storage_ctor(pe, c) {
                    eq_ctor = Some(c);
                    break;
                }
            }
            if let Some(ec) = eq_ctor {
                let op_new = cmds.runtime.op_new;
                let op_del = cmds.runtime.op_delete_sized;
                for &c in &top_calls {
                    if c == ec || Some(c) == op_new || Some(c) == op_del {
                        continue;
                    }
                    let sub_calls = fn_direct_calls(pe, c, 0x400);
                    // 0x1227410: 首个 call 为 EQ_STORAGE_CTOR，紧邻首次 OP_DELETE_SIZED 之前的 call 即 EQ_STORAGE_ADD
                    if sub_calls.first() == Some(&ec) {
                        if let Some(dpos) = op_del.and_then(|d| sub_calls.iter().position(|&x| x == d)) {
                            if dpos >= 2 && sub_calls[dpos - 1] != ec {
                                eq_add = Some(sub_calls[dpos - 1]);
                                break;
                            }
                        }
                    }
                }
            }
        }
    }

    insert_opt(out, "EQ_STORAGE_CTOR", eq_ctor, "CRequestEquipmentPurchaseAction dispatcher -> CEquipmentStorage::ctor");
    insert_opt(out, "EQ_STORAGE_ADD", eq_add, "CRequestEquipmentPurchaseAction helper (1st=ctor, last=Add)");
    insert_opt(out, "MARKET_FN_CAN_MAKE_CONTRACT", fn_can_make, "CRequestEquipmentPurchaseAction dispatcher CanMakeContractDefinition");
    insert_opt(out, "MARKET_FN_MAKE_CONTRACT", fn_make, "CRequestEquipmentPurchaseAction dispatcher MakeContractDefinition");
    insert_opt(out, "GS_INTERNATIONAL_MARKET", gs_market, "CRequestEquipmentPurchaseAction dispatcher `[G_GAMESTATE+off]`");
    insert_opt(out, "GS_DATE_TICK", gs_date_tick, "CRequestEquipmentPurchaseAction dispatcher `[G_GAMESTATE+off]` date_tick");
}

fn looks_like_eq_storage_ctor(pe: &PeImage, fn_rva: u32) -> bool {
    let insns = decode_fn(pe, fn_rva, 0x80);
    if insns.len() < 8 {
        return false;
    }
    let mut writes_vptr = false;
    let mut calls: Vec<u32> = Vec::new();
    for ins in insns.iter().take(24) {
        if ins.mnemonic() == Mnemonic::Lea
            && ins.is_ip_rel_memory_operand()
            && pe.is_in_section(ins.ip_rel_memory_address() as u32, ".rdata")
        {
            writes_vptr = true;
        } else if ins.mnemonic() == Mnemonic::Call {
            if let Some(t) = ins_near_target(ins) {
                calls.push(t);
            }
        }
    }
    writes_vptr && calls.len() >= 2 && calls[0] == calls[1]
}

/// 2. 全局数据库、脚本变量注册表、控制台、空槽虚表与可生产校验（8 项）。
fn resolve_globals_and_runtime(
    pe: &PeImage,
    rtti: &RttiMap,
    cmds: &CommandCatalogue,
    out: &mut BTreeMap<String, AnchorResult>,
) {
    // 2.1 OP_DELETE (单参 operator delete)
    let op_del = resolve_op_delete(pe, cmds.runtime.op_delete_sized);
    insert_opt(out, "OP_DELETE", op_del, "follow unconditional jmp chain from OP_DELETE_SIZED");

    // 2.2 G_EQUIPMENT_DB: CEquipmentDatabase vt -> 唯一 ctor -> 唯一调用点后的 `mov [rip+G], rax`
    let mut g_eq_db: Option<u32> = None;
    if let Some(eq_vt) = rtti.first_vt("CEquipmentDatabase") {
        let mut w = HashSet::new();
        w.insert(eq_vt);
        let leas = pe.scan_text_leas(&w);
        if let Some(sites) = leas.get(&eq_vt) {
            if let Some(&first_site) = sites.first() {
                let ctor = pe.fn_start(first_site);
                let mut wc = HashSet::new();
                wc.insert(ctor);
                let calls = pe.scan_text_calls(&wc);
                if let Some(csites) = calls.get(&ctor) {
                    if let Some(&call_site) = csites.first() {
                        let insns = decode_range(pe, call_site, 0x30);
                        for ins in insns.iter().take(6) {
                            if ins.mnemonic() == Mnemonic::Mov
                                && ins.op_count() == 2
                                && ins.op0_kind() == OpKind::Memory
                                && ins.is_ip_rel_memory_operand()
                                && ins.op1_kind() == OpKind::Register
                                && ins.op1_register() == Register::RAX
                            {
                                let tgt = ins.ip_rel_memory_address() as u32;
                                if pe.is_in_section(tgt, ".data") {
                                    g_eq_db = Some(tgt);
                                    break;
                                }
                            }
                        }
                    }
                }
            }
        }
    }
    insert_opt(out, "G_EQUIPMENT_DB", g_eq_db, "CEquipmentDatabase::ctor unique caller `mov [rip+G], rax`");

    // 2.3 G_MODIFIER_DEFS: XRef "No localization for modifier " -> 入口处 `.data` 指针与 +0x0C size 对
    let mut g_mod_defs: Option<u32> = None;
    if let Some(mfn) = find_unique_fn_by_str(pe, "No localization for modifier ") {
        let insns = decode_fn(pe, mfn, 0x100);
        let mut data_refs: HashSet<u32> = HashSet::new();
        for ins in insns.iter().take(40) {
            if ins.is_ip_rel_memory_operand() {
                let tgt = ins.ip_rel_memory_address() as u32;
                if pe.is_in_section(tgt, ".data") {
                    data_refs.insert(tgt);
                }
            }
        }
        for &addr in &data_refs {
            if data_refs.contains(&(addr + 0x0C)) {
                g_mod_defs = Some(addr);
                break;
            }
        }
    }
    insert_opt(out, "G_MODIFIER_DEFS", g_mod_defs, "XRef \"No localization for modifier \" CPdxArray (base, base+0xC)");

    // 2.4 G_CONSOLE_MANAGER: XRef 控制台占位命令函数尾部 `.data` `lea rcx, [rip+G]`
    let mut g_console: Option<u32> = None;
    if let Some(cfn) = find_unique_fn_by_str(
        pe,
        "This is a placeholder command. Use it for your debug code if you need to quickly test something locally. Or copy and paste it to create a new console command.",
    ) {
        let (_b, e) = pe.fn_bounds(cfn).unwrap_or((cfn, cfn + 0x1000));
        let tail_start = e.saturating_sub(0x80);
        // 用完整边界尾部回溯：按 .rdata/.text 对齐偏移解码会错位，改直接解码整个函数最后 64 条指令
        let total_len = e.saturating_sub(cfn) as usize;
        let insns = decode_range(pe, cfn, total_len.min(0x20000));
        for ins in insns.iter().rev().take(32) {
            if (ins.ip() as u32) < tail_start {
                break;
            }
            if ins.mnemonic() == Mnemonic::Lea
                && ins.op_count() == 2
                && ins.op0_kind() == OpKind::Register
                && ins.op0_register() == Register::RCX
                && ins.is_ip_rel_memory_operand()
            {
                let tgt = ins.ip_rel_memory_address() as u32;
                if pe.is_in_section(tgt, ".data") {
                    g_console = Some(tgt);
                    break;
                }
            }
        }
    }
    insert_opt(out, "G_CONSOLE_MANAGER", g_console, "RegisterConsoleCommands tail `lea rcx, [rip+G]`");

    // 2.5 PE_VAR_REGISTRY: CCountry::ctor（引用 VT_COUNTRY）内调用 CVariables::ctor 前的 `lea rdx, [rip+G]`
    let mut var_reg: Option<u32> = None;
    if let (Some(v_vt), Some(co_vt)) = (rtti.first_vt("CVariables"), rtti.first_vt("CCountry")) {
        let mut w = HashSet::new();
        w.insert(v_vt);
        w.insert(co_vt);
        let leas = pe.scan_text_leas(&w);
        let mut ctor_cands: Vec<u32> = leas
            .get(&v_vt)
            .map(|s| s.iter().map(|&x| pe.fn_start(x)).collect())
            .unwrap_or_default();
        ctor_cands.sort_unstable();
        ctor_cands.dedup();
        let co_fns: HashSet<u32> = leas
            .get(&co_vt)
            .map(|s| s.iter().map(|&x| pe.fn_start(x)).collect())
            .unwrap_or_default();
        // CVariables::ctor 是短函数且有 `mov [rcx+0x30], rdx`
        let var_ctor = ctor_cands.into_iter().find(|&f| {
            let insns = decode_fn(pe, f, 0x60);
            insns.iter().any(|ins| {
                ins.mnemonic() == Mnemonic::Mov
                    && ins.op0_kind() == OpKind::Memory
                    && ins.memory_base() == Register::RCX
                    && ins.memory_displacement64() == 0x30
                    && ins.op1_kind() == OpKind::Register
                    && ins.op1_register() == Register::RDX
            })
        });
        if let Some(vc) = var_ctor {
            let mut wc = HashSet::new();
            wc.insert(vc);
            let calls = pe.scan_text_calls(&wc);
            let mut votes: HashMap<u32, usize> = HashMap::new();
            if let Some(sites) = calls.get(&vc) {
                for &site in sites {
                    let fb = pe.fn_start(site);
                    if !co_fns.contains(&fb) {
                        continue;
                    }
                    let len = (site.saturating_sub(fb) as usize + 8).min(0x4000);
                    let insns = decode_range(pe, fb, len);
                    for ins in insns.iter().filter(|ins| {
                        (ins.ip() as u32) < site && site.saturating_sub(ins.ip() as u32) <= 0x20
                    }) {
                        if ins.mnemonic() == Mnemonic::Lea
                            && ins.op0_kind() == OpKind::Register
                            && ins.op0_register() == Register::RDX
                            && ins.is_ip_rel_memory_operand()
                        {
                            let tgt = ins.ip_rel_memory_address() as u32;
                            if pe.is_in_section(tgt, ".data") {
                                *votes.entry(tgt).or_insert(0) += 1;
                            }
                        }
                    }
                }
            }
            var_reg = votes.into_iter().max_by_key(|&(_, c)| c).map(|(k, _)| k);
        }
    }
    insert_opt(out, "PE_VAR_REGISTRY", var_reg, "CCountry::ctor CVariables::ctor call `lea rdx, [rip+G]`");

    // 2.6 PE_VAR_LABEL: XRef "LOADING_DATABASES" 紧随其后的首个直接 call
    let mut var_label: Option<u32> = None;
    let ld_rvas = pe.find_cstr_rvas("LOADING_DATABASES");
    if !ld_rvas.is_empty() {
        let wanted: HashSet<u32> = ld_rvas.into_iter().collect();
        let leas = pe.scan_text_leas(&wanted);
        if let Some(&site) = leas.values().flatten().next() {
            let insns = decode_range(pe, site, 0x30);
            for ins in insns.iter().take(8) {
                if ins.mnemonic() == Mnemonic::Call {
                    if let Some(t) = ins_near_target(ins) {
                        var_label = Some(t);
                        break;
                    }
                }
            }
        }
    }
    insert_opt(out, "PE_VAR_LABEL", var_label, "XRef \"LOADING_DATABASES\" 1st direct call");

    // 2.7 TPL_NULL_SLOT_VT: CSubUnitDefinition ctor 的调用点之后立即覆写的 TNullObject 虚表
    let mut null_slot_vt: Option<u32> = None;
    if let (Some(sub_vt), Some(null_vts)) = (
        rtti.first_vt("CSubUnitDefinition"),
        rtti.vts("TNullObject"),
    ) {
        let null_set: HashSet<u32> = null_vts.iter().copied().collect();
        let mut w = HashSet::new();
        w.insert(sub_vt);
        let leas = pe.scan_text_leas(&w);
        let mut sub_ctors: HashSet<u32> = leas
            .get(&sub_vt)
            .map(|s| s.iter().map(|&x| pe.fn_start(x)).collect())
            .unwrap_or_default();
        // 排除析构器
        if let Some(sub_dtor) = crate::commands::read_vt_slot(pe, sub_vt, 0) {
            sub_ctors.remove(&sub_dtor);
        }
        let calls = pe.scan_text_calls(&sub_ctors);
        'outer: for sites in calls.values() {
            for &site in sites {
                let insns = decode_range(pe, site, 0x30);
                for ins in insns.iter().take(8) {
                    if ins.mnemonic() == Mnemonic::Lea && ins.is_ip_rel_memory_operand() {
                        let tgt = ins.ip_rel_memory_address() as u32;
                        if null_set.contains(&tgt) {
                            null_slot_vt = Some(tgt);
                            break 'outer;
                        }
                    }
                }
            }
        }
    }
    insert_opt(out, "TPL_NULL_SLOT_VT", null_slot_vt, "TNullObject<CSubUnitDefinition> vtable after CSubUnitDefinition::ctor");

    // 2.8 FN_VARIANT_CAN_PRODUCE: CAddProductionLineCommand::CanExecute 中紧跟 FN_RESOLVE_HANDLE 之后的唯一核心判定函数
    let mut fn_can_prod: Option<u32> = None;
    if let Some(ce) = cmds
        .commands
        .get("CAddProductionLineCommand")
        .and_then(|c| c.can_execute)
    {
        let fn_resolve = out
            .get("FN_RESOLVE_HANDLE")
            .and_then(|a| a.value)
            .map(|v| v as u32);
        let fn_get_co = out
            .get("FN_GET_COUNTRY")
            .and_then(|a| a.value)
            .map(|v| v as u32);
        let cs = fn_direct_calls(pe, ce, 0x400);
        // 在 CAddProductionLineCommand::CanExecute 中：先 GetCountry/ResolveHandle，随后调用 CanProduce(country, variant)
        if let Some(res_pos) = fn_resolve.and_then(|r| cs.iter().position(|&x| x == r)) {
            for &c in &cs[res_pos + 1..] {
                if Some(c) == fn_resolve || Some(c) == fn_get_co {
                    continue;
                }
                fn_can_prod = Some(c);
                break;
            }
        }
    }
    insert_opt(out, "FN_VARIANT_CAN_PRODUCE", fn_can_prod, "CAddProductionLineCommand::CanExecute 1st call after FN_RESOLVE_HANDLE");
}

/// 3. 编制编辑费用与 XP 辅助函数（4 项）。
fn resolve_template_helpers(
    pe: &PeImage,
    cmds: &CommandCatalogue,
    out: &mut BTreeMap<String, AnchorResult>,
) {
    let mut fn_create_cost: Option<u32> = None;
    let mut fn_update_cost: Option<u32> = None;
    let mut fn_get_country: Option<u32> = None;
    let mut fn_get_army_xp: Option<u32> = None;

    let cr_ce = cmds.commands.get("CCreateDivisionTemplateCommand").and_then(|c| c.can_execute);
    let cr_ex = cmds.commands.get("CCreateDivisionTemplateCommand").and_then(|c| c.execute);
    let up_ce = cmds.commands.get("CUpdateDivisionTemplateCommand").and_then(|c| c.can_execute);
    let up_ex = cmds.commands.get("CUpdateDivisionTemplateCommand").and_then(|c| c.execute);

    let fn_resolve = out
        .get("FN_RESOLVE_HANDLE")
        .and_then(|a| a.value)
        .map(|v| v as u32);
    let fn_get_co = out
        .get("FN_GET_COUNTRY")
        .and_then(|a| a.value)
        .map(|v| v as u32);

    if let (Some(ce), Some(ex)) = (cr_ce, cr_ex) {
        let ce_list = fn_direct_calls(pe, ce, 0x300);
        let ex_set: HashSet<u32> = fn_direct_calls(pe, ex, 0x400).into_iter().collect();
        // CanExecute 与 Execute 共有调用（排除 FN_RESOLVE_HANDLE/FN_GET_COUNTRY）中，首个即 CreateCost
        if let Some(pos) = ce_list
            .iter()
            .position(|&c| ex_set.contains(&c) && Some(c) != fn_resolve && Some(c) != fn_get_co)
        {
            fn_create_cost = Some(ce_list[pos]);
            if pos + 2 < ce_list.len() {
                fn_get_country = Some(ce_list[pos + 1]);
                fn_get_army_xp = Some(ce_list[pos + 2]);
            }
        }
    }
    if let (Some(ce), Some(ex)) = (up_ce, up_ex) {
        let ce_list = fn_direct_calls(pe, ce, 0x300);
        let ex_set: HashSet<u32> = fn_direct_calls(pe, ex, 0x400).into_iter().collect();
        if let Some(pos) = ce_list
            .iter()
            .position(|&c| ex_set.contains(&c) && Some(c) != fn_resolve && Some(c) != fn_get_co)
        {
            fn_update_cost = Some(ce_list[pos]);
            if pos + 2 < ce_list.len() {
                if fn_get_country.is_none() {
                    fn_get_country = Some(ce_list[pos + 1]);
                }
                if fn_get_army_xp.is_none() {
                    fn_get_army_xp = Some(ce_list[pos + 2]);
                }
            }
        }
    }

    insert_opt(out, "TPL_FN_CREATE_COST", fn_create_cost, "CCreateDivisionTemplateCommand CanExecute ∩ Execute");
    insert_opt(out, "TPL_FN_UPDATE_COST", fn_update_cost, "CUpdateDivisionTemplateCommand CanExecute ∩ Execute");
    insert_opt(out, "TPL_FN_GET_COUNTRY", fn_get_country, "CCreateDivisionTemplateCommand::CanExecute call after CreateCost");
    insert_opt(out, "TPL_FN_GET_ARMY_XP", fn_get_army_xp, "CCreateDivisionTemplateCommand::CanExecute call after GetCountry");
}

/// 4. 和谈动作构造器组（7 项）。
fn resolve_peace_builders(
    pe: &PeImage,
    cmds: &CommandCatalogue,
    actions: &BTreeMap<String, ActionSpec>,
    out: &mut BTreeMap<String, AnchorResult>,
) {
    let lib_ctor = actions.get("CLiberateCountryAction").and_then(|a| a.ctor);
    let pup_ctor = actions.get("CPuppetCountryAction").and_then(|a| a.ctor);
    let nav_ctor = actions.get("CTakeNavyPeaceAction").and_then(|a| a.ctor);

    let mut wanted = HashSet::new();
    for c in [lib_ctor, pup_ctor, nav_ctor].into_iter().flatten() {
        wanted.insert(c);
    }
    let callers = pe.scan_text_calls(&wanted);
    let unique_caller = |ctor_opt: Option<u32>| -> Option<u32> {
        let c = ctor_opt?;
        let mut fns: Vec<u32> = callers.get(&c)?.iter().map(|&s| pe.fn_start(s)).collect();
        fns.sort_unstable();
        fns.dedup();
        if fns.len() == 1 { Some(fns[0]) } else { None }
    };

    let build_liberate = unique_caller(lib_ctor);
    let build_puppet = unique_caller(pup_ctor);
    let build_navy = unique_caller(nav_ctor);

    let mut build_all: Option<u32> = None;
    let mut build_states: Option<u32> = None;
    let mut build_change_gov: Option<u32> = None;
    if let (Some(bl), Some(bp), Some(bn)) = (build_liberate, build_puppet, build_navy) {
        let mut w2 = HashSet::new();
        w2.insert(bl);
        w2.insert(bp);
        let c2 = pe.scan_text_calls(&w2);
        let fl: HashSet<u32> = c2.get(&bl).map(|s| s.iter().map(|&x| pe.fn_start(x)).collect()).unwrap_or_default();
        let fp: HashSet<u32> = c2.get(&bp).map(|s| s.iter().map(|&x| pe.fn_start(x)).collect()).unwrap_or_default();
        let mut common: Vec<u32> = fl.intersection(&fp).copied().collect();
        // 优先挑选以 tail-jmp PEACE_BUILD_NAVY 结尾且最短的 5 步派发函数 PEACE_BUILD_ALL
        common.sort_by_key(|&f| {
            let (b, e) = pe.fn_bounds(f).unwrap_or((f, f + 0x1000));
            e.saturating_sub(b)
        });
        for all_fn in common {
            let branches = fn_branch_targets(pe, all_fn, 0x80);
            let targets: Vec<u32> = branches.iter().map(|&(_, t)| t).collect();
            if targets.last() == Some(&bn) && targets.len() == 5 {
                build_all = Some(all_fn);
                if let Some(pos_l) = targets.iter().position(|&t| t == bl) {
                    if pos_l >= 1 {
                        build_states = Some(targets[pos_l - 1]);
                    }
                }
                if let Some(pos_p) = targets.iter().position(|&t| t == bp) {
                    if pos_p + 1 < targets.len() {
                        build_change_gov = Some(targets[pos_p + 1]);
                    }
                }
                break;
            }
        }
    }

    // PEACE_FN_PUSH_BACK: 在 PEACE_BUILD_PUPPET 与 PEACE_BUILD_NAVY 中紧跟各自 Action::ctor 之后第 1 个共有调用
    let mut fn_push_back: Option<u32> = None;
    let op_new = cmds.runtime.op_new;
    if let (Some(bp), Some(bn), Some(pc), Some(nc)) = (build_puppet, build_navy, pup_ctor, nav_ctor) {
        let after_ctor = |bfn: u32, ctor: u32| -> HashSet<u32> {
            let cs = fn_direct_calls(pe, bfn, 0x1800);
            let mut res = HashSet::new();
            for (i, &c) in cs.iter().enumerate() {
                if c == ctor {
                    if let Some(&nxt) = cs.get(i + 1) {
                        if Some(nxt) != op_new {
                            res.insert(nxt);
                        }
                    }
                }
            }
            res
        };
        let sp = after_ctor(bp, pc);
        let sn = after_ctor(bn, nc);
        let common: Vec<u32> = sp.intersection(&sn).copied().collect();
        if common.len() == 1 {
            fn_push_back = Some(common[0]);
        }
    }

    insert_opt(out, "PEACE_BUILD_ALL", build_all, "unique caller of PEACE_BUILD_LIBERATE & PEACE_BUILD_PUPPET");
    insert_opt(out, "PEACE_BUILD_STATES", build_states, "PEACE_BUILD_ALL call before LIBERATE");
    insert_opt(out, "PEACE_BUILD_LIBERATE", build_liberate, "unique caller of CLiberateCountryAction::ctor");
    insert_opt(out, "PEACE_BUILD_PUPPET", build_puppet, "unique caller of CPuppetCountryAction::ctor");
    insert_opt(out, "PEACE_BUILD_CHANGE_GOV", build_change_gov, "PEACE_BUILD_ALL call after PUPPET");
    insert_opt(out, "PEACE_BUILD_NAVY", build_navy, "unique caller of CTakeNavyPeaceAction::ctor");
    insert_opt(out, "PEACE_FN_PUSH_BACK", fn_push_back, "shared post-ctor push_back in PEACE_BUILD_PUPPET ∩ PEACE_BUILD_NAVY");
}

/// 5. 集团军与作战计划辅助函数组（11 项）。
fn resolve_order_helpers(
    pe: &PeImage,
    cmds: &CommandCatalogue,
    out: &mut BTreeMap<String, AnchorResult>,
) {
    let fn_resolve = out
        .get("FN_RESOLVE_HANDLE")
        .and_then(|a| a.value)
        .map(|v| v as u32);
    let cmd_exec = |cls: &str| cmds.commands.get(cls).and_then(|c| c.execute);
    let cmd_ce = |cls: &str| cmds.commands.get(cls).and_then(|c| c.can_execute);
    let call_set = |fn_opt: Option<u32>| -> HashSet<u32> {
        fn_opt
            .map(|f| fn_direct_calls(pe, f, 0x1000).into_iter().collect())
            .unwrap_or_default()
    };

    let ag_ex = cmd_exec("CArmyGroupCommand");
    let ad_ex = cmd_exec("CCreateAreaDefenseCommand");
    let ins_ex = cmd_exec("COrderInsertFrontCommand");
    let con_ex = cmd_exec("COrderConnectCommand");
    let mrg_ex = cmd_exec("COrderMergeRootsCommand");
    let del_ex = cmd_exec("COrderDeleteCommand");
    let dal_ex = cmd_exec("COrderDeleteAllCommand");
    let nf_ex = cmd_exec("COrderNewFrontCommand");
    let nr_ex = cmd_exec("COrderNewRootCommand");
    let ps_ce = cmd_ce("COrderSetParadropSourceCommand");
    let ps_ex = cmd_exec("COrderSetParadropSourceCommand");
    let pt_ce = cmd_ce("COrderSetParadropTargetCommand");

    // 5.1 ORDER_FN_FACTORY: CArmyGroup ∩ CCreateAreaDefense ∩ COrderInsertFront \ {FN_RESOLVE_HANDLE}
    let s_ag = call_set(ag_ex);
    let s_ad = call_set(ad_ex);
    let s_ins = call_set(ins_ex);
    let mut fn_factory: Option<u32> = None;
    let fac_cands: Vec<u32> = s_ag
        .intersection(&s_ad)
        .copied()
        .filter(|x| s_ins.contains(x) && Some(*x) != fn_resolve)
        .collect();
    if fac_cands.len() == 1 {
        fn_factory = Some(fac_cands[0]);
    }

    // 5.2 ORDER_FN_SETPARENT: 在 COrderConnectCommand::execute 中紧跟 ORDER_FN_FACTORY 之后的直接调用
    let mut fn_setparent: Option<u32> = None;
    if let (Some(con), Some(fac)) = (con_ex, fn_factory) {
        let cs = fn_direct_calls(pe, con, 0x600);
        if let Some(pos) = cs.iter().position(|&c| c == fac) {
            if pos + 1 < cs.len() {
                fn_setparent = Some(cs[pos + 1]);
            }
        }
    }

    // 5.3 ORDER_FN_SETPATH: 在 COrderInsertFrontCommand::execute 中紧跟首次 ORDER_FN_FACTORY 之后的直接调用
    let mut fn_setpath: Option<u32> = None;
    if let (Some(ins), Some(fac)) = (ins_ex, fn_factory) {
        let cs = fn_direct_calls(pe, ins, 0x600);
        if let Some(pos) = cs.iter().position(|&c| c == fac) {
            if pos + 1 < cs.len() {
                fn_setpath = Some(cs[pos + 1]);
            }
        }
    }

    // 5.4 ORDER_FN_DETACH_ALL: COrderMergeRootsCommand::execute 中紧跟 ORDER_FN_SETPARENT 后 1..3 步内，
    // 且同时出现在 COrderDelete & COrderDeleteAll 中的函数
    let mut fn_detach_all: Option<u32> = None;
    if let (Some(mrg), Some(sp)) = (mrg_ex, fn_setparent) {
        let s_del = call_set(del_ex);
        let s_dal = call_set(dal_ex);
        let cs = fn_direct_calls(pe, mrg, 0x600);
        if let Some(pos) = cs.iter().position(|&c| c == sp) {
            for &nxt in cs.iter().skip(pos + 1).take(4) {
                if s_del.contains(&nxt) && s_dal.contains(&nxt) && Some(nxt) != fn_resolve {
                    fn_detach_all = Some(nxt);
                    break;
                }
            }
        }
    }

    // 5.5 ORDER_FN_SET_EXECUTING: COrderNewRootCommand::execute 中唯一自递归的 callee
    let mut fn_set_exec: Option<u32> = None;
    if let Some(nr) = nr_ex {
        let mut recs: Vec<u32> = call_set(Some(nr))
            .into_iter()
            .filter(|&c| fn_direct_calls(pe, c, 0x400).contains(&c))
            .collect();
        recs.sort_unstable();
        if recs.len() == 1 {
            fn_set_exec = Some(recs[0]);
        }
    }

    // 5.6 ORDER_FN_FRONT_CTX: COrderNewFrontCommand::execute 中，第 1 次与第 2 次 ORDER_FN_SETPARENT 之间的最后一个调用
    let mut fn_front_ctx: Option<u32> = None;
    if let (Some(nf), Some(sp)) = (nf_ex, fn_setparent) {
        let cs = fn_direct_calls(pe, nf, 0x1000);
        let sp_pos: Vec<usize> = cs
            .iter()
            .enumerate()
            .filter_map(|(i, &c)| if c == sp { Some(i) } else { None })
            .collect();
        if sp_pos.len() >= 2 && sp_pos[1] > sp_pos[0] + 1 {
            fn_front_ctx = Some(cs[sp_pos[1] - 1]);
        }
    }

    // 5.7 ORDER_FN_CREATE_ARMY & ORDER_FN_NEW_OG:
    // 在 CArmyGroupCommand::execute 中 ORDER_FN_FACTORY 之前的 callee 里，唯一调用 FN_RESOLVE_HANDLE >= 2 次者
    let mut fn_create_army: Option<u32> = None;
    let mut fn_new_og: Option<u32> = None;
    if let (Some(ag), Some(fac), Some(res_fn)) = (ag_ex, fn_factory, fn_resolve) {
        let cs = fn_direct_calls(pe, ag, 0x1000);
        if let Some(fpos) = cs.iter().position(|&c| c == fac) {
            let mut seen = HashSet::new();
            for &c in &cs[..fpos] {
                if c == res_fn || !seen.insert(c) {
                    continue;
                }
                let sub = fn_direct_calls(pe, c, 0x800);
                let n_res = sub.iter().filter(|&&x| x == res_fn).count();
                if n_res >= 2 {
                    fn_create_army = Some(c);
                    if let Some(rpos) = sub.iter().position(|&x| x == res_fn) {
                        if rpos + 1 < sub.len() {
                            fn_new_og = Some(sub[rpos + 1]);
                        }
                    }
                    break;
                }
            }
        }
    }

    // 5.8 ORDER_FN_PARADROP_SRC_VALID & ORDER_FN_PARADROP_TGT_VALID
    let s_ps_ce = call_set(ps_ce);
    let s_ps_ex = call_set(ps_ex);
    let s_pt_ce = call_set(pt_ce);
    let src_only: Vec<u32> = s_ps_ce.difference(&s_pt_ce).copied().collect();
    let fn_para_src = if src_only.len() == 1 { Some(src_only[0]) } else { None };
    let tgt_only: Vec<u32> = s_ps_ex
        .intersection(&s_pt_ce)
        .copied()
        .filter(|x| !s_ps_ce.contains(x))
        .collect();
    let fn_para_tgt = if tgt_only.len() == 1 { Some(tgt_only[0]) } else { None };

    // 5.9 ORDER_FN_ARMY_GROUP_CTOR: CArmyGroupCommand 虚表的单参重载构造器（区别于 6 参主 ctor）
    let mut fn_ag_ctor: Option<u32> = None;
    if let Some(ag_cmd) = cmds.commands.get("CArmyGroupCommand") {
        let mut w = HashSet::new();
        w.insert(ag_cmd.vt);
        let leas = pe.scan_text_leas(&w);
        if let Some(sites) = leas.get(&ag_cmd.vt) {
            let mut cands: Vec<u32> = sites
                .iter()
                .map(|&s| pe.fn_start(s))
                .filter(|&st| {
                    Some(st) != ag_cmd.ctor
                        && Some(st) != ag_cmd.dtor
                        && Some(st) != ag_cmd.clone
                        && Some(st) != ag_cmd.factory
                })
                .collect();
            cands.sort_unstable();
            cands.dedup();
            // 排除调用 OP_NEW 的包装器，只保留就地构造器
            let op_new = cmds.runtime.op_new;
            let pure: Vec<u32> = cands
                .into_iter()
                .filter(|&f| {
                    let cs = fn_direct_calls(pe, f, 0x200);
                    op_new.map_or(true, |on| !cs.contains(&on))
                })
                .collect();
            if pure.len() == 1 {
                fn_ag_ctor = Some(pure[0]);
            }
        }
    }

    insert_opt(out, "ORDER_FN_FACTORY", fn_factory, "CArmyGroup ∩ CCreateAreaDefense ∩ COrderInsertFront");
    insert_opt(out, "ORDER_FN_CREATE_ARMY", fn_create_army, "CArmyGroupCommand::execute pre-factory callee calling FN_RESOLVE_HANDLE >=2x");
    insert_opt(out, "ORDER_FN_NEW_OG", fn_new_og, "ORDER_FN_CREATE_ARMY 1st call after FN_RESOLVE_HANDLE");
    insert_opt(out, "ORDER_FN_SETPARENT", fn_setparent, "COrderConnectCommand::execute call after ORDER_FN_FACTORY");
    insert_opt(out, "ORDER_FN_SETPATH", fn_setpath, "COrderInsertFrontCommand::execute call after ORDER_FN_FACTORY");
    insert_opt(out, "ORDER_FN_DETACH_ALL", fn_detach_all, "COrderMergeRoots ∩ COrderDelete ∩ COrderDeleteAll");
    insert_opt(out, "ORDER_FN_SET_EXECUTING", fn_set_exec, "COrderNewRootCommand::execute unique self-recursive callee");
    insert_opt(out, "ORDER_FN_FRONT_CTX", fn_front_ctx, "COrderNewFrontCommand::execute call before 2nd ORDER_FN_SETPARENT");
    insert_opt(out, "ORDER_FN_PARADROP_SRC_VALID", fn_para_src, "ParadropSource::CanExecute \\ ParadropTarget::CanExecute");
    insert_opt(out, "ORDER_FN_PARADROP_TGT_VALID", fn_para_tgt, "(ParadropSource::Execute ∩ ParadropTarget::CanExecute) \\ ParadropSource::CanExecute");
    insert_opt(out, "ORDER_FN_ARMY_GROUP_CTOR", fn_ag_ctor, "CArmyGroupCommand secondary in-place ctor");
}

fn insert_opt(
    out: &mut BTreeMap<String, AnchorResult>,
    name: &str,
    val: Option<u32>,
    method: &str,
) {
    out.insert(
        name.into(),
        match val {
            Some(v) => AnchorResult::exact(v as u64, method, None),
            None => AnchorResult::missing(method, "not resolved"),
        },
    );
}

/// 统一入口：解析全部 36 项扩展跨版本静态锚点。
pub fn resolve_extended_anchors(
    pe: &PeImage,
    rtti: &RttiMap,
    cmds: &CommandCatalogue,
    actions: &BTreeMap<String, ActionSpec>,
    g_gamestate: Option<u32>,
    fn_post: Option<u32>,
    out: &mut BTreeMap<String, AnchorResult>,
) {
    resolve_market_and_storage(pe, cmds, actions, g_gamestate, fn_post, out);
    resolve_globals_and_runtime(pe, rtti, cmds, out);
    resolve_template_helpers(pe, cmds, out);
    resolve_peace_builders(pe, cmds, actions, out);
    resolve_order_helpers(pe, cmds, out);
}

#[allow(dead_code)]
fn _keep_instruction_import(_: &Instruction) {}
