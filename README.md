# 什么值得买每日自动签到 + 榜单热评推送

通过 GitHub Actions 定时运行三件事，结果用方糖（Server酱 Turbo）或 PushPlus 推到微信（**哪个配置了就用哪个，都配则都发**）：

1. **每日签到**（`app_checkin.py`）：调用 APP 端签到接口，已实测成功，服务端幂等
2. **榜单热评筛选**（`rank_filter.py`）：从 APP 好价榜单拉取上榜商品，筛出「真实评论数 ≥ 阈值」的 Top N 推给你
3. **关注用户爆料达标提醒**（`watch_users.py`）：监控你配置的用户发布的爆料，真实评论数超阈值时**单独推一条**提醒

整套方案**不依赖海纳开放平台、不用抓包、不用装证书**。签到用一个网页登录 Cookie 驱动 APP 接口；榜单和用户监控连 Cookie 都不需要。

## 文件清单

| 文件 | 用途 | 是否上传 GitHub |
|---|---|---|
| `app_checkin.py` | APP 接口签到（含签名、状态分级、日志脱敏） | 是 |
| `rank_filter.py` | APP 榜单热评筛选 | 是 |
| `watch_users.py` | 关注用户爆料达标提醒（含去重状态） | 是 |
| `notify.py` | 统一微信推送（方糖 / PushPlus，配置哪个用哪个） | 是 |
| `.github/workflows/checkin.yml` | 定时工作流 | 是 |
| `requirements-app.txt` | 依赖（仅 `requests`） | 是 |
| `.gitignore` | 排除 `out/` 等敏感目录 | 是 |
| `get_cookie.py` / `get_cookie.bat` | 本地一键登录导出 Cookie | 否（可留本地） |
| `probe_web.py` / `requirements.txt` | 早期网页探针，已不再用于定时 | 否 |
| `out/` | 本地 Cookie、快照、报告 | **绝对不要上传** |

## 快速部署（3 步）

**1. 建仓库并上传**：新建 GitHub 仓库，只上传上表标注「是」的文件（含 `.github/workflows/checkin.yml`）。确认 `.gitignore` 生效，`out/` 和 `cookie.txt` 绝不进仓库。

**2. 配 Secrets**：仓库 → Settings → Secrets and variables → Actions → New repository secret

| Secret | 必填 | 怎么拿 |
|---|---|---|
| `SMZDM_COOKIE` | 是（签到用） | 本地双击 `get_cookie.bat` 登录后，把 `out/cookie.txt` 的**整条字符串**粘进来 |
| `SCT_SENDKEY` | 推送二选一（推荐） | 方糖 SendKey，见下方「微信推送配置」；**永久免费，不用实名** |
| `PUSHPLUS_TOKEN` | 推送二选一 | PushPlus token，见下方；需 3.9 元实名认证。可与方糖同时配置，两个都配则都发 |
| `RANK_NAMES` | 否 | 榜单中文名逗号分隔，默认 `综合榜-全部·12小时,综合榜-全部·3小时,热搜榜·12小时,热搜榜·3小时`（时段由 `slot` 控制，可选名称见下方「榜单与时段」） |
| `MIN_COMMENTS` | 否 | 真实评论数下限，默认 `5` |
| `MAX_COMMENTS` | 否 | 真实评论数上限（排除 >500 的异常高评论），默认 `500`；填 `0` 表示不设上限 |
| `TOP_N` | 否 | 最终输出条数，默认 `10` |
| `WATCH_USERS` | 否 | 关注用户 ID 或主页链接，逗号分隔；配了才启用用户爆料监控 |
| `WATCH_MIN_COMMENTS` | 否 | 关注用户评论数下限，默认 `15`（全局统一） |
| `WATCH_MAX_COMMENTS` | 否 | 关注用户评论数上限（排除 >500 的爆料），默认 `500`；未设则回退 `MAX_COMMENTS`；填 `0` 不设上限 |

> 推送渠道 **至少配一个** 才能收到微信消息；两个都配会各发一条。

**3. 手动跑一次验证**：Actions → `SMZDM Daily Check-in & Hot Rank` → `Run workflow`，确认收到微信推送后即全自动运行。

