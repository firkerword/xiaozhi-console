# 小智控制台（Xiaozhi Console）

Home Assistant Add-on 仓库：**小智控制台（待机时钟 + Panel 二合一）**。

侧边栏只有一个「小智控制台」面板，顶部两个标签切换：

- **待机时钟**：设备状态监控、9 款时钟风格切换、时间参数设置（`IDLE_SEC` / `CLOCK_SEC` / `VOICE_END_SEC` / `HOME_LONGPRESS_MS`）、低电量省电设置（阈值/背光/显示时长）、家庭留言（文字发送到设备全屏显示）、MQTT 自动发现、天气/家居表盘数据。
- **控制面板 Panel**：无线连接设备 `xwebd`（默认 `:8080`），提供设备状态、配置、文件、日志、进程、插件、固件/助手热更新等管理功能。
- **MCP 服务**（默认 `:8095`，`/mcp`、`/sse`）：供小智语音助手查询天气、控制 HA 设备、切换待机时钟风格和调整时钟设置。

> 设备端固件（`sair` / `xwebd` / `xclock`）与编译源码位于主仓库：[xiaozhi-zhiban](https://github.com/firkerword/xiaozhi-zhiban)。

## 安装

1. Home Assistant → **设置** → **加载项** → **加载项商店**
2. 右上角 **⋮** → **仓库** → 添加：
   `https://github.com/firkerword/xiaozhi-console`
3. 在商店中找到 **「小智控制台（待机时钟 + Panel）」**，安装并启动。
4. 安装后侧边栏会出现「小智控制台」入口；如未出现，刷新页面或重启 Home Assistant。

## 配置项

| 配置项 | 说明 |
|------|------|
| `xclock_url` | 设备待机时钟 Web 地址，默认 `http://192.168.1.143:8090` |
| `device_host` | 设备 IP 地址（用于连接设备 `xwebd`） |
| `xwebd_port` | 设备 xwebd 端口，默认 `8080` |
| `auto_discover` / `scan_subnet` | 自动发现设备与扫描网段 |
| `poll_sec` | 状态轮询间隔（秒） |
| `mqtt_host` / `mqtt_port` / `mqtt_user` / `mqtt_pass` | MQTT Broker 配置，用于自动发现 |
| `ha_weather_entity` / `ha_sensors` | 天气实体与传感器实体列表 |

## 网络端口

- `8091/tcp`：加载项 Ingress 面板（HA 侧边栏访问）
- `8095/tcp`：MCP 服务端口

## 日志

可在 Home Assistant 加载项页面查看「小智控制台」日志。若遇到问题，请附上加载项日志与设备型号信息反馈。
