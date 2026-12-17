# 小智控制台（Xiaozhi Console）

## 源码来源

本项目从 [firkerword/xiaozhi-zhiban](https://github.com/firkerword/xiaozhi-zhiban) 的 `panel` / `xclock-hub` 拆分而来，语音助手部分基于 [moyu929/xiaozhi-zhiban](https://github.com/moyu929/xiaozhi-zhiban) 开发版，思路参考 [78/xiaozhi-esp32](https://github.com/78/xiaozhi-esp32)。

## 功能说明

Home Assistant Add-on 仓库，安装后侧边栏提供一个统一的「小智控制台」面板，包含：

- **概览**：设备状态、电量、WiFi、当前时钟风格与风格预览，支持扫描设备、刷新状态、立即显示时钟，并提供设备本地页面快捷入口。
- **时钟**：9 款时钟风格切换、时间参数、1–100% 背光亮度滑块、低电量省电设置、MQTT 自动发现、天气/家居表盘数据。
- **微聊**：直接对接设备端 `wxbridge`（`:8095`）与原版 `/usr/lib/wechat.so`「微聊」界面，支持文字发送、AMR 语音发送、语音播放、单条删除与清空全部，消息本地保存在设备 `/mnt/udisk/wechat/original/`，不依赖云服务。
- **设备管理**：原 Panel 已重做并原生融合进控制台，按板块拆分为「设备状态 / 插件与表情包 / 语音助手 / 文件 / 日志 / 进程 / 系统与服务」，不再使用独立 iframe；支持插件仓库在线安装/更新（含凯伦像素眼表情包风格包与 18 张表情包预览）。
- **MCP 服务**（`:8095`，`/mcp`、`/sse`）：供小智语音查询天气、控制 Home Assistant、切换时钟风格和调整时钟设置。

设备端固件和源码见主仓库 [firkerword/xiaozhi-zhiban](https://github.com/firkerword/xiaozhi-zhiban)。

## 使用说明

- 打开侧边栏「小智控制台」，顶部标签切换「概览」「时钟」「微聊」「设备管理」。
- 在「概览」查看设备状态、电量、WiFi、当前风格，点击「立即显示时钟」或快捷入口操作设备。
- 在「时钟」切换时钟风格、修改时间/省电参数并保存，保存后立即写入设备 `xclock.conf`。
- 在「微聊」输入文字发送、选择 AMR 语音文件发送、播放/删除/清空消息；消息会实时同步到设备原版「微聊」界面，设备按住说话录制的语音也会出现在这里。微聊由设备端 `wxbridge` 在 `:8095` 提供，控制台通过 `/api/wechat/*` 代理访问，不依赖外部云端。
- 在「设备管理」中自动连接 `xwebd`，按板块管理设备状态、插件与表情包、语音助手/唤醒词、文件、日志、进程和系统服务；「插件与表情包」板块可直接从 GitHub 插件仓库安装/更新 `wakecfg` 与 `eyes-karen`（凯伦像素眼 1.5.0，含 60 个动画和 18 张表情包预览），并支持一键应用/恢复原厂动画；表情包包含「凯伦像素眼」与「经典 emo」2 组共 36 张预览。
- 设备本地网页 `:8090`（时钟/风格）与 `:8080`（设备控制）以及原版微聊页 `:8095` 可不依赖 Home Assistant 独立使用。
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
   - `wxbridge_port`：设备微聊桥接端口，默认 `8095`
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
| `wxbridge_port` | 设备 `wxbridge` 微聊端口，默认 `8095` |
| `auto_discover` / `scan_subnet` | 自动发现设备与扫描网段 |
| `poll_sec` | 状态轮询间隔（秒） |
| `mqtt_host` / `mqtt_port` / `mqtt_user` / `mqtt_pass` | MQTT Broker 配置 |
| `ha_weather_entity` / `ha_sensors` | 天气实体与传感器实体列表 |

## 更新记录

### 1.0.19

- 插件仓库索引与文件请求追加时间戳参数，绕过 GitHub raw CDN 缓存，确保新发布的插件/内置插件清单一刷即见。

### 1.0.18

- 「待机时钟」时间设置最下方新增 1–100% 屏幕亮度滑块，拖动即时通过设备 `xwebd /api/backlight` 调整背光并持久化。
- 「语音助手」基础设置补全：监听模式、AEC 回声消除、日志级别、开机推送、监听/会话超时、唤醒冷却、WS 心跳、息屏空闲、DNS 缓存、自定义 WS 地址、MCP 接入点、音频预缓存、音量，以及每日使用时长限制（启用/上限/延迟工具/生效星期与时间段）。
- 插件仓库补充内置插件可重新安装：电池守护、框架演示、文件管理、灯控管理、进程管理（未安装或被删除后可一键装回）；仓库索引与内置插件清单元数据同步修正。
- 灯控插件亮度设置自动开启持久化，设备重启后仍保持滑块选择的亮度。

### 1.0.17

- 凯伦像素眼插件补充「经典 emo 表情包」第二组 18 张 PNG（`stickers-emo/`），插件卡片可分别展开预览「凯伦像素眼」与「经典 emo」两组共 36 张表情包。

### 1.0.16

- 导航扁平化：取消「设备管理」二级菜单套娃，原板块全部提升为一级标签：概览 / 时钟 / 微聊 / 插件 / 助手 / 文件 / 日志 / 进程 / 系统。
- 原「设备状态」板块融合进「概览」页（设备运行状态卡片、内存/存储/助手版本、电池与 xwebd 自检明细）。

### 1.0.15

- 彻底重做设备管理：移除嵌入的旧版 Panel iframe，将原 Panel 按板块拆分并原生融合进小智控制台，前端拆分 `style.css` / `app.js` / `device.js`。
- 新板块包括：设备状态（状态/电池/自检/清理）、插件与表情包（已装插件/仓库安装/eyes 应用与恢复/18 张表情包预览）、语音助手（状态/完整基础设置/每日使用时长限制/唤醒词）、文件（浏览/上传/下载/删除）、日志、进程、系统与服务。
- 新增插件仓库代理接口：`GET /api/plugins/repo`、`GET /api/plugins/repo/asset`、`POST /api/plugins/repo/install`，支持 `xwplug` 与 `eyes_style` 插件远程下载、上传到设备并安装；修复此前插件安装列表只扫描本地构建目录、在加载项中看不到「凯伦风像素眼」表情包的问题。
- 新增 eyes 风格代理接口：`GET /api/plugin/eyes/status`、`POST /api/plugin/eyes/apply`、`POST /api/plugin/eyes/reset`。

### 1.0.14

- 统一控制界面：顶部标签整合「概览 / 时钟 / 微聊 / 设备管理」，全新深色卡片风格，设备状态、时钟风格与设置、微聊和 Panel 同页管理；Panel 使用 iframe 按需加载，不再与时钟卡片上下堆叠。
- 移除旧「家庭聊天」（`chat.html`、`chat_store.py`、`/api/chat/*`、`/chat`、家庭留言入口）。
- 新增设备本地微聊代理 `/api/wechat/*` 到设备端 `wxbridge`（`:8095`）：消息列表、文字/AMR 语音发送、文件播放、单条删除、清空全部；支持独立于 Home Assistant 使用。
- 新增配置项 `wxbridge_port`（默认 `8095`）；设备状态信息增加微聊桥接地址。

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
