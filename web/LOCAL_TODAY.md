# 本地启动：今日热榜助手

竞赛快照可直接用浏览器打开 `web/index.html`（支持 `file://`）。

**今日热榜**需要本地助手，不能指望正式静态页直接活拉。今日结果不是本次比赛提交数据。

## 启动

1. 已安装 Python 3。
2. 在仓库的 `web/` 目录运行：

```bash
python server.py
```

3. 用浏览器打开终端提示的地址，一般是 http://127.0.0.1:8765/
4. 不要用 `file://` 打开后再点「获取今日热榜」。
5. 在起始页进入「今日热榜」，再点「获取今日热榜」。只有你点按钮才会拉数据。

## 真拉今日热榜（会占用额度）

需要本机已安装并配置官方 `zhihu-cli`。不要把 Access Secret 写进文件或命令历史能随便看到的脚本里。

```bash
export UNDERLINE_TODAY_ALLOW_LIVE=1
python server.py
```

Windows 命令提示符可用 `set UNDERLINE_TODAY_ALLOW_LIVE=1`。

可选：同时开启有上限的外部搜索取证（默认关闭，避免一次打满搜索额度）：

```bash
export UNDERLINE_TODAY_ALLOW_LIVE=1
export UNDERLINE_TODAY_SEARCH=1
python server.py
```

热榜约 100 次/天；知乎搜索与全网搜索各约 5000 次/天（以 `zhihu-cli quota` 为准）。

## 本地夹具自测（不耗额度）

```bash
export UNDERLINE_TODAY_SOURCE=fixture
python server.py
```

夹具结果会标明「不是实时热榜」，不会假装刚刚拉成功。

## 结果写在哪

- 今日数据：`web/data/today/`（含 graph / snapshot / judgments 等）
- 今日前端数据：`web/assets/graph_data_today.js`
- 竞赛快照 `data/` 与 `web/graph_data.js` 不会被覆盖
