import { defineStore } from "pinia";
import { computed, ref } from "vue";
import type { BuildEvent, BuildLogRecord } from "@/api";

/**
 * 离线语音包构建日志 · 实时会话缓冲
 *
 * ## 职责边界
 *
 * - **本 store**：保存「当前应用会话里最近一次/正在进行」的构建事件。
 *   它是内存态，用于向导页切走再回来、或「构建日志」页实时跟随时不丢事件。
 * - **持久化**：由 Rust 侧 `build_log` 模块写到 `<data_dir>/logs/build/*.jsonl`，
 *   页面通过 `listBuildLogs` / `readBuildLog` 回放历史。二者字段口径一致
 *   （`BuildLogRecord`），因此同一套渲染组件可同时服务实时与历史两种来源。
 *
 * ## 为什么不只在向导页里存
 *
 * 向导页虽被 `KeepAlive` 缓存，但用户完全可能在构建进行中切到别的页面；
 * 若日志只挂在组件局部 state 上，切页期间的进度就会断档。
 * 放到 store 后事件持续累积，日志页可以随时接上。
 */

/** 单条实时日志 */
export interface LiveLogEntry extends BuildLogRecord {
  /** 自增序号（列表 key，避免同毫秒多条事件冲突） */
  id: number;
}

/** 内存缓冲上限：超出后丢弃最旧的（构建日志主要靠落盘，内存只负责"看得见"） */
const MAX_ENTRIES = 5000;

export const useBuildLogStore = defineStore("buildLog", () => {
  /** 当前（或最近一次）构建任务 id；空闲时为空串 */
  const taskId = ref("");
  const voiceCode = ref("");
  const running = ref(false);
  const startedAt = ref(0);
  /** 当前阶段文案与百分比（与向导页进度条同源） */
  const stageText = ref("");
  const percent = ref(0);
  /** 当前构建的错误（含 traceback），成功后清空 */
  const error = ref("");
  const errorTraceback = ref("");
  /** 结果摘要（done 事件携带） */
  const result = ref<Record<string, unknown> | null>(null);
  /** 实时日志（新的在后） */
  const entries = ref<LiveLogEntry[]>([]);
  /** 事件是否已结束（done/error） */
  const finished = ref(false);

  let seq = 0;
  let startedMs = 0;

  /** 追加一条实时日志，并按上限裁剪 */
  function append(level: string, kind: string, message: string, detail?: Record<string, unknown> | null) {
    seq += 1;
    entries.value.push({
      id: seq,
      ts: new Date().toISOString(),
      elapsed_ms: startedMs ? Date.now() - startedMs : 0,
      level,
      kind,
      message,
      detail: detail ?? null,
    });
    if (entries.value.length > MAX_ENTRIES) {
      entries.value.splice(0, entries.value.length - MAX_ENTRIES);
    }
  }

  /** 开始一次构建会话（向导页点击"开始转译"时调用） */
  function start(id: string, code: string) {
    taskId.value = id;
    voiceCode.value = code;
    running.value = true;
    finished.value = false;
    startedAt.value = Date.now();
    startedMs = startedAt.value;
    stageText.value = "准备中";
    percent.value = 0;
    error.value = "";
    errorTraceback.value = "";
    result.value = null;
    entries.value = [];
    seq = 0;
    append("info", "lifecycle", `构建会话开始（task=${id || "unknown"}，音色=${code || "voice"}）`);
  }

  /**
   * 消费一条来自 Rust Channel 的构建事件。
   *
   * 这里只做**转写**（事件 → 日志条目），不做业务判断：
   * 进度、阶段、错误仍由向导页自己维护，避免两处状态互相覆盖。
   */
  function pushEvent(e: BuildEvent) {
    if (!running.value && !taskId.value) return;
    switch (e.type) {
      case "stage":
        stageText.value = e.message;
        append("info", "stage", e.message, {
          stage: e.stage,
          stage_index: e.stage_index ?? null,
          stage_total: e.stage_total ?? null,
        });
        break;
      case "progress":
        percent.value = e.percent;
        append("info", "progress", `${e.message}（${e.done}/${e.total}）`, {
          percent: e.percent,
          done: e.done,
          total: e.total,
          // 分阶段真实进度（2026-11-21）：阶段序号与阶段内百分比随日志留证
          stage_index: e.stage_index ?? null,
          stage_total: e.stage_total ?? null,
          stage_percent: e.stage_percent ?? null,
        });
        break;
      case "log":
        append(e.level || "info", "log", e.message);
        break;
      case "error":
        error.value = e.message;
        errorTraceback.value = e.traceback ?? "";
        append("error", "error", e.message, e.traceback ? { traceback: e.traceback } : null);
        running.value = false;
        finished.value = true;
        break;
      case "done":
        result.value = { ...e };
        append("info", "done", "构建产出完成", { ...e });
        running.value = false;
        finished.value = true;
        break;
    }
  }

  /** 构建调用抛错（Rust 命令失败，例如找不到 Python）时补一条终态日志 */
  function fail(message: string) {
    error.value = message;
    append("error", "error", message);
    running.value = false;
    finished.value = true;
  }

  /** 结束会话（用户取消或命令返回但未收到 done 事件） */
  function stop(message = "构建结束") {
    if (running.value) append("info", "lifecycle", message);
    running.value = false;
    finished.value = true;
  }

  /** 清空当前会话的内存日志（磁盘历史文件由 `clearBuildLogs` 单独删除）。
   *  用户主动"清空日志"时调用：条目、阶段/进度、错误与结果一并复位。 */
  function clear() {
    entries.value = [];
    taskId.value = "";
    voiceCode.value = "";
    running.value = false;
    finished.value = true;
    startedAt.value = 0;
    startedMs = 0;
    stageText.value = "";
    percent.value = 0;
    error.value = "";
    errorTraceback.value = "";
    result.value = null;
    seq = 0;
  }

  /** 是否有可展示的会话内容 */
  const hasSession = computed(() => entries.value.length > 0);

  /** 各级别条数（日志页徽标与筛选用） */
  const counts = computed(() => {
    let error = 0;
    let warn = 0;
    let info = 0;
    let debug = 0;
    for (const e of entries.value) {
      if (e.level === "error") error += 1;
      else if (e.level === "warn") warn += 1;
      else if (e.level === "debug") debug += 1;
      else info += 1;
    }
    return { error, warn, info, debug };
  });

  return {
    taskId,
    voiceCode,
    running,
    finished,
    startedAt,
    stageText,
    percent,
    error,
    errorTraceback,
    result,
    entries,
    hasSession,
    counts,
    clear,
    start,
    pushEvent,
    fail,
    stop,
  };
});
