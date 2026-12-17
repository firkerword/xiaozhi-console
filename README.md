# 小智控制台（Xiaozhi Console）

## 源码来源

本项目从 [firkerword/xiaozhi-zhiban](https://github.com/firkerword/xiaozhi-zhiban) 的 `panel` / `xclock-hub` 拆分而来，语音助手部分基于 [moyu929/xiaozhi-zhiban](https://github.com/moyu929/xiaozhi-zhiban) 开发版，思路参考 [78/xiaozhi-esp32](https://github.com/78/xiaozhi-esp32)。

## 功能说明

Home Assistant Add-on 仓库，安装后侧边栏提供一个「小智控制台」面板，包含：

- **待机时钟**：设备状态、9 款时钟风格切换、时间参数、低电量省电设置、家庭留言、MQTT 自动发现、天气/家居表盘数据。
- **家庭聊天**：侧边栏面板新增微信风格聊天页，支持文字消息、按住录制语音、播放语音和历史记录分页；聊天记录与语音文件统一保存在 HAOS 加载项 `/data/chat/`（SQLite + 音频文件），设备端后续只需轻量拉取，不占设备存储。
- **控制面板 Panel**：无线连接设备 `xwebd`，管理状态、配置、文件、日志、进程、插件及升级等。
- **MCP 服务**（`:8095`，`/mcp`、`/sse`）：供小智语音查询天气、控制 Home Assistant、切换时钟风格和调整时钟设置；同一端口还提供设备端家庭聊天 API（`/api/chat/*`）。

设备端固件和源码见主仓库 [firkerword/xiaozhi-zhiban](https://github.com/firkerword/xiaozhi-zhiban)。

## 使用说明

- 打开侧边栏「小智控制台」，顶部切换「待机时钟」和「控制面板」；点击「家庭聊天」进入聊天页。
- 在「待机时钟」中查看设备状态、切换时钟风格、修改时间/省电参数、发送家庭留言。
- 在「家庭聊天」中选择发送者身份，发送文字或按住「按住说话」录制语音；消息和语音保存在 HAOS，手机浏览器可直接播放。
- 设备端聊天 UI 接入 `http://<HA地址>:8095/api/chat/*`：`GET /api/chat/messages`、`GET /api/chat/poll`、`POST /api/chat/messages`、`POST /api/chat/voice`、`GET /api/chat/audio/<id>`、`POST /api/chat/read`。
- 在「控制面板」中填写设备地址后连接 `xwebd`，管理设备文件、配置、日志和插件。
- 设备已配置语音唤醒词「智伴智伴」「小智小智」「你好小智」，唤醒后可直接语音对话；语音相关功能由设备端 `sair` 提供。
- MCP 地址为 `http://<加载项地址>:8095/mcp`，可供支持 MCP 的客户端调用。

## 已知问题

- 需要设备端运行 `xwebd` 和 `xclock` 并处于同一局域网。
- 自动发现依赖广播/网段扫描，复杂网络环境建议手动填写设备地址。
- MQTT 自动发现和天气/传感器数据需要正确配置 MQTT Broker 与 Home Assistant 实体。
- 设备 `xwebd` 使用 HTTP 明文接口，建议仅在可信内网使用。
- Home Assistant 版本差异可能导致面板或加载项日志格式略有不同。

## 安装方法

1. 确认设备端已安装并运行 `xwebd` 和 `xclock`（主仓库根目录可运行 `python install.py` 一键安装设备端），设备与 Home Assistant 在同一局域网。
2. Home Assistant → **设置** → **加载项** → **加载项商店**。
3. 右上角 **⋮** → **仓库**，添加仓库地址：
   `https://github.com/firkerword/xiaozhi-console`
4. 在加载项商店中找到「小智控制台（待机时钟 + Panel）」，点击安装并启动。
5. 打开加载项「配置」页，填写设备信息：
   - `xclock_url`：设备待机时钟地址，例如 `http://<设备IP>:8090`
   - `device_host`：设备局域网 IP
   - `xwebd_port`：设备 `xwebd` 端口，默认 `8080`
   - `poll_sec`：状态轮询间隔（秒）
   - 需要 MQTT 自动发现时填写 `mqtt_host`/`mqtt_port`/`mqtt_user`/`mqtt_pass`
   - 需要天气/传感器数据时填写 `ha_weather_entity` 与 `ha_sensors`
6. 保存配置并重启加载项；如启用 MQTT，确保 Home Assistant 的 MQTT 集成已配置。
7. 打开 Home Assistant 侧边栏「小智控制台」；如果侧边栏没有入口，刷新页面或重启 Home Assistant。
8. MCP 客户端可连接 `http://<加载项地址>:8095/mcp`（或 `/sse`）。

## 配置项

| 配置项 | 说明 |
|------|------|
| `xclock_url` | 设备待机时钟 Web 地址 |
| `device_host` | 设备 IP 地址（用于连接 `xwebd`） |
| `xwebd_port` | 设备 `xwebd` 端口，默认 `8080` |
| `auto_discover` / `scan_subnet` | 自动发现设备与扫描网段 |
| `poll_sec` | 状态轮询间隔（秒） |
| `mqtt_host` / `mqtt_port` / `mqtt_user` / `mqtt_pass` | MQTT Broker 配置 |
| `ha_weather_entity` / `ha_sensors` | 天气实体与传感器实体列表 |

## 更新记录

### 1.0.13

- Panel 顶部 GitHub 链接改为 `firkerword/xiaozhi-console`，移除 Gitee 链接。
- Panel 电池电量改为按电压+电流内阻补偿估算（1S 锂电 OCV 曲线），修正原厂 `capacity` 跳变导致电量不准；保留电压/电流/预计充放电时间等详情。
- Panel 插件管理补充 `wakecfg`（唤醒词设置）与 `eyes`（凯伦像素眼）中文名称和介绍；插件安装本地列表也增加中文元数据回退。
- Panel「语音助手管理」融合唤醒词设置（主唤醒词/阈值、自定义唤醒词/阈值），与助手参数统一保存；后端新增 `/api/plugin/wakecfg/config` GET/POST 代理，保存唤醒词后提示重启设备生效。
- 同步更新内置插件元数据与版本号。

### 1.0.12

- 修复家庭聊天页面在 Home Assistant Ingress 路径下 API 基础路径解析错误（页面显示 `404: Not Found` / JSON 解析失败）。

### 1.0.11

- 新增家庭聊天后端：SQLite 消息记录（`/data/chat/chat.db`）+ 语音文件（`/data/chat/audio/`），支持文字/语音消息、长轮询、已读状态和分页历史，数据随 HA 备份保留。
- 新增 `:8091/chat` 微信风格聊天页面：发送者身份选择、文字发送、按住录制语音（MediaRecorder）、语音点击播放、加载更早消息；MCP 端口 `:8095` 同时提供设备端聊天 API。
- 首页增加「家庭聊天」入口按钮；聊天数据不写入设备 `/var/upgrade`。

### 1.0.10

- 增加低电量省电参数设置（阈值、背光、显示时长）。
- 完善家庭留言桥接与单页布局，隐藏 Panel 内重复的时钟风格卡片。

### 1.0.9

- 合并待机时钟与控制面板为单页，进阶参数默认展开。
- 监听超时默认值调整为 30 秒。
- 增加家庭留言发送接口与状态同步。

### 1.0.8

- 拆分独立仓库并整理 Home Assistant 加载项配置。
- 待机时钟与 Panel 二合一加载项、Ingress 面板、设备局域网自动发现/扫描、MQTT 自动发现与状态桥接、安装 `paho-mqtt` 依赖、MCP 服务（`:8095`）。
