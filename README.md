# FiberHome-LG6851F-SMS-Forward

烽火（FiberHome）LG6851F 光猫短信转发工具：监听光猫收到的新短信，自动转发到自建 Webhook 服务，并可选通过邮件推送。

适用于希望将光猫收到的验证码等短信自动同步到手机 / 消息推送服务（如 Bark、Server酱、自建机器人等）的场景。

## 功能特性

- 🔔 **实时转发**：通过 OpenWrt `ubus` 事件流监听 `cpe_new_sms_notify` 通知，收到新短信立即拉取并转发
- 🔐 **自动登录**：自动处理光猫 Web 管理接口的 RSA 加密登录与 AES-128-CBC 通讯加密
- 📦 **轻量依赖**：光猫端核心脚本仅依赖 `curl`、`openssl`、`lua`、`hexdump`（`jsonfilter` 可选，缺失时自动降级为 sed 解析）
- 📧 **邮件推送**：附带的 Webhook 接收端（Flask 服务）收到短信后自动通过 SMTP 发送邮件
- ⚙️ **灵活配置**：光猫端参数通过环境变量注入，Webhook 接收端通过 `config.json` 配置，均无需修改脚本本体
- 🚀 **开机自启**：附带 OpenWrt init 服务脚本，断电重启后自动恢复监听

## 工作原理

```
LG6851F 光猫收到新短信
        │
        ▼
ubus 事件流 → cpe_new_sms_notify（由 monitor.sh 监听）
        │
        ▼
sms.sh（登录光猫 → 请求 get_sms_data）
        │
        ▼
SMS JSON → POST 到 Webhook 地址
        │
        ▼（可选）
webhook/sms_webhook_mailer.py → SMTP 邮件推送
```

1. `sms_trigger`（OpenWrt init 服务脚本）开机启动 `monitor.sh`
2. `monitor.sh` 通过 `ubus listen` 订阅系统事件，检测到 `cpe_new_sms_notify` 时调用 `sms.sh`
3. `sms.sh` 登录光猫管理接口：
   - 请求 `is_encrypt` 接口判断是否启用通讯加密
   - 加密模式下用内置 RSA 私钥解密服务器下发的 token，并依据 sessionid 派生 AES-128-CBC 密钥
   - 携带加密载荷调用 `DO_WEB_LOGIN` 完成登录
4. 登录后请求 `get_sms_data` 获取短信数据，解析后输出，并 POST 到配置的 Webhook 地址
5. （可选）`webhook/sms_webhook_mailer.py` 作为 Webhook 接收端，把收到的短信中最新的一条通过 SMTP 发送邮件

## 目录结构

```
├── sms.sh                       # 核心脚本：登录光猫并拉取短信、转发 Webhook
├── monitor.sh                   # 事件监听：ubus 订阅 cpe_new_sms_notify 并触发 sms.sh
├── sms_trigger                  # OpenWrt init 服务脚本：开机启动 monitor.sh
├── webhook/
│   ├── sms_webhook_mailer.py    # Webhook 接收端：收到短信后发送邮件（Flask）
│   └── config.json              # 接收端配置：监听地址 / SMTP / 邮件格式
└── README.md
```

## 环境依赖

### 光猫端（OpenWrt）

脚本需要在**光猫本机**（OpenWrt 系统）上运行，依赖以下命令：

- `curl`
- `openssl`
- `lua`
- `hexdump`
- `jsonfilter`（可选，OpenWrt 自带；缺失时自动使用 sed 解析）
- `ubus`（OpenWrt 系统自带，`monitor.sh` 使用）

> 烽火 LG6851F 光猫原厂 OpenWrt 系统通常已内置上述命令，可直接使用。

### Webhook 接收端（可选，可运行在任意服务器上）

