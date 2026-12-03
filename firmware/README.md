# ESP32-S3 接线与刷机

这份固件对应乐鑫 **ESP32-S3-DevKitC-1-N8R8**（ESP32-S3-WROOM-1-N8R8 模组，8 MB Flash、8 MB Octal PSRAM）。另备 INMP441 I²S 麦克风模块、MAX98357A I²S 单声道功放模块、8 Ω / 2 W 或更高额定功率的扬声器、常开瞬时按键、杜邦线和支持数据传输的 USB 线。[开发板与针脚图](https://docs.espressif.com/projects/esp-dev-kits/en/latest/esp32s3/esp32-s3-devkitc-1/user_guide_v1.1.html)

## 接线

断电接线。表内数字按板上标注的 GPIO 编号。用开发板 USB 转串口（UART）接口给板子供电并烧录。

| 配件 | 连接 |
| --- | --- |
| INMP441 | VDD → 3V3，GND 和 L/R → GND，SCK → GPIO4，WS → GPIO5，SD → GPIO6 |
| MAX98357A 功放（带默认 SD 上拉的 breakout） | VIN → 5V，GND → GND，BCLK → GPIO15，LRC → GPIO16，DIN → GPIO17。GAIN 和 SD 保留模块默认接法 |
| 扬声器 | 两端分别接功放的 SPK+ 和 SPK−，两端均与地隔离 |
| 说话按钮 | 一端接 GPIO7，另一端接 GND。代码启用内部上拉 |

麦克风按左声道采样，L/R 接地。功放从独立的 I²S 引脚接收左右相同的音频。板卡和两个模块共地。[INMP441 数据手册](https://invensense.tdk.com/wp-content/uploads/2015/02/INMP441.pdf) · [MAX98357A 模块引脚](https://learn.adafruit.com/adafruit-max98357-i2s-class-d-mono-amp/pinouts) · [乐鑫 I²S API](https://docs.espressif.com/projects/arduino-esp32/en/latest/api/i2s.html)

## 配置与烧录

1. 从项目根目录运行 `cp firmware/voice_doll/config.example.h firmware/voice_doll/config.h`。填入 2.4 GHz Wi-Fi 的 `WIFI_SSID`、`WIFI_PASSWORD`，板子可访问的完整 `TURN_URL`（包含 `/api/turn`）和这只玩偶的 `DEVICE_TOKEN`（默认实体从服务端 `.env` 复制，额外实体从管理后台的绑定结果复制）。示例 IP 要替换成服务器局域网 IP。HTTPS 地址要填写 `ROOT_CA`（签发服务器证书的根证书 PEM），用与证书匹配的域名，同时允许板子进行 DNS 解析、通过 NTP 同步时钟（出站 UDP 123）。HTTP 只适合可信局域网调试，设备令牌和音频会以明文传输。
2. Arduino IDE 的开发板管理器中安装 **esp32 by Espressif Systems 3.3.7**。若搜索不到，在开发板管理器地址添加 `https://espressif.github.io/arduino-esp32/package_esp32_index.json`。打开 `firmware/voice_doll/voice_doll.ino`，选择 **ESP32S3 Dev Module**、**Flash Size 8 MB**、**Partition Scheme 8M with spiffs**、**OPI PSRAM**、**USB CDC On Boot Disabled**。
3. 用 USB 线插开发板的 **UART** 口，选择对应串口并上传；需要手动进入下载模式时，按住 BOOT，点按 RESET，再松开 BOOT。烧录结束后按 RESET。打开 115200 波特率串口监视器。[Arduino-ESP32 安装说明](https://docs.espressif.com/projects/arduino-esp32/en/latest/installing.html)
4. Wi-Fi 连通后，用外接按钮按住说话，松开发送。每轮录音 0.25–8 秒，到 8 秒自动送出。设备向后台发出一个请求，待三段式处理完毕后播放应答；播完并松开按钮即可进行下一轮。串口出现 `Playback complete` 表示收到并播放了完整响应。

也可用 Arduino CLI，以下命令从项目根目录执行。先按照第 1 步配置，再用 `arduino-cli board list` 的输出替换最后一条指令中的串口。

```sh
arduino-cli core update-index --additional-urls https://espressif.github.io/arduino-esp32/package_esp32_index.json
arduino-cli core install esp32:esp32@3.3.7 --additional-urls https://espressif.github.io/arduino-esp32/package_esp32_index.json
arduino-cli board list
arduino-cli compile --fqbn esp32:esp32:esp32s3:FlashSize=8M,PartitionScheme=default_8MB,PSRAM=opi --output-dir firmware/build firmware/voice_doll
arduino-cli upload --fqbn esp32:esp32:esp32s3:FlashSize=8M,PartitionScheme=default_8MB,PSRAM=opi --port YOUR_SERIAL_PORT --input-dir firmware/build firmware/voice_doll
```

## 联调与排查

- **没有录到声音**。确认 INMP441 的 SD 接 GPIO6、L/R 接地、供电为 3.3 V。串口只出现按键过短提示时，持续按住至少 0.25 秒。
- **返回 401 或 403**。核对设备令牌是否属于该实体，确认后台是否已轮换，重新刷入修改后的配置。
- **负数状态码或超时**。先确认板子能通过本 Wi-Fi 访问服务器和端口，再核对 HTTPS 根证书、域名与时钟；固件等候首个响应最多 65 秒。模型服务、音色和云 API 令牌在服务端调整。
- **扬声器没响**。检查功放 5 V 和共地、DIN 和麦克风 SD 是否分别接对，以及模块 SD 是否已使能。音频返回应带有 `Content-Length`，正文为 16 kHz、单声道、16 位小端有符号 PCM；HTTP 反向代理须保留这个长度。最长应答 30 秒。
- **提示选择 OPI PSRAM**。核对模组后缀 N8R8 和 IDE 的 OPI PSRAM 选项，再次编译并刷机。设备令牌、Wi-Fi 配置会写进本地固件，公开仓库只保留模板和源码。
