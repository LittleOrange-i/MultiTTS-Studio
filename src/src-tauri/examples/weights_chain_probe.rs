//! 探针：权重"已安装但没读取到"的链路排查（v4.10 起保留）。
//!
//! ## 为什么保留它
//!
//! "权重明明装了却说没有"这类问题横跨**两层**：
//! `assets::detect_weights`（文件系统检测）与 `runtime::status`（环境判定）。
//! 两层曾给出**矛盾结论**（设置页说"已就绪"、向导说"未就绪"）。
//! 本探针把两层逐项打印出来，一眼能看出是哪一层、哪一步断了，
//! 是排查同类问题的固定工具。
//!
//! 运行：cargo run --example weights_chain_probe
use multitts_studio_lib::assets::*;
use multitts_studio_lib::runtime::{spec_for_engine, status};
use std::path::Path;

fn main() {
    println!("=== ① 权重检测链路（assets::detect_weights）===");
    for id in ["offline", "gsv", "index", "breeze"] {
        let (installed, path, mb) = detect_weights(id);
        let onnx = has_onnx_weights(id);
        println!("  {:<8} weights_installed={:<5} onnx={:<5} size_mb={:?}", id, installed, onnx, mb);
        for c in weights_candidates(id) {
            println!("      候选 {}  存在={} 完成标记={}",
                c.display(), c.is_dir(), c.join(WEIGHTS_COMPLETE_MARKER).is_file());
        }
        if let Some(p) = &path {
            // 列出关键文件是否齐
            let d = Path::new(p);
            for f in ["model.onnx", "tokens.txt", "lexicon.txt", "speakers.txt"] {
                println!("      {:<14} {}", f, d.join(f).is_file());
            }
        }
    }

    println!("\n=== ② 离线包引擎是否在 ENV_SPECS 里（决定 runtime env 状态）===");
    match spec_for_engine("offline") {
        Some(s) => println!("  ✅ 有规格：{} (env_id={})", s.label, s.id),
        None => println!("  ❌ 没有离线包的环境规格 → runtime 会返回『推理链路尚未接入』"),
    }

    println!("\n=== ③ runtime status（前端 engineEnvStatus 的数据源）===");
    let st = status("offline");
    println!("  engine_id    = {}", st.engine_id);
    println!("  env_id       = {:?}", st.env_id);
    println!("  env_label    = {:?}", st.env_label);
    println!("  uv/python/venv/deps = {}/{}/{}/{}", st.uv_ready, st.python_ready, st.venv_ready, st.deps_ready);
    println!("  weights_ready= {}", st.weights_ready);
    println!("  ready        = {}", st.ready);
    println!("  note         = {}", st.note);
}
