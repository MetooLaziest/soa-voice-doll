# SOA 对话玩偶 · ESP32-S3

用一块 ESP32-S3 做一只可以按键对话的玩偶。按住按钮说话、松开上传，服务依次完成**语音识别（ASR）→ 大语言模型回复（LLM）→ 语音合成（TTS）**，板子通过扬声器播放回复。管理员可以在浏览器里改音色、模型和人格，下一次按键就能听到变化。

一套服务可连接多只 ESP32-S3。每只玩偶通过独立令牌绑定角色模板，在自己的对话中积累记忆和表达偏好。服务把录音发给百炼，把当前转写、人设、相关记忆及世界观发给选定的 LLM，把回复文本交给 MiniMax。原始录音仅在内存处理。

| 你要完成的事 | 项目入口 |
|---|---|
| 准备硬件并烧录 | [Arduino 固件](firmware/voice_doll/voice_doll.ino) · [固件配置模板](firmware/voice_doll/config.example.h) · [接线与烧录详解](firmware/README.md) |
| 部署服务、登录后台 | [服务入口](server/app.py) · [环境变量模板](.env.example) · [账号与设置初始化 SQL](server/schema.sql) |
| 更换供应商或联调板子 | [三段式适配代码](server/providers.py) · [电脑端语音验收工具](server/check_turn.py) |

**验证状态**：固件已针对 N8R8 用 Arduino-ESP32 3.3.7 交叉编译。服务端有不计费的离线测试。真实云账号的识别与合成、实体板的收音与扬声器播放需要按第 4、5 节验收。

## 五层 Agent

玩家与哪一只玩偶说话，由板上令牌决定。五层逻辑共同处理这一轮对话，常规回复只调用一次对话模型。开发者可以从 [对话编排](server/agent.py)、[实体状态](server/roster.py) 和 [语音入口](server/app.py) 跟踪完整流程。

| 层 | 作者配置与运行行为 |
|---|---|
| 1 · 人设与拦截词 | 模板保存角色身份、说话边界和逐行填写的拦截词。转写和拟朗读的回复都做文本匹配。命中后播放固定的换话题提示，跳过该轮记忆、技能和成长写入。 |
| 2 · 上下文与长短期记忆 | 每只玩偶在 SQLite 中保留最近 4 轮对话。对它说「请记住我喜欢听雨」，会额外保存一条长期事实；最多保留最近 12 条，每条最多 200 字。后续闲聊和服务重启后仍可召回。 |
| 3 · 性格与成长 | 四个 0–100 分值决定当前类型和表达风格。模型随本轮回复给出至多一个方向的反馈，服务端累计、限幅并保存。管理员可编辑 16 型风格、调整实体数值或暂停成长。 |
| 4 · IP 世界观与 NFC 记忆 | 作者在模板写 IP 设定，NFC 页面后端可将一次探索事件写入对应实体。保留最近 8 个事件，作为背景资料参与后续对话。 |
| 5 · 技能 | 模板可启用 AIoT 小灯示例。明确说「打开小灯」或「关闭小灯」，服务记录该实体的目标状态，设备适配器可读取并执行。 |

### 配置模板、实体与成长

1. 管理员登录 `/admin`，展开「新建模板」，填写人设、拦截词、IP 世界观、模型和音色，设置 E、S、T、J 的初始分。比如 E=49、其余三轴=50，起始类型是 ISTJ。
2. 在「玩偶实体」里输入名称、选择模板并绑定。复制仅显示一次的令牌到对应板子的 `config.h`。同一模板可以创建多只玩偶，每只拥有自己的当前分值和记忆。
3. 在模板里修改人设、音色、技能或世界观，关联实体在下一轮采用新配置。修改模板的**初始分**仅影响新建或重新初始化的实体。实体面板可查看当前类型、分值、累计反馈和完成轮数。
4. 手动保存实体数值会清零待累计反馈。「仅清空记忆」清除对话、托记和 NFC 事件，保留性格。重新绑定或按模板初始化会恢复目标模板基线，同时清空记忆、成长记录和技能状态，保留实体令牌及成长开关。