## 微信推送配置（方糖 / PushPlus 都支持，配哪个用哪个）

### 方式 A：方糖（Server酱 Turbo，推荐，永久免费）

1. 打开 https://sct.ftqq.com/ → 微信扫码关注「方糖 Connect」服务号并登录
2. 在「Key 与在线测试」页一键复制专属 **SendKey**（`SCT` 或 `sctp` 开头）
3. 顺手发一条测试消息确认微信能收到
4. 把 SendKey 填入 GitHub Secret `SCT_SENDKEY`

> 免费版**永久每天 5 条、不用实名认证、不自动扣费**；新用户另赠 7 天全功能试用（1000 条/天）。本任务每天只推 1–2 条，完全够用。

### 方式 B：PushPlus（备选，需一次性实名）

1. 打开 https://www.pushplus.plus/ → 点「登录」→ **微信扫码**（无需注册）
2. 登录后首页/个人中心复制专属 **Token**（32 位字符串），并关注 PushPlus 公众号
3. **完成实名认证**：访问 https://verify.pushplus.plus 填姓名、身份证、手机号 + 短信验证，一次性认证费 3.9 元（终身有效）。**未实名无法调用发送接口**（会报 908 类错误）
4. 把 Token 填入 GitHub Secret `PUSHPLUS_TOKEN`

> 本地验证推送：`SCT_SENDKEY=xxx python rank_filter.py` 或 `PUSHPLUS_TOKEN=xxx python rank_filter.py`（去掉 `--no-push`）。两个凭证都是专属凭据，不要泄露。

## 关注用户爆料达标提醒

在 GitHub Secret `WATCH_USERS` 里填要关注的用户，支持**纯数字 ID** 或**主页链接**，逗号分隔：

```
5658348441,https://zhiyou.smzdm.com/member/6190159000/
```

主页链接格式：打开该值友主页，地址栏 `https://zhiyou.smzdm.com/member/<用户ID>/`，把整条链接或其中数字填进来即可。

- 用户 ID 怎么找：在 smzdm 点进某值友主页 → 复制地址栏链接
- 评论数区间用 `WATCH_MIN_COMMENTS`（默认下限 `15`）和 `WATCH_MAX_COMMENTS`（默认上限 `500`，排除异常高评论爆料）控制；未配 `WATCH_MAX_COMMENTS` 时回退 `MAX_COMMENTS`
- 每个用户抓最近 `WATCH_PAGES` 页爆料（默认 2 页 × 20 条），可用 `WATCH_TOP`（单次最多 20 条）、`WATCH_PER_USER`（每人最多 5 条）控制推送量
- 达标时**单独推一条**「关注用户爆料达标」消息，不与榜单日报合并
- 已提醒过的爆料记在 `out/watch_state.json` 并通过 Actions Cache 跨运行持久化，**只提醒一次不重复轰炸**；未达标的爆料不记录，等后续评论涨过阈值仍会提醒
- 未配置 `WATCH_USERS` 时该模块自动跳过，不影响签到和榜单

本地测试：

```bash
WATCH_USERS="5658348441,6190159000" WATCH_MIN_COMMENTS=15 python watch_users.py --no-push --reset-state
```

## 定时策略

工作流用 UTC cron（北京时间 −8）：

- `0 2 * * *` = 北京 **10:00**：签到 + 榜单热评 Top N + 关注用户达标提醒
- `10 3 * * *` = 北京 **11:10**：同上（兜底，防 GitHub 定时延迟或丢调度导致当天漏跑）
- 每次**定时**运行前 0–10 分钟随机延时，降低风控与 Actions 定时拥堵影响；**手动触发不延时**
- 两个时间点跑的是同一套完整流程，不会重复打扰：签到成功同一天只推一条确认、榜单同一天只推一份（状态记在 Actions Cache 的 `out/daily_state.json`、`out/rank_state.json`）；失败告警每次都会推
- **手动触发（workflow_dispatch）会强制推送**签到与榜单，方便测试；手动触发不写入当天去重标记，不影响当天定时推送
- GitHub 的定时任务偶发延迟数小时甚至丢调度是平台特性；无论哪次运行成功，当天都能收到完整消息

