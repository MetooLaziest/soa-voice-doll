#include <Arduino.h>
#include <ESP_I2S.h>
#include <HTTPClient.h>
#include <NetworkClientSecure.h>
#include <WiFi.h>
#include <time.h>

#if __has_include("config.h")
#include "config.h"
#else
#include "config.example.h"
#endif

constexpr uint32_t SAMPLE_RATE = 16000;
constexpr size_t FRAME_SAMPLES = 160;  // 10 ms，既能及时检测松键，又能整块读麦克风。
constexpr size_t MAX_SAMPLES = SAMPLE_RATE * 8;
constexpr size_t WAV_HEADER = 44;
constexpr size_t MIN_SAMPLES = SAMPLE_RATE / 4;
constexpr size_t MAX_REPLY_BYTES = SAMPLE_RATE * sizeof(int16_t) * 30;

I2SClass microphone;
I2SClass amplifier;
// 8 秒单声道录音约 250 KiB；从板上的 PSRAM 一次分配，之后每轮复用。
uint8_t *recording = nullptr;
int32_t micFrame[FRAME_SAMPLES];
bool ready = false;
bool armed = false;
uint32_t armAfter = 0;

void put16(uint8_t *p, uint16_t v) {
  p[0] = v;
  p[1] = v >> 8;
}

void put32(uint8_t *p, uint32_t v) {
  put16(p, v);
  put16(p + 2, v >> 16);
}

void writeWavHeader(uint32_t pcmBytes) {
  memcpy(recording, "RIFF", 4);
  put32(recording + 4, 36 + pcmBytes);
  memcpy(recording + 8, "WAVEfmt ", 8);
  put32(recording + 16, 16);
  put16(recording + 20, 1);  // PCM
  put16(recording + 22, 1);  // 单声道
  put32(recording + 24, SAMPLE_RATE);
  put32(recording + 28, SAMPLE_RATE * 2);
  put16(recording + 32, 2);
  put16(recording + 34, 16);
  memcpy(recording + 36, "data", 4);
  put32(recording + 40, pcmBytes);
}

bool readMicFrame() {
  return microphone.readBytes(reinterpret_cast<char *>(micFrame), sizeof(micFrame)) == sizeof(micFrame);
}

size_t recordPress() {
  size_t samples = 0;
  Serial.println("Recording");
  // loop() 已经读到按键按下时的第一帧。INMP441 在 32-bit 左槽中输出左对齐采样。
  do {
    for (int32_t sample : micFrame) {
      put16(recording + WAV_HEADER + samples * 2, static_cast<uint16_t>(sample >> 16));
      ++samples;
    }
    if (samples >= MAX_SAMPLES || digitalRead(TALK_BUTTON) == HIGH) break;
    if (!readMicFrame()) {
      Serial.println("Microphone read failed");
      return 0;
    }
  } while (true);
  writeWavHeader(samples * 2);
  return samples;
}

bool readAudioBlock(NetworkClient &stream, uint8_t *block, size_t length) {
  // TCP 分段和 TLS 记录边界可能落在半个 PCM 采样内，先组装整块再交给 I²S。
  size_t filled = 0;
  uint32_t lastData = millis();
  while (filled < length) {
    int available = stream.available();
    if (available <= 0) {
      if (!stream.connected() || millis() - lastData >= 5000) return false;
      delay(1);
      continue;
    }
    size_t amount = min(length - filled, static_cast<size_t>(available));
    int received = stream.read(block + filled, amount);
    if (received <= 0) return false;
    filled += received;
    lastData = millis();
  }
  return true;
}

bool playReply(NetworkClient &stream, size_t remaining) {
  uint8_t pcm[1024];
  // API 单声道 PCM 同时向左右声道发送，允许功放选任一声道或 L/R 混音。
  if (!amplifier.begin(I2S_MODE_STD, SAMPLE_RATE, I2S_DATA_BIT_WIDTH_16BIT,
                       I2S_SLOT_MODE_MONO, I2S_STD_SLOT_BOTH)) return false;
  bool complete = true;
  while (remaining > 0) {
    size_t amount = remaining < sizeof(pcm) ? remaining : sizeof(pcm);
    if (!readAudioBlock(stream, pcm, amount) || amplifier.write(pcm, amount) != amount) {
      complete = false;
      break;
    }
    remaining -= amount;
  }
  // DMA 有六组 240 帧音频缓冲，等末帧离开总线再关闭功放时钟。
  delay(100);
  amplifier.end();
  return complete;
}

