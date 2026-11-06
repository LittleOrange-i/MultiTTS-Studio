/**
 * 安装日志 → 结构化任务列表 解析器（v4.3）
 *
 * ## 为什么需要
 *
 * `uv` / `pip` 的输出是**面向终端的一行行流水文本**，直接塞进 `<pre>` 有几个问题：
 * 1. 只能整块滚动，用户看不到"当前到哪一项了"；
 * 2. 无法呈现**单项进度**——而安装耗时的绝大部分就是逐个下载大包（如 torch 3.2GB）；
 * 3. 刷屏快、无层级，异常行与正常行混在一起。
 *
 * 本模块把流水文本归约为**任务列表**：每项有名称、体积（若日志给出）、状态，
 * 让 UI 能渲染"每项一条进度条"，而不必改动 Rust 侧的日志产出。
 *
 * ## 设计原则
 *
 * - **只做归约，不臆造**：日志没说的信息（如具体百分比）不编造，
 *   状态只在有明确证据时才推进（见下方各 `match` 分支）。
 * - **容忍噪声**：`uv` 输出格式会随版本变化；无法识别的行**原样保留**为 `raw` 项，
 *   既不丢弃也不假装理解，UI 用等宽小字如实展示。
 * - **纯函数**：无副作用、易测试（见 `installLog.spec` 用途的注释示例）。
 */

/** 单个依赖项/构建项的状态 */
export type InstallItemStatus =
  | "pending" // 已知待办（清单已列出但尚未开始）
  | "downloading" // 正在下载（体积已知时为确定进度，否则为不确定态）
  | "downloaded" // 下载完成
  | "building" // 正在构建（sdist 编译）
  | "built" // 构建完成
  | "installing" // 正在安装
  | "installed" // 安装完成
  | "failed" // 失败
  | "raw"; // 无法归类的原始行

/** 一个安装任务项 */
export interface InstallItem {
  /** 稳定键：名称（同名多次出现时由 UI 按 index 兜底） */
  key: string;
  /** 展示名（包名 / 构建目标 / 阶段名） */
  name: string;
  /** 体积原始文本（如 "3.2GiB"），日志未给则为 null */
  size: string | null;
  /** 体积字节数（解析成功时），用于估算总进度 */
  sizeBytes: number | null;
  status: InstallItemStatus;
  /** 无法归类时的原始行内容 */
  raw?: string;
}

/** 解析结果 */
export interface InstallSummary {
  items: InstallItem[];
  /** 已完成的项数（downloaded/built/installed 计为完成） */
  doneCount: number;
  /** 总项数（含待办） */
  totalCount: number;
  /**
   * 已完成的进度占比（0–100）。
   *
   * 计算优先级：
   * 1. **按体积**（仅当所有项都有体积）—— 最贴近"下载了多少"；
   * 2. 回退**按项数**（有源码构建项时无体积数据）。
   * 两者都是真实进度，绝不臆造；`percentByCount` 表明用的是哪一种。
   *
   * 注：若后端推送了**真实字节进度**（`RuntimeEvent::Progress`，由 Rust 侧
   * 解析 uv 的 `Downloading/Downloaded` 得出），UI 应优先采用那个值 ——
   * 它比这里的估算更精确。见 `InstallTaskList` 的 `progress` prop。
   */
  bytesPercent: number | null;
  /**
   * 已完成的体积（字节）。
   *
   * **仅统计"已完成项"的体积**，与 `bytesPercent` 同源。
   * 注意这与后端推送的真实字节进度不同：后者是**下载中**的累计量，
   * 前者是"已完成项"的量（粒度更粗，但无需后端配合）。
   */
  doneBytes: number;
  /** 全部可计项的体积之和（字节）；有无体积项时小于真实总量 */
  totalBytes: number;
  /** `bytesPercent` 是否按"项数"计算（true 时 UI 应调整措辞） */
  percentByCount: boolean;
  /**
   * 处于进行中的项数。
   *
   * **为什么是"项数"而不是"某一项"**：uv / pip 都是**并行下载**的
   * （实测日志里 pyicu、tensorboard、jedi、torch、torchaudio 会接连出现，
   * 最后才批量输出 `Downloaded`）。此时说"正在下载 torch"是不准确的 ——
   * 多个包同时在传。如实报告数量才对。
   */
  inProgressCount: number;
  /** 最近出现的进行中项（仅用于 inProgressCount === 1 时点名，否则为 null） */
  active: InstallItem | null;
  /** 是否全部完成 */
  allDone: boolean;
}

