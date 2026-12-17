/*
 * Android 真机 sherpa-onnx VITS 端侧推理探针（C API）。
 *
 * 由 android_sherpa_device_test.sh 用 NDK 交叉编译为 arm64-v8a 可执行文件，
 * push 到 /data/local/tmp 后直接调用官方 libsherpa-onnx-c-api.so，验证：
 *   1. 模型/词表/词典/规则 FST 在 Android 上能被 sherpa-onnx 正常加载；
 *   2. 7 输入 VITS 图能完成推理并写出合法 PCM16 WAV；
 *   3. 输出有限、非静音、峰值不削波；
 *   4. 不触发端侧缺失算子（如 ConvInteger）或 JNI/ORT 崩溃。
 *
 * 用法：
 *   android_sherpa_probe --model-dir <dir> --sid <n> --text <utf8> \
 *       --out <wav> [--noise-scale 0.2] [--noise-scale-w 0.8] \
 *       [--length-scale 1.0] [--speed 1.0] [--threads 4]
 */
#include <dirent.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>

#include "c-api.h"

static int has_ext(const char *name, const char *ext) {
  size_t n = strlen(name);
  size_t m = strlen(ext);
  return n > m && strcmp(name + n - m, ext) == 0;
}

static int collect_rules(const char *dir, const char *ext, char *out,
                         size_t cap) {
  DIR *d = opendir(dir);
  if (!d) return 0;
  char *names[64];
  int n = 0;
  struct dirent *e;
  while ((e = readdir(d)) != NULL && n < 64) {
    if (has_ext(e->d_name, ext)) {
      names[n] = strdup(e->d_name);
      if (names[n]) n++;
    }
  }
  closedir(d);
  for (int i = 0; i < n; i++) {
    for (int j = i + 1; j < n; j++) {
      if (strcmp(names[i], names[j]) > 0) {
        char *t = names[i];
        names[i] = names[j];
        names[j] = t;
      }
    }
  }
  size_t used = 0;
  out[0] = '\0';
  for (int i = 0; i < n; i++) {
    int w = snprintf(out + used, cap - used, "%s%s/%s", i ? "," : "", dir,
                     names[i]);
    if (w < 0 || (size_t)w >= cap - used) break;
    used += (size_t)w;
  }
  for (int i = 0; i < n; i++) free(names[i]);
  return n;
}

static int file_exists(const char *p) {
  struct stat st;
  return stat(p, &st) == 0 && S_ISREG(st.st_mode);
}

static int dir_exists(const char *p) {
  struct stat st;
  return stat(p, &st) == 0 && S_ISDIR(st.st_mode);
}

static char *read_text_file(const char *path) {
  FILE *f = fopen(path, "rb");
  if (!f) return NULL;
  if (fseek(f, 0, SEEK_END) != 0) {
    fclose(f);
    return NULL;
  }
  long sz = ftell(f);
  if (sz < 0 || sz > 65536) {
    fclose(f);
    return NULL;
  }
  rewind(f);
  char *buf = (char *)malloc((size_t)sz + 1);
  if (!buf) {
    fclose(f);
    return NULL;
  }
  size_t n = fread(buf, 1, (size_t)sz, f);
  fclose(f);
  buf[n] = '\0';
  while (n > 0 && (buf[n - 1] == '\n' || buf[n - 1] == '\r')) buf[--n] = '\0';
  return buf;
}

static void usage(const char *argv0) {
  fprintf(stderr,
          "usage: %s --model-dir <dir> --sid <n> (--text <utf8> | --text-file <file>) --out <wav>\n"
          "  [--noise-scale 0.2] [--noise-scale-w 0.8] [--length-scale 1.0]\n"
          "  [--speed 1.0] [--threads 4]\n",
          argv0);
}