void postTurn(NetworkClient &client, size_t samples) {
  HTTPClient http;
  http.setConnectTimeout(6000);
  http.setTimeout(65000);
  if (!http.begin(client, TURN_URL)) {
    Serial.println("Invalid TURN_URL");
    return;
  }
  // 保持单次 POST，设备掉线时手动重新按键，避免模型被意外重复计费。
  http.setFollowRedirects(HTTPC_DISABLE_FOLLOW_REDIRECTS);
  const char *headers[] = {"Content-Type"};
  http.collectHeaders(headers, 1);
  http.addHeader("Authorization", String("Bearer ") + DEVICE_TOKEN);
  http.addHeader("Content-Type", "audio/wav");
  http.addHeader("Accept", "audio/pcm");
  int status = http.POST(recording, WAV_HEADER + samples * 2);
  if (status != HTTP_CODE_OK) {
    Serial.printf("Turn failed, HTTP/client status %d\n", status);
  } else {
    int size = http.getSize();
    if (!http.header("Content-Type").startsWith("audio/pcm") || size <= 0 ||
        size % 2 != 0 || static_cast<size_t>(size) > MAX_REPLY_BYTES) {
      Serial.println("Unexpected reply format/length");
    } else {
      auto &stream = http.getStream();
      stream.setTimeout(5000);
      Serial.println(playReply(stream, size) ? "Playback complete" : "Playback interrupted");
    }
  }
  http.end();
}

void sendRecording(size_t samples) {
  if (WiFi.status() != WL_CONNECTED) {
    Serial.println("Wi-Fi disconnected");
    return;
  }
  if (String(TURN_URL).startsWith("https://")) {
    if (!ROOT_CA[0] || time(nullptr) < 1700000000) {
      Serial.println("HTTPS needs a root CA and synchronized clock");
      return;
    }
    NetworkClientSecure client;
    client.setCACert(ROOT_CA);
    postTurn(client, samples);
  } else if (String(TURN_URL).startsWith("http://")) {
    NetworkClient client;
    postTurn(client, samples);
  } else {
    Serial.println("TURN_URL must use http:// or https://");
  }
}

void setup() {
  Serial.begin(115200);
  pinMode(TALK_BUTTON, INPUT_PULLUP);
  if (!WIFI_SSID[0] || !DEVICE_TOKEN[0]) {
    Serial.println("Set Wi-Fi and device token in config.h, then flash again.");
    return;
  }
  recording = static_cast<uint8_t *>(ps_malloc(WAV_HEADER + MAX_SAMPLES * 2));
  if (!recording) {
    Serial.println("Select ESP32-S3 N8R8 with OPI PSRAM.");
    return;
  }
  microphone.setPins(MIC_BCLK, MIC_WS, -1, MIC_DATA);
  amplifier.setPins(AMP_BCLK, AMP_WS, AMP_DATA);
  if (!microphone.begin(I2S_MODE_STD, SAMPLE_RATE, I2S_DATA_BIT_WIDTH_32BIT,
                        I2S_SLOT_MODE_MONO, I2S_STD_SLOT_LEFT)) {
    Serial.println("Microphone init failed");
    return;
  }
  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(true);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  if (String(TURN_URL).startsWith("https://")) configTime(0, 0, "pool.ntp.org", "time.cloudflare.com");
  Serial.println("Connecting to Wi-Fi. Release button, then hold to speak.");
  armAfter = millis() + 300;
  ready = true;
}

void loop() {
  if (!ready) {
    delay(1000);
    return;
  }
  static bool wifiConnected = false;
  bool connected = WiFi.status() == WL_CONNECTED;
  if (connected != wifiConnected) {
    Serial.println(connected ? "Wi-Fi connected; hold button to speak" : "Wi-Fi disconnected; reconnecting");
    wifiConnected = connected;
  }
  // 待机时持续排空 DMA。上轮应答期间、上电期间的旧音频不会进入下一轮。
  if (!readMicFrame()) {
    delay(20);
    return;
  }
  bool pressed = digitalRead(TALK_BUTTON) == LOW;
  if (!pressed && static_cast<int32_t>(millis() - armAfter) >= 0) armed = true;
  if (!pressed || !armed) return;
  armed = false;
  size_t samples = recordPress();
  if (samples >= MIN_SAMPLES) sendRecording(samples);
  else Serial.println("Hold button for at least 250 ms");
  armAfter = millis() + 300;
}
