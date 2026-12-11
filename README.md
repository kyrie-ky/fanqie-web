# 九指·番茄扫版工作台

单文件、零依赖的番茄小说每日扫榜工作台，当前版本 **v1.1.2**。打开即用，支持手机访问与添加到主屏幕。

## 功能

- 自动读取 `data/today.json`、`data/yesterday.json`，计算在读日增量与排名变化；缺失时回退内置演示数据并顶部提示
- 顶部 KPI 分频道（短篇 / 女频 / 男频）左右轮播，支持自动轮播
- 三个实时滑块（黑马字数上限、单日最低在读增量、最低排名跃升）+ 六种排序 + 仅看黑马 + 关键词搜索
- 实时扫版明细表：排名变化、评分、收藏、字数、在读、日增量、上架时间，含详情弹窗与一键直达
- 高频爽点词 Top 15，点击热词联动过滤
- 导入 JSON 快照、导出 UTF-8 CSV（Excel 兼容）
- 一键生成「资深主编爆款拆解指令」（书名公式 / 冲突钩子 / 微创新 / 选题建议四任务结构）
- 轻量访问暗号（见 `index.html` 顶部 `ACCESS.passcode`，仅视觉遮挡，非加密）

## 目录结构

```text
.
├── index.html                         # 工作台主程序（单文件零依赖）
├── data/                              # 页面读取的今日/昨日 JSON（Actions 自动更新）
├── snapshots/                         # 每日原始快照（Actions 自动生成并提交）
├── fanqie_daily/                      # Python 采集工具（GitHub Actions 调用）
├── .github/workflows/daily-scan.yml   # 每日定时采集工作流
├── 部署指南.md                        # GitHub + Cloudflare Pages 零成本部署步骤
└── .gitignore
```

## 快速开始

1. 本地预览：直接双击 `index.html`（云端 fetch 失败会自动回退演示数据）
2. 在线部署与每日自动更新：见 **部署指南.md**，按步骤推送到 GitHub 并绑定 Cloudflare Pages
