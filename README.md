# 小智控制台（Xiaozhi Console）

Home Assistant 加载项，在侧边栏提供统一的「小智控制台」，用于管理智伴 1X 设备。

设备端源码与固件见主仓库 [firkerword/xiaozhi-zhiban](https://github.com/firkerword/xiaozhi-zhiban)。

## 功能

一级标签直接切换，无二级菜单：

- **概览**：设备状态、电量、WiFi、当前时钟风格、设备运行状态与电池详情。
- **时钟**：9 款风格切换、时间/省电参数、亮度滑块、省电模式亮度。
- **微聊**：对接设备 `wxbridge`（`:8095`），原版微聊界面，支持文字/AMR 语音收发与删除。
- **插件**：已装插件设置（灯控、唤醒词、电池、眼睛风格、演示测试、进入文件/进程），插件仓库在线安装/更新（凯伦像素眼、经典 emo 表情包、内置插件）。
- **助手**：语音助手状态与完整参数、每日使用时长限制、唤醒词设置。
- **文件 / 日志 / 进程 / 系统**：文件管理，日志查看，进程启动/停止/重启，系统服务开关与维护。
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

## 注意事项

- 需要设备运行 `xwebd`（`:8080`）和 `xclock`（`:8090`），并与 Home Assistant 在同一局域网。
- 设备接口为 HTTP 明文，建议仅在可信内网使用。
- 升级加载项后重启加载项并强刷浏览器即可看到最新界面。
