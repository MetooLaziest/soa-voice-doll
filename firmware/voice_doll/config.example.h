#pragma once

// 复制为 config.h，修改后重新编译、刷机。config.h 已加入 Git 忽略规则。
constexpr char WIFI_SSID[] = "";
constexpr char WIFI_PASSWORD[] = "";
// 用服务器的局域网 IP 或 HTTPS 域名，保留完整路径。HTTP 仅用于可信局域网调试。
constexpr char TURN_URL[] = "http://192.168.1.50:8080/api/turn";
constexpr char DEVICE_TOKEN[] = "";  // 默认实体取自服务端 .env，额外实体取自后台绑定结果
// HTTPS 请将签发服务器证书的根 CA（PEM）放在括号内，保留换行。
constexpr char ROOT_CA[] = R"PEM()PEM";

// 接线表中的 GPIO 编号，按键通过内部上拉，按下接地。
constexpr int MIC_BCLK = 4;
constexpr int MIC_WS = 5;
constexpr int MIC_DATA = 6;
constexpr int TALK_BUTTON = 7;
constexpr int AMP_BCLK = 15;
constexpr int AMP_WS = 16;
constexpr int AMP_DATA = 17;
