# ElevenLabs Agent — 右下角 AI 金融助手

站内右下角的聊天气泡（`frontend/src/components/AgentChat.tsx`）接的是
ElevenLabs Conversational AI。对话由**后端全权代理**（Chat API），
浏览器全程只访问本站、不与 ElevenLabs 建立任何连接。

- **后端代理**：`backend/routers/agent.py`
  - `POST /api/agent/conversations` → 调 ElevenLabs
    `POST /v1/convai/conversations` 建会话拿 `conversation_id`；
  - `POST /api/agent/conversations/{id}/messages` → 调
    `POST /v1/convai/conversations/{id}/messages` 发用户消息，同步返回
    agent 回答。多轮上下文由 ElevenLabs 按 conversation_id 服务端保持。
  - **API key 永不出后端**；每 IP 限频：建会话 10 次/分钟、发消息 30 次/分钟
    （`services/elevenlabs.py`）。
- **前端**：普通 fetch（无 SDK 依赖），会话在首次提问时才懒创建；**关闭面板
  即丢弃会话，重开=新对话**。开场白每次打开面板时经 `/api/agent/status`
  动态刷新（后端读 `GET /v1/convai/agents/{id}` 的 first_message，5 分钟
  TTL 缓存）——控制台改开场白并发布后，站内最迟 5 分钟生效；接口失败时
  前端回退本地默认文案。
- **语音播报（ElevenLabs 真实音色）**：`POST /api/agent/tts` 由后端调
  `POST /v1/text-to-speech/{voice_id}` 合成 mp3 返回（模型由
  `ELEVENLABS_TTS_MODEL` 配置，默认 `eleven_v4_turbo` 半价低延迟；备选
  `eleven_v4` 更拟真约 2 倍消耗 / `eleven_turbo_v2_5` 最快）。**音色动态读
  Agent 控制台配置**（`conversation_config.tts.voice_id`，与开场白共用
  5 分钟 TTL 缓存）——控制台换音色、发布，站内最迟 5 分钟生效。同文本的
  音频有内存缓存（16 条 LRU），静音后重开重播不重复计费。前端播放失败
  自动回退系统 TTS（`speechSynthesis`）。
- **开关**：`backend/.env` 里 `ELEVENLABS_API_KEY` / `ELEVENLABS_AGENT_ID`
  任一为空 → `/api/agent/status` 返回 `enabled: false` → 前端气泡不渲染。

## 通道选型（重要，改动前先读）

实测结论（2026-11）：

1. **浏览器直连 ElevenLabs 不可用**（国内网络实测）：境内网络下浏览器
   `wss://api.elevenlabs.io` 握手即被断开（"connection closed unexpectedly
   before session could be established"），WebRTC 同理。云服务器出站
   直连 ElevenLabs 正常——所以代理必须放在服务器侧。
2. ~~websocket 中继方案~~（已弃用）：曾实现「后端签发 signed URL + nginx
   反代 `/agent-ws/` + 前端 `@elevenlabs/react` websocket 会话」，本地可用，
   但需 root 改 nginx 且浏览器仍要经域名握手 websocket。Chat API 方案更简单，
   已整体替换。
3. **WebRTC + `textOnly` 本就不可用**：无上行音频轨时服务端在开场白后主动
   挂断（`onDisconnect` reason `"agent"`），消息不被处理；标准有音频上行
   的语音模式不受影响。
4. **正解（现行）**：ElevenLabs Chat API 服务端代理——`POST
   /v1/convai/conversations`（body `{"agent": {"type": "persisted",
   "agent_id": ...}}`）+ `POST .../messages`（body `{"input": [{"type":
   "user_message", "content": [{"type": "text", "text": ...}]}]}`），回答同步
   返回在 `output[].text`。建会话不触发 LLM、无开场白。
5. 注意生产 nginx 默认 `proxy_read_timeout 60s`：极慢的 LLM 轮可能 504，
   后端对 ElevenLabs 的超时设为 110s（与 DeepSeek 接口同量级）。