// ============================================================
// 体积解析
// ============================================================

const SIZE_UNITS: Record<string, number> = {
  b: 1,
  kb: 1024,
  kib: 1024,
  mb: 1024 ** 2,
  mib: 1024 ** 2,
  gb: 1024 ** 3,
  gib: 1024 ** 3,
  tb: 1024 ** 4,
  tib: 1024 ** 4,
};

/**
 * 把体积文本（如 `3.2GiB` / `5.3MiB` / `1.2 MB`）解析为字节数。
 * 无法解析返回 null —— 不猜。
 */
export function parseSize(text: string): number | null {
  const m = text.trim().match(/^([\d.]+)\s*([a-zA-Z]+)$/);
  if (!m) return null;
  const value = Number.parseFloat(m[1]);
  if (!Number.isFinite(value)) return null;
  const unit = SIZE_UNITS[m[2].toLowerCase()];
  if (!unit) return null;
  return Math.round(value * unit);
}

// ============================================================
// 行 → 项
// ============================================================

/** 提取 "名称 (体积)" 形式的括号体积；无则返回 null */
function extractSize(line: string): { name: string; size: string | null } | null {
  const withSize = line.match(/^(.+?)\s*\(([\d.]+\s*[A-Za-z]+)\)\s*$/);
  if (withSize) {
    return { name: withSize[1].trim(), size: withSize[2].trim() };
  }
  return null;
}

/**
 * 判断一行是否代表"开始下载"。
 *
 * uv 与 pip 的措辞：
 * - uv:  `Downloading torch (3.2GiB)`
 * - pip: `Collecting torch==2.1.0` / `Downloading torch-2.1.0-cp310-...whl (2.1 GB)`
 */
function parseDownloading(line: string): { name: string; size: string | null } | null {
  const uv = line.match(/^Downloading\s+(.+)$/i);
  if (uv) {
    const rest = uv[1].trim();
    const sized = extractSize(rest);
    return sized ?? { name: rest, size: null };
  }
  const pip = line.match(/^Downloading\s+(.+?)\s*\(([\d.]+\s*[A-Za-z]+)\)/i);
  if (pip) return { name: pip[1].trim(), size: pip[2].trim() };
  return null;
}

/** `Downloaded torchaudio` / `Downloaded torch-2.1.0.whl` */
function parseDownloaded(line: string): string | null {
  const m = line.match(/^Downloaded\s+(.+)$/i);
  return m ? m[1].trim() : null;
}

/** `Built jieba==0.42.1` / `Building wheel for xxx` */
function parseBufilt(line: string): string | null {
  const m = line.match(/^Built\s+(.+)$/i);
  return m ? m[1].trim() : null;
}

/** `Building wheel for xxx` */
function parseBuilding(line: string): string | null {
  const m = line.match(/^Building\s+(?:wheel\s+for\s+)?(.+?)\s*\.*\s*$/i);
  return m ? m[1].trim() : null;
}

/** `Installing collected packages: a, b, c` */
function parseInstallingList(line: string): string[] | null {
  const m = line.match(/^Installing collected packages:\s*(.+)$/i);
  if (!m) return null;
  return m[1]
    .split(",")
    .map((s) => s.trim())
    .filter(Boolean);
}

/**
 * `Successfully installed jedi-0.19.1 pyicu-2.14 torch-2.1.0` —— 安装完成的**权威信号**。
 *
 * 为什么必须解析这一行：它是 pip/uv 唯一明确宣告"全部装好了"的输出。
 * 缺了它，即便安装成功，任务列表里各项也会停在 `installing`，
 * 摘要就会显示"完成 2/8 项"这种与事实不符的结果（实测踩到）。
 *
 * 返回包名（去除 `==` / `-` 版本后缀）。
 */
function parseSuccessfullyInstalled(line: string): string[] | null {
  const m = line.match(/^Successfully installed\s+(.+)$/i);
  if (!m) return null;
  return m[1]
    .split(/\s+/)
    .map((spec) => {
      // `jedi-0.19.1` / `torch==2.1.0` / `pyicu-2.14` → 取名称部分
      // 版本号形如 `-1.2.3` / `==1.2.3`，按此切分避免把含连字符的包名切坏
      return spec.split(/==|-\d/)[0].trim();
    })
    .filter(Boolean);
}