**数值怎么变。** 四轴高分端依次为 E、S、T、J，低分端为 I、N、F、P；50 分归高分端。模型根据当前话语判断对方是否在鼓励玩偶采用某种长期表达习惯。例如「以后你也可以主动找话题，我很喜欢」可能产生 E 反馈；「我今天很开心」通常没有方向。单轴净积累 3 次同向反馈移动 1 分，反向反馈抵消，分值限定在 0–100。若 E 从 49 升到 50，下一轮就使用 E 开头的类型风格。这些分值描述**玩偶**的表达习惯。

成长只接受有限的字母信号。兼容模型仅返回普通文本时，仍可正常朗读，该轮没有成长增量。音频合成成功后才提交状态；后台在处理期间重置了实体或修改了模板，过期回合的写入会被丢弃。

### 接入 NFC 页面和 AIoT

下面的请求由 NFC 页面自己的后端或设备适配器发出。令牌应保存在设备或服务端，公开网页和 NFC 标签里只放页面地址或事件标识。服务从令牌确定玩偶，示例中的 `DOLL_TOKEN` 为该实体令牌，`DOLL_URL` 为部署根地址。

~~~sh
curl --fail "$DOLL_URL/api/nfc-memory" -H "Authorization: Bearer $DOLL_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"event_id":"harbor-visit-001","memory":"在第七码头获得了灯塔徽章"}'
curl --fail "$DOLL_URL/api/skills/light" -H "Authorization: Bearer $DOLL_TOKEN"
~~~

事件仍在最近 8 条中时，同一 ID 和内容重复提交只保留一次。现在可以问玩偶「我们在码头找到了什么？」。小灯接口在模板启用该技能后返回 `{"on":null}`（还没有指令）、`{"on":true}` 或 `{"on":false}`。外接控制器读取目标状态后驱动实际灯具。仓库配套的 ESP32 固件用于语音采集和播放；上述两个接口供 NFC 页面后端和灯具适配器接入。

## 1. 准备硬件

