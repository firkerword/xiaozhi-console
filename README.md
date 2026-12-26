# 小智控制台（Xiaozhi Console）

Home Assistant 加载项，在侧边栏提供统一的「小智控制台」，用于管理智伴 1X 设备。

设备端源码与固件见主仓库 [firkerword/xiaozhi-zhiban](https://github.com/firkerword/xiaozhi-zhiban)。

## 功能

一级标签直接切换，无二级菜单：

- **概览**：设备状态、电量、WiFi、当前时钟风格、电量趋势图（服务端 24 小时记录）、HA 服务器中枢状态（MCP、局域网微聊、轮询/预览缓存、HA/MQTT 桥接）与设备运行状态/电池详情。
- **HA 服务端职责**：后台轮询并缓存设备状态（样式 120 秒缓存、预览图服务端缓存、MQTT 状态变化才推送、HA 仪表盘数据变化才下发），记录电池历史，提供 MCP 服务（`:8095`）、局域网微聊中心与 HA 天气/传感器桥接，尽量把轮询与数据服务放在 HA 侧，减少智伴设备负担。
- **时钟**：10 款风格切换（含动态电子鱼缸）、时间/省电参数、亮度滑块、省电模式亮度。
- **歌曲**：HA 侧保存歌曲库（`/data/xiaozhi_music/`），上传后自动用 ffmpeg 转为设备友好的 16kHz 单声道 32kbps MP3；设备语音说“唱首歌/唱XX”时通过设备 MCP 工具 `self.sing_song` 从 HA 按需下载当前一首并用原生播放器播放，`self.song_list` 查歌单，`self.stop_song` 停止。设备不存整库、解码压力低；没有 HAOS 的用户可把 MP3 放到设备 `/var/upgrade/music/` 目录，本地兼容模式同样可用。歌曲页另提供 **在线歌源 · 觅音** 折叠设置：支持两种后端——**qwex888/miyin**（填网页直连地址如 `http://192.168.1.88:18980`，口令填觅音网页访问口令，未设可留空，通过 `/api/search` + `/api/preview` 取播放入口）与 **MiyinMusic/poouo**（填 `http://192.168.1.88:3000` 与 `myk_` 设备令牌，走 `/api/v1`）。飞牛 `/app/miyin` 网关入口需要浏览器登录态，HA 后台调用会被拦截，建议 qwex 使用 Docker 版并映射 18980 端口。配置后，本地歌库未命中时自动调觅音设备 API 搜索并解析洛雪音源播放直链，服务端下载并转码缓存，设备端链路保持不变（令牌保存在 `/data/xiaozhi_miyin.json`，接口只返回打码结果）。HA 侧设备接口（`:8095`）：`/music/list.txt`、`/music/list`、`/music/resolve?q=`、`/music/file/<id>.mp3`。
- **微聊**：对接设备 `wxbridge`（`:8095`），原版微聊界面，支持文字/AMR 语音收发与删除。
- **插件**：已装插件设置（灯控、闹钟提醒、唤醒词、电池、收音机、原厂动画/凯伦像素眼切换、进入文件/进程），支持停用/启用和卸载，插件仓库在线安装/更新；闹钟提醒支持网页新增/编辑/删除/启停闹钟、倒计时、定时提醒、日程提醒、节日提醒；插件介绍默认折叠，卸载插件后对应文件/进程入口自动隐藏。
- **助手**：语音助手状态与完整参数、实时对话（语音识别/回复）、小智激活码/连接信息与绑定指引、每日使用时长限制（星期快捷选择与最多 4 段可视化时段）、唤醒词设置。
- **文件 / 日志 / 进程 / 系统**：文件管理；日志页支持日志级别切换、允许下载开关与日志下载；进程启动/停止/重启；系统页支持 **系统更新**（由 HA 服务端检测并下载/上传 xwebd、sair、xclock，支持单项更新、更新全部、GitHub 线路与网络检测）、系统修复、服务开关与设备维护。
- **主题**：右上角支持亮色 / 暗色主题切换，选择保存在浏览器。
- **MCP 服务**：`:8095` 提供 `/mcp`、`/sse`。

设备本地网页 `:8090`、`:8080`、`:8095` 可不依赖 Home Assistant 独立使用。

## 安装

1. Home Assistant → 设置 → 加载项 → 加载项商店 → 右上角「⋮」→ 仓库。
2. 添加 `https://github.com/firkerword/xiaozhi-console`。
3. 安装并启动「小智控制台」，按需填写设备 IP 与 MQTT 配置。
4. 打开侧边栏「小智控制台」。

## 配置

| 配置项 | 说明 |
|---|---|
| `xclock_url` | 设备待机时钟地址，如 `http://<设备IP>:8090` |
| `device_host` | 设备局域网 IP |
| `xwebd_port` / `wxbridge_port` | 默认 `8080` / `8095` |
| `auto_discover` / `scan_subnet` | 自动发现与网段扫描 |
| `poll_sec` | 状态轮询间隔（秒） |
| `mqtt_host` / `mqtt_port` / `mqtt_user` / `mqtt_pass` | MQTT Broker（可选） |
| `ha_weather_entity` / `ha_sensors` | 天气/传感器实体（可选） |

## 小智绑定与后续配置

小智激活码、激活状态、官方会话服务显示在控制台「助手」页（概览不显示）：打开「助手」页复制激活码，到小智官方平台 `https://xiaozhi.me` 的设备绑定页面输入完成绑定；完成后在助手页点「刷新激活状态」即可。完整配置说明见主仓库 [README](https://github.com/firkerword/xiaozhi-zhiban#后续功能配置说明)。

## 注意事项

- 需要设备运行 `xwebd`（`:8080`）和 `xclock`（`:8090`），并与 Home Assistant 在同一局域网。
- 设备接口为 HTTP 明文，建议仅在可信内网使用。
- 升级加载项后重启加载项并强刷浏览器即可看到最新界面。
- 设备端组件（`sair` / `xclock` / `xwebd` / 插件）的升级、回滚与发布清单见主仓库：[`docs/UPGRADE.md`](https://github.com/firkerword/xiaozhi-zhiban/blob/main/docs/UPGRADE.md)。
