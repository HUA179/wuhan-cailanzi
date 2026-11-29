# AGENTS.md — 武汉菜篮子

> 给接手本仓库的 AI 代理。项目已上线运行，不是原型。改代码前先读这里，再读 README.md。

## 项目事实

- 仓库：<https://github.com/HUA179/wuhan-cailanzi>（public，分支 `main`）
- 线上：<https://wuhan-cailanzi.pages.dev>（Cloudflare Pages 监听 main）；备份 <https://hua179.github.io/wuhan-cailanzi/>
- 前端 `index.html` 是**单文件**，逻辑内联，零外链、不请求 CDN；`lib/` 是本地依赖副本（vue / echarts / 预编译 tailwind.css），不需要 npm、不需要打包。
- `data.json` 是 180 个品种 × 52 周的数据产物，由 `fetch_data.py` 生成。

## 硬约束（历史上改坏过，不要"优化"掉）

1. **动静分离**：`--mode=full` 只在本机跑（发改委裸 IP `58.48.136.167:7600`，境外 ConnectTimeout 20s）；云端 GitHub Actions 只跑 `--mode=daily`。
2. **两套索引不能合并**：`index_fgj`（发改委零售价）与 `index_supp`（农业局批发价）同名品种价格能差一倍以上，混用会污染数据。新增第三方源必须挂独立 source 标签，商业站只做交叉校验。
3. **收藏按 `name` 存 localStorage**，不能按 `id` —— 数据每天重排 id。
4. **前端不显示误导性百分位**：52 周波动 < 1.5% 判为「价格平稳」；季节性停报后复出的（`prevObsAge > 4`）标「季节性上市」，从涨跌榜排除。
5. **抓取失败不覆盖 `data.json`**，只有真拿到数据才写文件。
6. **跨机器不比 md5**：仓库 `core.autocrlf=true`，工作区 CRLF / blob LF 是正常的。
7. 涨跌角标用 `+5.24%` / `-5.24%`，不用 `↑5.24%`（会被读成 15.24%）。

## 验证与交付

- 离线测试：`python -m unittest discover -s tests -v`（19 项，不联网）。
- 前端改动：本地打开 `index.html` 人工核对；不要引入任何 CDN 依赖，不要引入构建步骤。
- 未经明确指示，不要执行抓取主流程，不要重写 `data.json`。
- 改完提交到工作分支，不要直接 push `main`；由 WorkBuddy 合并、回写资料库并发布。
- 用户要求资产只存 WorkBuddy 资料库；本地目录只是临时工作副本，不要在别处建立第二份长期备份。