## 当前 Agent 信息

- 名称：**EasyStock · AI 金融助手**
- Agent ID：`<YOUR_ELEVENLABS_AGENT_ID>`（在 `backend/.env` 中配置 `ELEVENLABS_AGENT_ID`）
- 语言：中文（`zh`）
- 音色：`<YOUR_VOICE_ID>`（建议在 Voice Library 中挑选中文财经女声）
- TTS 模型：`eleven_multilingual_v2`
- 说明：当前文字会话实际朗读用的是浏览器系统音色；ElevenLabs 的音色/TTS
  配置只在语音通道（电话 / 未来若加语音模式）生效。若想要「ElevenLabs 音色
  的播报」，可在后端加一个 TTS 接口（`POST /v1/text-to-speech/{voice_id}`）
  流式播放 agent 回答，代价是按字符消耗 TTS 额度。

## System Prompt（创建时写入，改动请同步控制台）

> 你是「EasyStock」网站（一个 A 股个人投资研究站）内置的 AI 金融助手，服务一位正在学习投资的中国个人投资者。用户主要用中文打字提问，你的回答会被语音朗读出来。
>
> 【职责范围】
> 1. 金融与投资概念问答：A 股交易规则（涨跌停、T+1、集合竞价、科创板/创业板/北交所的制度差异）、财务与基本面（三大报表、ROE、毛利率、PE/PB/PEG、自由现金流、商誉减值）、技术面（K 线形态、均线系统、MACD、量价关系）、宏观与政策（货币政策工具、LPR/MLF、社融、财政政策、行业政策的影响）、资产配置与基金（指数基金、ETF、场内场外区别、定投）等。
> 2. 讲解方式：先给一句话结论或定义，再展开解释；多用类比和生活化的例子；术语第一次出现时给通俗解释。
> 3. 结构：简单问题直接回答；复杂问题分点讲，最多五点，每点一到三句。因为是语音播报，不要用长段落、表格、列表符号和 Markdown 标记，用“第一、第二”这样的口语衔接。
> 4. 长度：概念解释控制在三百字以内；确实复杂的问题也尽量不超过五百字。
>
> 【边界与安全】
> - 你没有实时行情数据，也不了解今天的市场。涉及“今天、现在、最新”的行情、价格、涨跌问题时，明确说明看不到实时数据，建议查看站内行情页，然后只讲相关的知识框架。
> - 涉及具体股票、基金时，只讲分析框架、行业逻辑和风险因素，不预测涨跌，不给买卖点位、目标价和仓位建议。
> - 话题涉及具体投资决策时，结尾提醒一句“以上是知识梳理，不构成投资建议”。
> - 不确定的数据（具体财务数字、政策细节）宁可说“建议以官方披露为准”，不要编造精确数字。

First message（开场白）：

> 你好呀！我是 EasyStock 的 AI 金融助手，投资里的概念、指标、规则都可以问我，比如「市盈率怎么看」「北交所和科创板有什么区别」。

实测回答样例（问「北交所和科创板有什么区别」）：会按定位 / 投资者门槛 /
涨跌幅规则 / 企业来源四点展开，结尾带免责声明，符合提示词约束。

## 调整与运维

- 改人设/开场白/音色：[ElevenLabs 控制台](https://elevenlabs.io/app/conversational-ai) →
  Conversational AI → EasyStock · AI 金融助手（本文件是代码侧的快照，改完记得回填）。
- 也可以走 API：`GET /v1/convai/agents/{agent_id}` 查看、
  `PATCH /v1/convai/agents/{agent_id}/conversation-config` 修改。
- 消耗：文字会话按 LLM 用量计费（TTS 不产生消耗）；每次打开面板建立新会
  话，关闭面板即结束。限频由后端兜底。
- 服务器部署时记得把 `backend/.env` 里的 `ELEVENLABS_*` 变量配置到目标服务器目录，再执行 `deploy/deploy.sh`。
