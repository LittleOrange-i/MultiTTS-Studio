package com.mtts.deviceprobe;

import android.app.Activity;
import android.content.Intent;
import android.os.Bundle;
import android.speech.tts.TextToSpeech;
import android.speech.tts.UtteranceProgressListener;
import android.speech.tts.Voice;
import android.util.Base64;
import android.util.Log;

import java.io.File;import java.io.FileOutputStream;
import java.nio.charset.StandardCharsets;
import java.util.Locale;
import java.util.Set;

/**
 * 真机 TTS 引擎探针：显式绑定 MultiTTS（org.nobody.multitts）的 TTS_SERVICE，
 * 通过标准 Android TextToSpeech API 合成到应用私有外部目录 probe.wav，
 * 并把引擎/音色/文件大小写入 result.txt 供 adb 拉取校验。
 *
 * 启动：
 *   adb shell am start -n com.mtts.deviceprobe/.ProbeActivity \
 *       --es text "今天天气很好" --es voice "真实音色"
 */
public class ProbeActivity extends Activity implements TextToSpeech.OnInitListener {
    private static final String TAG = "MTTS_PROBE";
    private TextToSpeech tts;
    private File resultFile;
    private File wavFile;
    private String text = "今天天气很好";
    private String voiceHint = "真实音色";
    private String chosenName = "default";
    private boolean finished = false;

    private static String decodeB64(String s) {
        if (s == null || s.isEmpty()) return null;
        try {
            return new String(Base64.decode(s, Base64.DEFAULT), StandardCharsets.UTF_8);
        } catch (Throwable e) {
            return null;
        }
    }

    private void writeResult(String s) {
        try {
            if (resultFile == null) {
                resultFile = new File(getExternalFilesDir(null), "result.txt");
            }
            try (FileOutputStream fos = new FileOutputStream(resultFile, false)) {
                fos.write(s.getBytes(StandardCharsets.UTF_8));
            }
        } catch (Exception e) {
            Log.e(TAG, "writeResult failed", e);
        }
    }

    private void finishOnce() {
        if (finished) return;
        finished = true;
        finish();
    }

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        Intent it = getIntent();
        if (it != null) {
            boolean b64 = it.getBooleanExtra("b64", false);
            String t = b64
                    ? decodeB64(it.getStringExtra("text_b64"))
                    : it.getStringExtra("text");
            if (t != null && !t.isEmpty()) text = t;
            String v = b64
                    ? decodeB64(it.getStringExtra("voice_b64"))
                    : it.getStringExtra("voice");
            if (v != null && !v.isEmpty()) voiceHint = v;
        }
        File dir = getExternalFilesDir(null);
        if (dir != null && !dir.exists()) dir.mkdirs();
        wavFile = new File(dir, "probe.wav");
        resultFile = new File(dir, "result.txt");
        writeResult("INIT_START\n");
        Log.i(TAG, "creating TextToSpeech engine=org.nobody.multitts text=" + text
                + " voice=" + voiceHint);
        try {
            tts = new TextToSpeech(this, this, "org.nobody.multitts");
        } catch (Throwable e) {
            Log.e(TAG, "TextToSpeech constructor failed", e);
            writeResult("ERR constructor:" + e + "\n");
            finishOnce();
        }
    }

    @Override
    public void onInit(int status) {
        if (status != TextToSpeech.SUCCESS) {
            Log.e(TAG, "TTS init failed status=" + status);
            writeResult("ERR init_status=" + status + "\n");
            finishOnce();
            return;
        }
        Log.i(TAG, "TTS init success engine=" + tts.getDefaultEngine());
        try {
            int lang = tts.setLanguage(Locale.CHINA);
            Log.i(TAG, "setLanguage zh-CN -> " + lang);
            Set<Voice> voices = tts.getVoices();
            Voice chosen = null;
            if (voices != null) {
                for (Voice v : voices) {
                    Log.i(TAG, "voice name=" + v.getName() + " locale=" + v.getLocale());
                    if (v.getName() != null && v.getName().contains(voiceHint)) {
                        chosen = v;
                        break;
                    }
                }
                if (chosen == null) {
                    for (Voice v : voices) {
                        if (v.getLocale() != null
                                && v.getLocale().toString().toLowerCase().startsWith("zh")) {
                            chosen = v;
                            break;
                        }
                    }
                }
            }
            if (chosen != null) {
                int r = tts.setVoice(chosen);
                chosenName = chosen.getName();
                Log.i(TAG, "setVoice " + chosenName + " -> " + r);
            } else {
                Log.w(TAG, "no matching voice, use engine default");
            }
            tts.setOnUtteranceProgressListener(new UtteranceProgressListener() {
                @Override
                public void onStart(String id) {
                    Log.i(TAG, "synth start " + id);
                }

                @Override
                public void onDone(String id) {
                    long sz = wavFile.length();
                    Log.i(TAG, "synth done " + id + " size=" + sz);
                    writeResult("OK\nengine=" + tts.getDefaultEngine()
                            + "\nvoice=" + chosenName + "\nfile=" + wavFile.getAbsolutePath()
                            + "\nbytes=" + sz + "\n");
                    finishOnce();
                }

                @Override
                public void onError(String id) {
                    Log.e(TAG, "synth error " + id);
                    writeResult("ERR synth_error id=" + id + "\n");
                    finishOnce();
                }

                @Override
                public void onError(String id, int code) {
                    Log.e(TAG, "synth error " + id + " code=" + code);
                    writeResult("ERR synth_error id=" + id + " code=" + code + "\n");
                    finishOnce();
                }
            });
            if (wavFile.exists()) wavFile.delete();
            int r = tts.synthesizeToFile(text, null, wavFile, "probe-1");
            Log.i(TAG, "synthesizeToFile -> " + r);
            if (r != TextToSpeech.SUCCESS) {
                writeResult("ERR synth_return=" + r + "\n");
                finishOnce();
            }
        } catch (Throwable e) {
            Log.e(TAG, "synth exception", e);
            writeResult("ERR exception:" + e + "\n");
            finishOnce();
        }
    }

    @Override
    protected void onDestroy() {
        try {
            if (tts != null) {
                tts.stop();
                tts.shutdown();
            }
        } catch (Throwable ignored) {
        }
        super.onDestroy();
    }
}