参考板是乐鑫 **ESP32-S3-DevKitC-1-N8R8**，模组标识 **ESP32-S3-WROOM-1-N8R8**，带 8 MB Flash 和 8 MB OPI PSRAM。另需 INMP441 I²S 麦克风模块、MAX98357A I²S 功放模块、8 Ω / 2 W 或以上的小扬声器、常开按钮、支持传数据的 USB 线和 2.4 GHz Wi-Fi。下表使用板上丝印的 GPIO 号。断电接线，接好后用板子的 USB 供电。[乐鑫开发板手册](https://docs.espressif.com/projects/esp-dev-kits/en/latest/esp32s3/esp32-s3-devkitc-1/user_guide.html)

| 模块 | 接到开发板 |
|---|---|
| INMP441 | VDD → 3V3，GND、L/R → GND，SCK → GPIO4，WS → GPIO5，SD → GPIO6 |
| MAX98357A | VIN → 5V，GND → GND，BCLK → GPIO15，LRC → GPIO16，DIN → GPIO17。使用默认启用的功放模块；喇叭两端接 SPK+、SPK−，两端均与板上地线隔离。 |
| 按钮 | 一端 GPIO7，另一端 GND。固件启用内部上拉。 |

## 2. 创建云开发者账号，准备三个 API 配置项

下面是**中国内地**的默认组合。开发者自行开通模型调用权限和额度，费用计入自己的云账号。

| 环节 | 厂商与模型 | 地址 | 填入服务端的令牌 |
|---|---|---|---|
| 语音识别 | 阿里云百炼北京，`qwen3-asr-flash` | OpenAI 兼容的 `/chat/completions`，使用下述北京 API 根地址 | `DASHSCOPE_API_KEY` |
| 模型回复 | 阿里云百炼北京，`qwen-plus` | 默认根地址 `https://dashscope.aliyuncs.com/compatible-mode/v1`，后台可切换 | `LLM_API_KEY` |
| 语音合成 | MiniMax 国内开放平台，`speech-2.8-hd`，初始音色 `female-shaonv` | `POST https://api.minimax.cn/v1/t2a_v2` | `MINIMAX_API_KEY` |

1. **阿里云百炼**：登录或注册阿里云账号，开通百炼，选择华北 2（北京）业务空间，创建 API Key，确认空间可以调用上述两个模型。默认两段都使用百炼，可把同一个有相应权限的 Key 填入两个变量。如果控制台提供业务空间专属域名，把真实 Workspace ID 填入 `DASHSCOPE_WORKSPACE_ID` 用于 ASR；要让 LLM 也走专属域名，把 `https://实际WorkspaceID.cn-beijing.maas.aliyuncs.com/compatible-mode/v1` 填入 `LLM_ALLOWED_BASE_URLS`，再在后台选中并保存。两项配置相互独立。[百炼创建 API Key](https://help.aliyun.com/zh/model-studio/get-api-key) · [Workspace ID](https://help.aliyun.com/zh/model-studio/obtain-the-app-id-and-workspace-id) · [Qwen ASR 接口](https://help.aliyun.com/zh/model-studio/qwen-asr-api-reference)
2. **MiniMax**：注册国内开放平台账号，在「账户管理 → 接口密钥」创建按量付费 API Key，确认语音额度可用。将它填入 `MINIMAX_API_KEY`。本项目使用同步语音接口和 Bearer 鉴权，所需配置中没有 Group ID。音色请填写系统音色列表里的 `voice_id`。[注册、密钥与余额](https://platform.minimax.cn/docs/guides/quickstart-preparation) · [语音 API](https://platform.minimax.cn/docs/api-reference/speech-t2a-http) · [音色列表](https://platform.minimax.cn/docs/faq/system-voice-id)
3. **替换 LLM**：使用支持 OpenAI Chat Completions、文本消息和 `max_tokens` 的服务。把该厂商的 Key 写入 `LLM_API_KEY`，将 `LLM_ALLOWED_BASE_URLS` 设为该 Key 所属的完整 HTTPS API 根地址，重启，在后台选择根地址、填写真实模型 ID 并保存。程序自行追加 `/chat/completions`。每个实例使用一把 LLM Key，允许列表中的地址都必须能接收这把 Key。ASR 与 TTS 仍分别使用自己的令牌。

## 3. 从空目录部署后台

命令面向 Linux / macOS，需要 Git 和带 SQLite、SSL、scrypt 的 **Python 3.11 或更新版本**。服务仅依赖 Python 标准库。以下命令都在仓库根目录执行。

```sh
git clone https://github.com/MetooLaziest/soa-voice-doll.git
cd soa-voice-doll
python3 --version
python3 server/app.py init
```

`init` 创建私有的 `.env`，生成随机 `DEVICE_TOKEN`，并把 [schema.sql](server/schema.sql) 应用到 `data/doll.sqlite3`。重复执行会保留已有账号、设置与设备令牌。用编辑器打开 `.env`，填写上文三个云 Key，格式为每行 `KEY=value`，值无需引号。直接设置的进程环境变量优先；修改 `.env` 后重启服务。设备令牌用于板子访问自己的后台，与两家云平台的 Key 各自独立。

**创建项目自己的账号。** 云平台开发者身份和本地后台账号分别创建。以下命令会提示输入两次密码，长度 12–256 个字符。示例用户名可以替换，项目没有预设密码。

```sh
python3 server/app.py create-account admin owner
python3 server/app.py create-account developer maker
python3 server/app.py serve --host 0.0.0.0 --port 8080
```

这条启动命令适用于可信局域网。打开同一台电脑上的 `http://127.0.0.1:8080/admin`。手机可在同一 Wi-Fi 下访问 `http://服务器局域网IP:8080/admin`。局域网调试使用明文 HTTP，请限制 8080 的来源。云主机部署见第 6 节。

| 本地身份 | 可执行的操作 |
|---|---|
| 管理员 `admin` | 管理模板、实体、设备令牌、四维分值、成长开关及 16 型风格，配置模型和音色 |
| 开发者 `developer` | 登录查看当前配置，协助固件联调。写入设置需要管理员身份 |
| 玩偶设备 | 用独立的 `DEVICE_TOKEN` 上传语音，不需要后台账号 |

**旧版升级**：先停服务备份 `data/` 和 `.env`，更新代码，再执行 `python3 server/app.py init` 并重启。已有账号、设备令牌、模型、人设和音色迁入或沿用默认模板与默认实体，第一块板可继续使用现有固件。重复初始化会保留已积累的分数和记忆。

数据库的 `templates` 存模板，`dolls` 存实体、绑定、数值及待累计反馈，`mbti_styles` 存 16 型风格，`memories` 与 `light_state` 存实体记忆和技能状态。账号和会话沿用旧表，`settings` 用于旧版迁移。SQL 可在空 SQLite 数据库执行。需要把建表单独交给数据库工具时，先创建私有的 `data/` 目录，再运行 `sqlite3 data/doll.sqlite3 < server/schema.sql`；设备令牌和账号仍用上面的命令生成。备份时先停服务，再将整个 `data/` 和 `.env` 分别妥善保存。

## 4. 在电脑上先验收一轮

另开终端，进入项目目录。前两项不需硬件或云额度。

```sh
python3 -m unittest discover -s server -v
curl --fail http://127.0.0.1:8080/healthz
```

健康接口应返回 `{"status": "ok"}`。用管理员登录，写一句容易听出区别的人格提示词，例如「用一句简短的中文回答，称呼我为船长」，保存后用开发者账号登录确认设置可读。健康接口只确认服务进程已启动。

**验证真实三段式**会调用你配置的计费 API。准备一段清楚的人声 WAV，PCM16、单声道、16 kHz、8 秒以内。若电脑已有 FFmpeg，可用第一行转换自己的录音；已有合规 WAV 可直接执行第二行。

```sh
ffmpeg -i my-recording.m4a -t 8 -ac 1 -ar 16000 -c:a pcm_s16le question.wav
python3 server/check_turn.py question.wav reply.wav
```

播放 `reply.wav`，确认答复与提问相关、音色和人格符合设置。工具从本机读取设备令牌并访问回环地址，输出文件需要使用新文件名。此步能把云配置问题和板子接线问题分开检查。

## 5. 修改固件、刷机、说第一句话

复制配置模板，再编辑副本。云 API Key 全部留在服务端。

```sh
cp firmware/voice_doll/config.example.h firmware/voice_doll/config.h
```

| 固件字段 | 填什么 |
|---|---|
| `WIFI_SSID`、`WIFI_PASSWORD` | 板子能连接的 2.4 GHz Wi-Fi |
| `TURN_URL` | 完整地址，例如 `http://192.168.1.50:8080/api/turn`。把示例 IP 换成服务器局域网 IP；板子上的 `127.0.0.1` 指板子自身 |
| `DEVICE_TOKEN` | 默认玩偶使用服务端 `.env` 的同名值；额外玩偶使用后台绑定时生成的专属令牌。轮换后需更新板子 |
| `ROOT_CA` | HTTPS 模式填签发该服务证书所用的受信根 CA 的 PEM，并保留换行。可信局域网 HTTP 调试可留空 |
| `MIC_*`、`AMP_*`、`TALK_BUTTON` | 默认值与第 1 节接线一致，改变接线时同步修改 |

Arduino IDE 安装 Espressif 的 **esp32 3.3.7**，打开 `firmware/voice_doll/voice_doll.ino`，选择 **ESP32S3 Dev Module**、**8 MB Flash**、**Partition Scheme: 8M with spiffs**、**OPI PSRAM**。通过 USB-to-UART 口上传，串口监视器设为 **115200**。使用 Arduino CLI 的完整安装、编译、选串口和刷写命令见[固件指南](firmware/README.md)。

板子联网后，先松开按钮，再按住说一句话，松开等待回复。一次录音 0.25–8 秒，回复最长 30 秒。串口显示 `Playback complete` 且喇叭能播出相关答复，即完成板端验收。改后台音色或人格后再按一次，确认设备无需重新烧录。

## 6. 端口与云主机部署

| 方向 | 端口 | 用途 |
|---|---|---|
| 局域网板子、管理浏览器 → 服务 | TCP 8080（可改） | 同一端口接收语音、NFC 事件和技能查询，并提供 `/admin` 与 `/healthz`。仅限可信来源 |
| 外网板子 → 反向代理 | TCP 443 | HTTPS 设备入口。下方配置公开三个经设备令牌认证的接口 |
| 公网 → Caddy | TCP 80 | 使用下方自动 HTTPS 配置时，用于证书验证及 HTTP 跳转 |
| 服务 → 百炼、MiniMax 或另选的 LLM | 出站 TCP 443 | 三段云调用。数据库是本地 SQLite 文件，无数据库监听端口；本版协议也无需 MQTT |
| 板子及服务器 → DNS；HTTPS 模式板子 → NTP | DNS 通常 UDP/TCP 53，NTP 出站 UDP 123 | 解析域名与校时，供固件验证服务证书 |

云主机上使用普通用户运行 `python3 server/app.py serve`，默认只监听 `127.0.0.1:8080`。域名的 DNS 指向该主机，在防火墙与安全组开放代理所需的 80/443。管理员可从自己电脑建立 `ssh -L 18080:127.0.0.1:8080 用户名@主机`，打开 `http://127.0.0.1:18080/admin`。这个示例的 SSH 端口沿用主机已有设置；后台通过隧道访问，不对公众提供登录页。

若已安装 Caddy，将以下站点块加入 Caddyfile，把域名改成自己的，并加载配置。将固件的 `TURN_URL` 改为该域名下的 HTTPS 地址，配置对应根 CA。若另行采用 HTTPS 提供后台访问，请将 `ADMIN_COOKIE_SECURE=1` 写入 `.env` 并重启服务。[Caddy 自动 HTTPS](https://caddyserver.com/docs/automatic-https) · [反向代理](https://caddyserver.com/docs/caddyfile/directives/reverse_proxy)

```caddyfile
doll.example.com {
    @device path /api/turn /api/nfc-memory /api/skills/light
    handle @device {
        reverse_proxy 127.0.0.1:8080
    }
    handle {
        respond 404
    }
}
```

需要 Linux 开机自动启动时，可把下面内容保存为 `~/.config/systemd/user/soa-voice-doll.service`。将两处路径改成实际绝对路径，把 `/usr/bin/python3` 换成通过版本检查的解释器；在该服务用户下完成初始化和建号。

```ini
[Unit]
Description=SOA voice doll

[Service]
WorkingDirectory=/opt/soa-voice-doll
ExecStart=/usr/bin/python3 /opt/soa-voice-doll/server/app.py serve
Restart=on-failure
UMask=0077

[Install]
WantedBy=default.target
```

运行 `systemctl --user daemon-reload` 和 `systemctl --user enable --now soa-voice-doll`。若需在退出登录后继续运行，主机管理员可为该用户启用 linger。修改环境后执行 `systemctl --user restart soa-voice-doll`。

## 7. 接口与排错

设备向 `POST /api/turn` 发送 `Authorization: Bearer <DEVICE_TOKEN>`、`Content-Type: audio/wav` 和准确的 `Content-Length`，请求体为 RIFF/WAV PCM16 小端、16 kHz、单声道，最多 8 秒。成功返回 HTTP 200、`Content-Type: audio/pcm`、字节数及同规格的**无 WAV 文件头** PCM，板子可直接送 I²S。ESP32 仅向自己的服务器发起连接。

| 现象 | 检查 |
|---|---|
| 401 或 400 / 413 / 415 | 先核对设备令牌，后面三种状态分别检查 WAV 内容与请求头、时长或字节数、Content-Type |
| 409 `profile_changed` | 实体或模板在语音处理期间发生变更，重新按键即可使用新配置 |
| 422 或 429 | 422 表示没有可识别的人声；检查麦克风的 L/R、供电、接线和录音。429 表示设备接口正在处理上一轮，请待其结束 |
| 503 `check_server_config` | 核对三个云 Key、当前 LLM 根地址与允许列表，修改环境后重启 |
| 502 `asr_failed` / `llm_failed` / `tts_failed` | 按阶段核对对应账号的地域、模型权限、余额、音色和网络出口；先用电脑验收工具复现 |
| 板子超时、TLS 失败，或有回复却没声音 | 查服务器 IP、Wi-Fi 隔离、防火墙、域名与根 CA、NTP；电脑已能获得可播放的回复时，再查 MAX98357A 的供电、使能和喇叭接线 |

### 交给 AI 部署

可以直接把下面的任务交给能访问目标主机的 AI。把真实令牌和密码填进目标主机的私有文件或交互提示。

> 从此仓库部署单玩偶服务。先核对 Python 版本，执行 init 和不调用云的测试，提示我在主机上填写三个云 Key 并交互创建管理员、开发者账号。按我选择的局域网或 HTTPS 模式启动，验证 healthz、登录和角色权限，再用我提供的短录音验收三段式。根据我的板型、服务 URL 和接线生成仅保存在本机的 config.h，编译固件，等我选定串口后刷写。最后分别报告服务测试、真实云调用、固件编译、实板收音及播放的结果。