int main(int argc, char **argv) {
  const char *model_dir = NULL;
  const char *text = NULL;
  const char *text_file = NULL;
  const char *out_wav = NULL;
  int sid = 0;
  int threads = 4;
  float noise_scale = 0.2f;
  float noise_scale_w = 0.8f;
  float length_scale = 1.0f;
  float speed = 1.0f;

  for (int i = 1; i < argc; i++) {
    if (strcmp(argv[i], "--model-dir") == 0 && i + 1 < argc) {
      model_dir = argv[++i];
    } else if (strcmp(argv[i], "--sid") == 0 && i + 1 < argc) {
      sid = atoi(argv[++i]);
    } else if (strcmp(argv[i], "--text") == 0 && i + 1 < argc) {
      text = argv[++i];
    } else if (strcmp(argv[i], "--text-file") == 0 && i + 1 < argc) {
      text_file = argv[++i];
    } else if (strcmp(argv[i], "--out") == 0 && i + 1 < argc) {
      out_wav = argv[++i];
    } else if (strcmp(argv[i], "--noise-scale") == 0 && i + 1 < argc) {
      noise_scale = (float)atof(argv[++i]);
    } else if (strcmp(argv[i], "--noise-scale-w") == 0 && i + 1 < argc) {
      noise_scale_w = (float)atof(argv[++i]);
    } else if (strcmp(argv[i], "--length-scale") == 0 && i + 1 < argc) {
      length_scale = (float)atof(argv[++i]);
    } else if (strcmp(argv[i], "--speed") == 0 && i + 1 < argc) {
      speed = (float)atof(argv[++i]);
    } else if (strcmp(argv[i], "--threads") == 0 && i + 1 < argc) {
      threads = atoi(argv[++i]);
    } else {
      usage(argv[0]);
      return 2;
    }
  }
  if (!model_dir || !out_wav || (!text && !text_file)) {
    usage(argv[0]);
    return 2;
  }
  char *text_owned = NULL;
  if (!text && text_file) {
    text_owned = read_text_file(text_file);
    if (!text_owned || text_owned[0] == '\0') {
      printf("{\"ok\":false,\"stage\":\"args\",\"error\":\"empty_or_unreadable_text_file\"}\n");
      free(text_owned);
      return 2;
    }
    text = text_owned;
  }
  if (threads < 1) threads = 1;

  char model_path[4096], lexicon_path[4096], tokens_path[4096];
  char dict_path[4096], fsts[8192], fars[4096];
  snprintf(model_path, sizeof(model_path), "%s/model.onnx", model_dir);
  snprintf(lexicon_path, sizeof(lexicon_path), "%s/lexicon.txt", model_dir);
  snprintf(tokens_path, sizeof(tokens_path), "%s/tokens.txt", model_dir);
  snprintf(dict_path, sizeof(dict_path), "%s/dict", model_dir);

  const char *missing = NULL;
  if (!file_exists(model_path)) missing = model_path;
  else if (!file_exists(lexicon_path)) missing = lexicon_path;
  else if (!file_exists(tokens_path)) missing = tokens_path;
  if (missing) {
    printf("{\"ok\":false,\"stage\":\"files\",\"error\":\"missing:%s\"}\n",
           missing);
    return 3;
  }
  collect_rules(model_dir, ".fst", fsts, sizeof(fsts));
  collect_rules(model_dir, ".far", fars, sizeof(fars));

  SherpaOnnxOfflineTtsConfig config;
  memset(&config, 0, sizeof(config));
  config.model.vits.model = model_path;
  config.model.vits.lexicon = lexicon_path;
  config.model.vits.tokens = tokens_path;
  config.model.vits.dict_dir = dir_exists(dict_path) ? dict_path : NULL;
  config.model.vits.noise_scale = noise_scale;
  config.model.vits.noise_scale_w = noise_scale_w;
  config.model.vits.length_scale = length_scale;
  config.model.num_threads = threads;
  config.model.provider = "cpu";
  config.model.debug = 0;
  config.rule_fsts = fsts[0] ? fsts : NULL;
  config.rule_fars = fars[0] ? fars : NULL;
  config.max_num_sentences = 1;
  config.silence_scale = 0.2f;

  printf("PROBE_BEGIN model_dir=%s sid=%d threads=%d ns=%.3f nsw=%.3f "
         "ls=%.3f speed=%.2f\n",
         model_dir, sid, threads, noise_scale, noise_scale_w, length_scale,
         speed);
  fflush(stdout);

  const SherpaOnnxOfflineTts *tts = SherpaOnnxCreateOfflineTts(&config);
  if (!tts) {
    printf("{\"ok\":false,\"stage\":\"load\","
           "\"error\":\"SherpaOnnxCreateOfflineTts returned NULL\"}\n");
    return 4;
  }
  int32_t sample_rate = SherpaOnnxOfflineTtsSampleRate(tts);
  int32_t num_speakers = SherpaOnnxOfflineTtsNumSpeakers(tts);
  printf("LOAD_OK sample_rate=%d num_speakers=%d\n", (int)sample_rate,
         (int)num_speakers);
  fflush(stdout);

#pragma GCC diagnostic push
#pragma GCC diagnostic ignored "-Wdeprecated-declarations"
  const SherpaOnnxGeneratedAudio *audio =
      SherpaOnnxOfflineTtsGenerate(tts, text, sid, speed);
#pragma GCC diagnostic pop
  if (!audio || audio->n <= 0 || !audio->samples) {
    printf("{\"ok\":false,\"stage\":\"generate\","
           "\"error\":\"empty audio\"}\n");
    if (audio) SherpaOnnxDestroyOfflineTtsGeneratedAudio(audio);
    SherpaOnnxDestroyOfflineTts(tts);
    return 5;
  }
  double sum_sq = 0.0;
  double peak = 0.0;
  int finite = 1;
  int32_t clipped = 0;
  for (int32_t i = 0; i < audio->n; i++) {
    float v = audio->samples[i];
    if (!isfinite(v)) finite = 0;
    double av = fabs((double)v);
    if (av > peak) peak = av;
    if (av > 0.99) clipped++;
    sum_sq += (double)v * (double)v;
  }
  double rms = sqrt(sum_sq / (double)audio->n);
  double clip_pct = 100.0 * (double)clipped / (double)audio->n;
  int wrote = SherpaOnnxWriteWave(audio->samples, audio->n,
                                  audio->sample_rate, out_wav);
  printf("{\"ok\":%s,\"stage\":\"generate\",\"sample_rate\":%d,"
         "\"num_speakers\":%d,\"samples\":%d,\"duration_s\":%.3f,"
         "\"rms\":%.6f,\"peak\":%.6f,\"finite\":%s,\"clip_pct\":%.3f,"
         "\"wav_written\":%s,\"wav\":\"%s\"}\n",
         (wrote && finite && rms > 1e-5 && peak <= 1.0) ? "true" : "false",
         (int)audio->sample_rate, (int)num_speakers, (int)audio->n,
         (double)audio->n / (audio->sample_rate > 0 ? audio->sample_rate : 1),
         rms, peak, finite ? "true" : "false", clip_pct,
         wrote ? "true" : "false", out_wav);
  SherpaOnnxDestroyOfflineTtsGeneratedAudio(audio);
  SherpaOnnxDestroyOfflineTts(tts);
  return (wrote && finite && rms > 1e-5 && peak <= 1.0) ? 0 : 6;
}