签到服务端幂等，重复触发不会重复签到或误报。

## 本地运行

```bash
# 1. 装依赖（首次）
pip install -r requirements-app.txt

# 2. 拿网页 Cookie（弹出 Chrome，手动登录后自动存 out/cookie.txt）
python get_cookie.py --timeout 300

# 3. 本地测签到（读 out/cookie.txt）
python app_checkin.py

# 4. 本地测榜单（不推送，看筛选结果）
python rank_filter.py --no-push

# 5. 样例数据验证（不触网）
python rank_filter.py --mock

# 6. 本地测关注用户爆料达标（不推送）
WATCH_USERS="用户ID或主页链接,..." WATCH_MIN_COMMENTS=15 python watch_users.py --no-push
```

说明：本机 pip 若走代理报 502，用国内源并绕过代理，例如
`env -u http_proxy -u https_proxy -u HTTP_PROXY -u HTTPS_PROXY python -m pip install -r requirements-app.txt -i https://mirrors.cloud.tencent.com/pypi/simple/ --proxy ""`

## Cookie 过期怎么办

Cookie 一般在数周~数月后失效，失效时签到脚本会通过已配置的微信推送渠道发「Cookie 已失效」告警。刷新方法：

1. 本地双击 `get_cookie.bat`，重新登录一次，生成新的 `out/cookie.txt`
2. 把新内容覆盖 GitHub Secret `SMZDM_COOKIE`
3. 手动 `Run workflow` 验证

**不需要手机抓包、不需要装系统证书**——网页登录 Cookie 里的 `sess`/`smzdm_id`/`device_id` 足以驱动 APP 签到接口，已实测。

## 可选调参

不改代码，用 Secrets 覆盖即可：

- `RANK_NAMES`：默认 4 组（综合榜-全部·12小时 / 综合榜-全部·3小时 / 热搜榜·12小时 / 热搜榜·3小时）；也可用旧名称指定 19 个基础榜单——16 个「综合榜-XX」分类、热卖榜、热评榜、热搜榜
- `MIN_COMMENTS`：评论数下限，调高更严格（实测综合榜-全部 12 小时 20 条约 19 款 ≥5 条，3 小时约 8 款）
- `MAX_COMMENTS`：评论数上限，默认 `500`，过滤热搜榜动辄上万的异常高评论；填 `0` 关闭上限
- `TOP_N`：输出商品条数

### 榜单与时段（实测 `channel_info.time_group`）

时段通过请求参数 `slot` 控制，名称后缀只是别名：

| 榜单 | 可用时段 → slot | 默认 |
|---|---|---|
| 综合榜-全部（`tab_id=67, sub_tab=0`） | 1小时=2、**3小时=4**、**12小时=12**、24小时=24 | 3小时 |
| 热搜榜（`sub_tab=3`） | **3小时=3**、**12小时=12**、24小时=24 | 3小时 |
| 热评榜（`sub_tab=2`） | 3小时=3、12小时=12、24小时=24 | 3小时 |

> 实测注意：热评榜 3/12 小时档接口返回的是近时段新发布爆料，评论数普遍为 0，因此默认改用热搜榜；热搜榜 3/12 小时档评论充足（实测 15/16 款 ≥5 条，最高 28.5k 条）。热评榜仍可通过 `RANK_NAMES` 指定使用。

榜单筛选按 `article_comment`（社区真实评论数）保留 `MIN_COMMENTS ~ MAX_COMMENTS`（默认 5~500）区间的商品，排除热搜榜上万评论的异常值，再按评论数 → 值率 → 值票数排序；按 `(article_id, 榜单时段)` 去重，跨榜单/时段的同一商品会分别保留，报告开头给出每组达标数。

## 风险提示

- 模拟 APP 接口属于绕开官方网页入口的自动化，存在账号风控/ Cookie 失效风险；已用低频+随机延时缓解，不保证长期零失效
- Cookie 存第三方仓库 Secrets 等于把账号登录态托付给 GitHub，建议用私有仓库（公开仓库 Actions 免费不限时长；私有仓库约 2000 分钟/月，本任务延时后远低于额度）
- 榜单接口字段与签名常量可能随 APP 版本变动失效，届时按开源社区更新
