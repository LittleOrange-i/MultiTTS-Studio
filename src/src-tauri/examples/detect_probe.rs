//! 真实检测能力自证：在本机运行真实的硬件/引擎/素材探测并打印结果。
//! 用途：验证"删除 mock、接真实逻辑"确实生效（而非仅编译通过）。
//! 运行：cargo run --example detect_probe
use multitts_studio_lib::hardware::collect_hardware_info;
use multitts_studio_lib::assets::{app_data_dir, detect_all_engines, scan_materials};

fn main() {
    println!("=== 应用数据目录 ===");
    println!("{}", app_data_dir().display());

    println!("\n=== 硬件检测（真实）===");
    let hw = collect_hardware_info();
    println!("CPU        : {} ({} 核, 占用 {:.1}%)", hw.cpu_name, hw.cpu_cores, hw.cpu_usage);
    println!("内存       : {} / {} MB", hw.mem_used_mb, hw.mem_total_mb);
    println!("系统       : {} {}", hw.os_name, hw.os_version);
    println!("磁盘可用   : {:?} GB / {:?} GB", hw.disk_available_gb.map(|v| v.round()), hw.disk_total_gb.map(|v| v.round()));
    println!("主显存(建议): {:?} MB", hw.primary_vram_total_mb);
    println!("GPU 列表   : {} 个", hw.gpus.len());
    for g in &hw.gpus {
        println!(
            "  - {} | vendor={} accel={} vram={:?}MB({}) used={:?}MB src={}",
            g.name, g.vendor, g.is_accelerator, g.vram_total_mb, g.vram_kind, g.vram_used_mb, g.source
        );
    }

    println!("\n=== 引擎状态（真实扫描）===");
    for e in detect_all_engines() {
        println!(
            "  {} installed={} size={:?}MB path={:?}\n     license={} 建议显存={}GB\n     依据: {}",
            e.id, e.installed, e.size_mb, e.path, e.license, e.recommend_vram_gb, e.detection
        );
    }

    println!("\n=== 素材扫描（真实文件系统）===");
    let mats = scan_materials();
    println!("素材数量: {}", mats.len());
    for m in mats.iter().take(10) {
        println!(
            "  - {} [{}] {:.1}MB dur={:?}s rate={:?} ch={:?} health={}",
            m.name, m.format, m.size_bytes as f64 / 1e6, m.duration_sec, m.sample_rate, m.channels, m.health
        );
    }
    println!("\n（素材为 0 表示目录为空或不存在 —— 这是真实状态，不是缺陷）");
}