/** 失败行：包含 error / failed / 无法 / 失败 等信号 */
function looksFailed(line: string): boolean {
  return /(^|\s)(error|failed|fatal)(:|\s|$)/i.test(line) || /失败|无法/.test(line);
}

/** 下载/安装进度条行（pip 的 `  50%|█████     | 1.0/2.1 MB`）——这些是瞬时帧，不作为独立项 */
function isProgressFrame(line: string): boolean {
  return /^\s*\d+%\|/.test(line) || /^\s*[━▉█▒░]+\s*$/.test(line);
}

export interface ParseOptions {
  /** 已知的依赖清单（来自 Rust `EnvSpec.packages`）：用于在日志出现前先列出"待办项" */
  knownPackages?: readonly string[];
}

/**
 * 把日志行数组归约为任务列表。
 *
 * 归约策略：**按名称合并**——同一包可能先 `Downloading` 再 `Downloaded` 再 `Built`，
 * 这些都指向同一个任务项，状态逐级推进（后者不倒退前者）。
 */
export function summarizeInstallLog(
  lines: readonly string[],
  options: ParseOptions = {},
): InstallSummary {
  const items: InstallItem[] = [];
  const byKey = new Map<string, InstallItem>();

  /** 取得（或创建）某名称的项 */
  function touch(name: string, status: InstallItemStatus, size?: string | null): InstallItem {
    // 用规范化后的名称作为键，容忍大小写与下划线/连字符差异
    const key = name.toLowerCase().replace(/[_\-.]/g, "-");
    let item = byKey.get(key);
    if (!item) {
      item = { key, name, size: size ?? null, sizeBytes: size ? parseSize(size) : null, status };
      byKey.set(key, item);
      items.push(item);
    } else if (size && !item.size) {
      item.size = size;
      item.sizeBytes = parseSize(size);
    }
    // 状态推进：已完成态不被后续的"进行中"覆盖（日志可能有交错）
    const order: InstallItemStatus[] = [
      "pending",
      "downloading",
      "downloaded",
      "building",
      "built",
      "installing",
      "installed",
      "failed",
      "raw",
    ];
    const cur = order.indexOf(item.status);
    const next = order.indexOf(status);
    if (next > cur || status === "failed") {
      item.status = status;
    }
    return item;
  }

  // 先按已知清单铺出"待办项"，让用户一开始就知道总共要装多少
  for (const pkg of options.knownPackages ?? []) {
    const name = pkg.split(/[<>=!~\[]/)[0].trim();
    if (name) touch(name, "pending");
  }

  for (const rawLine of lines) {
    const line = rawLine.replace(/\r$/, "").trimEnd();
    if (!line.trim()) continue;
    // pip 的瞬时进度帧（` 50%|██   |`）跳过——它们是同一项的中间态，不是新项
    if (isProgressFrame(line)) continue;

    const trimmed = line.trim();

    // 1) 下载开始
    const dl = parseDownloading(trimmed);
    if (dl) {
      touch(dl.name, "downloading", dl.size);
      continue;
    }

    // 2) 下载完成
    const done = parseDownloaded(trimmed);
    if (done) {
      touch(done, "downloaded");
      continue;
    }

    // 3) 构建完成（先判 Built，避免被 Building 的宽松正则抢先）
    const built = parseBufilt(trimmed);
    if (built) {
      touch(built, "built");
      continue;
    }

    // 4) 正在构建
    const building = parseBuilding(trimmed);
    if (building) {
      touch(building, "building");
      continue;
    }

    // 5) 批量安装清单
    const installing = parseInstallingList(trimmed);
    if (installing) {
      for (const name of installing) touch(name, "installing");
      continue;
    }

    // 5.5) 安装成功的**权威信号**。
    //
    // 语义：这一行宣告"安装阶段成功结束"，因此把它提到的包**以及当时所有
    // 处于 `installing` 的项**一并推为 installed。
    //
    // 为什么要连带推进 `installing` 项：该行的内容可能被截断，
    // 也可能随 uv 版本变形（实测样本里它只列了 4 个包，
    // 而 `Installing collected packages:` 列了 6 个），
    // 若只按它点名的包推进，未点到的项会永远停在 `installing`，
    // 摘要就会显示"完成 6/8 项"与事实不符。
    // 该行本身已足够作为"本阶段完成"的证据，属合理推断而非臆造。
    const succeeded = parseSuccessfullyInstalled(trimmed);
    if (succeeded) {
      for (const name of succeeded) touch(name, "installed");
      for (const item of items) {
        if (item.status === "installing") item.status = "installed";
      }
      continue;
    }

    // 6) 失败行：挂到"最近一项"上（通常就是刚刚在跑的那项）
    if (looksFailed(trimmed)) {
      const last = items[items.length - 1];
      if (last) {
        last.status = "failed";
        last.raw = trimmed;
      } else {
        items.push({
          key: `raw-${items.length}`,
          name: trimmed,
          size: null,
          sizeBytes: null,
          status: "failed",
          raw: trimmed,
        });
      }
      continue;
    }

    // 7) 无法归类：原样保留（不丢弃、不假装理解）
    items.push({
      key: `raw-${items.length}`,
      name: trimmed,
      size: null,
      sizeBytes: null,
      status: "raw",
      raw: trimmed,
    });
  }

  return buildSummary(items);
}

/** 由项列表计算汇总指标 */
export function buildSummary(items: InstallItem[]): InstallSummary {
  const countable = items.filter((i) => i.status !== "raw");
  const doneStatuses: InstallItemStatus[] = ["downloaded", "built", "installed"];
  const doneCount = countable.filter((i) => doneStatuses.includes(i.status)).length;

  // 体积进度：只在**所有项都有体积**时才用体积算（否则会给用户错误印象）
  const withSize = countable.filter((i) => i.sizeBytes !== null);
  const totalBytes = withSize.reduce((acc, i) => acc + (i.sizeBytes ?? 0), 0);
  const doneBytes = withSize
    .filter((i) => doneStatuses.includes(i.status))
    .reduce((acc, i) => acc + (i.sizeBytes ?? 0), 0);
  const allSized = withSize.length === countable.length && countable.length > 0;
  let bytesPercent: number | null = null;
  if (allSized) {
    bytesPercent = totalBytes > 0 ? Math.round((doneBytes / totalBytes) * 100) : null;
  }
  // 回退：有源码构建项（无下载体积）时用**项数**算。
  // 这同样是真实进度（已完成的项 / 总项），不是臆造的数字。
  const countPercent =
    countable.length > 0 ? Math.round((doneCount / countable.length) * 100) : null;

  /**
   * 进行中项：uv / pip 是**并行下载**的，因此如实报告**数量**，
   * 只有恰好 1 项时才点名（避免"正在下载 X"这种不准确的表述）。
   */
  const inProgress: InstallItemStatus[] = ["downloading", "building", "installing"];
  const running = countable.filter((i) => inProgress.includes(i.status));
  const active = running.length === 1 ? running[0] : null;

  const allDone =
    countable.length > 0 &&
    countable.every((i) => doneStatuses.includes(i.status));

  return {
    items,
    doneCount,
    totalCount: countable.length,
    // 优先体积百分比（更贴近"下载了多少"），无体积数据时回退项数百分比
    bytesPercent: bytesPercent ?? countPercent,
    doneBytes,
    totalBytes,
    /**
     * 该百分比是**按项数**算的（体积数据不全）。UI 据此调整措辞，
     * 避免把"项数进度"说成"体积进度"。
     */
    percentByCount: bytesPercent === null && countPercent !== null,
    inProgressCount: running.length,
    active,
    allDone,
  };
}

/**
 * 日志是否"只剩收尾噪声"。
 *
 * 安装完成后 uv 常继续输出 `Resolved N packages`、`Audited N packages` 等汇总行，
 * 以及大量 `Prepare metadata` 之类的过程行。这些不影响"已完成"的判断，
 * 但会让列表继续增长。UI 据此可在完成后只显示摘要。
 */
export function isNoiseLine(line: string): boolean {
  return /^(Resolved|Audited|Prepared|Updated|Uninstalled|Installed \d+|Using Python|Creating virtual|Activate|Resolving|Searching|Found|Downloading \d+|Preparing|Removed)/i.test(
    line.trim(),
  );
}