- Python 3.10+
- [Flask](https://flask.palletsprojects.com/)（`pip install flask`）

## 前置条件

本工具需要以 SSH 方式登录光猫来部署脚本。如果光猫尚未解锁 SSH，请先参考恩山无线论坛的刷机教程：

- [烽火PRO LG6851F mtkflash tool 刷机解锁 SSH 和 ADB 接口](https://www.right.com.cn/forum/thread-8473603-1-1.html)

使用教程中的 mtkflash tool 刷机后即可解锁 SSH 与 ADB 接口，之后就能通过 SSH 进入光猫系统部署本工具。

## 快速开始

### 1. 部署脚本

将 `sms.sh`、`monitor.sh` 上传到光猫 `/data/sms/` 目录，并赋予执行权限：

```sh
mkdir -p /data/sms
chmod +x /data/sms/sms.sh /data/sms/monitor.sh
```

### 2. 配置并手动测试

编辑 `/data/sms/monitor.sh` 顶部的环境变量（Webhook 地址、令牌、光猫账号密码）：

```sh
export WEBHOOK="http://your-server:8000/api/sms"
export WEBHOOK_TOKEN="change-this-webhook-token"
export FH_USER="admin"
export FH_PASS="你的密码"
```

然后手动运行 `sms.sh` 测试：

```sh
FH_USER='admin' FH_PASS='你的密码' WEBHOOK='http://your-server:8000/api/sms' /data/sms/sms.sh
```

脚本会把光猫返回的短信 JSON 打印到 stdout，并同时转发到 `WEBHOOK` 指定的地址。

### 3. 配置开机自启

将 `sms_trigger` 安装为 OpenWrt 服务并启用：

```sh
cp /data/sms/sms_trigger /etc/init.d/sms_trigger
chmod +x /etc/init.d/sms_trigger
/etc/init.d/sms_trigger enable
/etc/init.d/sms_trigger start
```

服务日志写入 `/tmp/sms.log`。

### 4.（可选）部署 Webhook 邮件接收端

在任意服务器上运行接收端，把短信转发为邮件：

```sh
pip install flask
python3 webhook/sms_webhook_mailer.py -c webhook/config.json
```

编辑 `webhook/config.json`：

- `server`：监听地址（`host` / `port` / `path`）与鉴权令牌 `token`，其中 `token` 需与光猫端 `WEBHOOK_TOKEN` 保持一致
- `smtp`：SMTP 服务器信息（`host` / `port` / `security` / `username` / `password` / `from` / `to` 等）
- `mail`：邮件主题与正文模板，支持 `{sender}`、`{timestamp}`、`{content}` 占位符

## 环境变量

光猫端脚本（`sms.sh` / `monitor.sh`）支持的环境变量：

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `BASE` | `http://127.0.0.1` | 光猫管理接口地址（本机运行无需修改） |
| `COOKIE` | `/tmp/lg6851f.cookie` | Cookie 文件路径 |
| `FH_USER` | `admin` | 光猫登录用户名 |
| `FH_PASS` | `passwd` | 光猫登录密码（`SKIP_LOGIN=1` 时可不设置） |
| `SKIP_LOGIN` | `0` | 设为 `1` 跳过登录步骤（已登录/免登录场景） |
| `WEBHOOK` | 空 | 短信转发目标地址，留空则不转发 |
| `WEBHOOK_TOKEN` | 空 | 自定义令牌，会以 `X-Webhook-Token` 请求头发送，用于接收端鉴权 |

## Webhook 格式

当设置了 `WEBHOOK` 时，`sms.sh` 会向该地址发送一个 `POST` 请求：

- **Content-Type**: `application/json`
- **请求头**: `X-Webhook-Token: <WEBHOOK_TOKEN>`（如已配置）
- **请求体**: 光猫返回的原始短信 JSON，格式大致如下：

```json
{
  "data": [
    {
      "id": "1",
      "number": "10086",
      "content": "您的验证码是 123456，请勿泄露。",
      "date": "2026-08-09 16:00:00"
    }
  ]
}
```

> 具体字段以光猫固件实际返回为准，建议先手动运行脚本查看输出格式。

附带的 `webhook/sms_webhook_mailer.py` 接收端支持两种鉴权方式（任选其一）：

- 请求头 `X-Webhook-Token: <token>`
- 请求头 `Authorization: Bearer <token>`

## 注意事项

- ⚠️ 脚本内置了光猫通讯加密使用的 RSA 私钥，这是 LG6851F 固件的固定密钥，请勿外传或用于其他用途
- ⚠️ 仓库中的 `monitor.sh` 与 `webhook/config.json` 内含示例值（如 `change-this-webhook-token`、SMTP 密码），部署前请务必修改，切勿将真实凭据提交到公开仓库
- 短信数据仅保存在内存/临时文件（`umask 077`），脚本退出时自动清理加密中间文件
- 登录失败时脚本会输出错误并退出（`result=9` 表示用户名、密码或会话参数有误）
- 本项目仅用于个人学习与合法的自用场景，请勿用于任何侵犯他人隐私的用途

## License

[MIT](LICENSE)
