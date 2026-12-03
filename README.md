# EasyStock

[![LINUX DO](https://img.shields.io/badge/Community-LINUX%20DO-141314?style=flat-square&logo=linux&logoColor=white)](https://linux.do)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue?style=flat-square)](LICENSE)

面向 A 股个人投资者的轻量级行情分析、实时持仓看板与盘中交流系统。前后端分离架构，开箱支持深浅双主题、A 股「涨红跌绿」视觉语义与桌面/移动端响应式布局。

> **开源说明**：本仓库为 EasyStock 当前可用版本的开源快照（遵循 [MIT License](LICENSE) 开放全部源码），欢迎自行部署、学习或 Fork 后二次开发。作者后续仍以自用迭代与个人部署为主，本仓库不承诺持续同步更新或处理 Issue / PR。

## 核心功能

- **全站置顶大盘条 & 我的持仓**：全局顶部实时追踪上证指数、深证成指、创业板指与科创 50；个人持仓页支持 A 股、场内 ETF 与场外基金录入，交易时段自动刷新市值、今日盈亏、T+1 可卖股数、交易流水摊薄成本与一键隐私遮罩（快捷键 `H`）。
- **综合个股 / ETF 研究**：聚合多源实时快照、前复权 K 线与 MA 指标、资金流向、所属板块、财务三表、估值（PE/PB/PEG）、研报、龙虎榜、互动易与公告，并支持接入兼容 OpenAI 协议的大模型（如 DeepSeek）生成 AI 综合点评。
- **实时快讯与持仓命中**：聚合多渠道财经快讯，支持按数据源筛选、要闻/仅看持仓自选命中过滤、关键词搜索，以及右侧固定要闻速览与 AI 摘要。
- **板块龙头与行业知识库**：板块涨跌幅监测、产业链图谱与主题知识沉淀。
- **盘中实时聊天室 & 动态弹幕**：仅限登录用户访问，支持 WebSocket 实时推送与 HTTP 轮询自动降级、观点标签（看多/看空）、顶条滚动轨道 / 顶部双轨飘屏弹幕与 6 位代码点击直达个股抽屉。
- **多渠道无密码登录与账号合并**：支持 **手机短信验证码（阿里云 PNS）**、**邮箱验证码（163 / QQ / Gmail SMTP）** 与 **[LINUX DO Connect](https://connect.linux.do) OAuth2** 一键登录；支持在个人设置中绑定多种方式，若目标渠道曾独立登录，系统会在同一事务内自动合并双方持仓、流水、自选分组与管理员权限为同一账号。
- **管理后台（`/admin`）**：独立密码或管理员账号登录，支持查看用户活跃时长、持仓/自选统计、AI 请求与 Token 审计日志，以及在线配置大模型与系统提示词。

## 界面预览

> 注：以下展示截图均基于本地示例账号与示范蓝筹持仓生成。

### 1. 多渠道登录（手机 / 邮箱验证码 + Linux.do 一键登录）
![登录界面](docs/screenshots/01-login.png)

### 2. 全站置顶大盘条 & 我的持仓（7:5 非对称概览）
![我的持仓](docs/screenshots/02-portfolio.png)

### 3. 盘中实时聊天室 & 顶条动态弹幕
![聊天室与弹幕](docs/screenshots/03-chat-danmaku.png)

### 4. 个股 / ETF 综合研究（分时与前复权日K）
![个股综合分析](docs/screenshots/04-stock-detail.png)

### 5. 多源实时快讯 & 持仓自选智能命中
![实时快讯](docs/screenshots/05-news.png)

### 6. 板块龙头监测（浅色主题）
![板块龙头浅色主题](docs/screenshots/06-leaders-light.png)

## 技术栈

- **后端**：Python 3.9+ / FastAPI / Uvicorn / SQLite / `mootdx` / `httpx` / `pandas` / `stockstats`
- **前端**：React 19 / TypeScript / Vite / Tailwind CSS v4 / ECharts / Motion / Phosphor Icons

## 快速启动（本地开发）

### 1. 启动后端

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env
# 本地联调建议先保持 OTP_DEV_ALLOW=1，发送验证码时会在响应返回 dev_code，无需立即配置短信或 SMTP
uvicorn main:app --reload --host 0.0.0.0 --port 8000
```

### 2. 启动前端

```bash
cd frontend
npm install
npm run dev
```

浏览器访问 `http://localhost:5173` 即可使用（Vite 开发服务器会自动将 `/api` 与 WebSocket 代理到 `:8000`）。

## 环境变量说明（`backend/.env`）

| 变量名 | 说明 | 默认值 / 备注 |
| :--- | :--- | :--- |
| `APP_BASE_URL` | 站点外网根地址（OAuth 回调地址基准） | `http://localhost:8000` |
| `CORS_ORIGINS` | 允许的跨域来源（逗号分隔） | `*`（生产建议收紧为你的域名） |
| `PASSWORD_LOGIN_ENABLED` | 是否开放传统账号密码登录/注册（`0` 为关闭） | `1` |
| `OTP_DEV_ALLOW` | 开发模式调试验证码开关（`1` 时直接返回 `dev_code`） | 空（生产务必关闭或留空） |
| `DEEPSEEK_API_KEY` / `BASE_URL` / `MODEL` | AI 分析与快讯摘要模型配置（可在 `/admin` 动态覆盖） | DeepSeek / OpenAI 兼容协议 |
| `ALIYUN_PNS_KEY_ID` / `SECRET` / `SIGN_NAME` | 阿里云号码认证短信服务配置 | 留空且关闭 `OTP_DEV_ALLOW` 则不启用短信 |
| `SMTP_USER` / `SMTP_PASSWORD` | 邮箱验证码发信配置（自动识别 163/QQ/Gmail SMTP） | 留空且关闭 `OTP_DEV_ALLOW` 则不启用邮箱 |
| `LINUXDO_CLIENT_ID` / `CLIENT_SECRET` | Linux.do Connect OAuth2 凭据 | 回调填 `${APP_BASE_URL}/api/auth/linuxdo/callback` |
| `LINUXDO_API_BASE` / `LINUXDO_PROXY` | Linux.do 接口中转域名或服务端 HTTP/HTTPS 代理 | 当服务器直连 `connect.linux.do` 受限时使用 |
| `ADMIN_PASSWORD` | `/admin` 独立管理员密码 | 留空禁用 |

更多可选开关（Bark 推送、ElevenLabs AI 助手等）见 [backend/.env.example](backend/.env.example) 与 [docs/elevenlabs-agent-prompt.md](docs/elevenlabs-agent-prompt.md)。

## 生产部署参考

项目提供了同源托管入口 [backend/prod_app.py](backend/prod_app.py) 与自动化脚本：

1. 在目标主机准备 `backend/.venv` 与 `backend/.env`（生产环境请将 `OTP_DEV_ALLOW` 置空或移除，并将 `APP_BASE_URL` 设为你的 HTTPS 域名）。
2. 本地构建前端并通过 `deploy/deploy.sh` 发布：

```bash
DEPLOY_HOST=your-ssh-host DEPLOY_DIR=easystock bash deploy/deploy.sh
```

3. Nginx 反向代理与 WebSocket（`/api/ws/`）配置模板见 [deploy/nginx-easystock.conf](deploy/nginx-easystock.conf) 与 [deploy/setup-easystock-nginx.sh](deploy/setup-easystock-nginx.sh)。

## 运行测试与构建

```bash
# 后端测试
backend/.venv/bin/pytest backend/tests/test_auth_routes.py backend/tests/test_auth_channels.py backend/tests/test_admin.py -q

# 前端代码检查与构建
cd frontend && npm run lint && npm run build
```

## 社区与致谢

- 感谢 [LINUX DO](https://linux.do) 社区提供的开放交流氛围与 OAuth2 登录接入支持（真诚、友善、团结、专业，欢迎前往 [https://linux.do](https://linux.do) 交流分享）。

## 免责声明

本项目行情与资讯数据均来源于公开网络接口，所有图表、量化规则及 AI 分析内容仅供个人学习、技术研究与信息整理参考，不构成任何投资建议。

## License

[MIT](LICENSE)
