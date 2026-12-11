# 番茄小说每日扫榜与黑马增量监控

Python 3.10+，基于 [WindXRan/fanqie-radar](https://github.com/WindXRan/fanqie-radar) 的公开榜单采集器做本地增强。默认每天生成 JSON 快照与三个 Sheet 的 Excel 日报，只请求公开榜单、网页自身的公开分页及作品介绍页，不请求小说正文、章节内容或登录接口。

## 先说明已核实的覆盖边界

本说明核验日期：**2026-12-11**。上游当前源码版本为 `0.3.0`，本工具按提交 `4a6bc83ae98aaaccf9baf19ef3a36052473401bb` 对接。安装步骤锁定该提交，避免上游私有函数变化造成静默错误。

| 需求 | 当前来源实际情况 | 本工具行为 |
|---|---|---|
| 男频新书榜、阅读榜 | 上游支持，公开页可访问 | 自动发现公开分类，默认全采 |
| 女频新书榜、阅读榜 | 上游支持，公开页可访问 | 自动发现公开分类，默认全采 |
| 男频/女频官方飙升榜 | 当前上游未配置，本次核验的官网榜单导航未发现 | 明确记录未覆盖，可导入合规来源快照或配置已核实公开页 |
| 短篇新书/飙升/阅读榜 | 当前上游未配置，本次核验的导航未发现 | 明确记录未覆盖，预留 `short` 快照和额外公开页适配入口 |
| 字数、当前排名、在读 | 原始公开榜单有，部分字段被上游归一化丢掉 | 从原始元数据保留并修正 |
| 标签、简介 | 作品介绍页能补齐标签，榜单有简介 | 默认逐本访问公开介绍页补齐，同一本书每次运行只访问一次 |
| 评分、收藏数、上架时间 | 本次核验的公开页面未提供明确字段 | Excel 保留空值并标出缺失，导入源有明确字段时支持读取 |

**不能把这个上游项目描述成“原生支持九种频道×榜单组合、所有字段齐全”。** “今日黑马飙升榜”是本工具计算得到的筛选结果，不冒充番茄官方飙升榜。需要九种组合必须齐备时，加 `--require-full-coverage`，生成可用日报后以退出码 `3` 提醒来源缺口。该检查只确认每种组合有记录，不保证提供方的全部分类均齐全，分类清单保存在快照 `targets`。

默认按公开导航发现分类，本次核验为男频19类、女频18类，乘两种榜单合计74个分类榜。网页首屏只有10本；增强层复用上游 HTTP 和解码能力，再调用**官网前端自己使用**的公开分页，默认每分类取前30本。不是前100，也不是全站全部作品。`--limit` 的范围为1–30，表示最大数量，实际返回量记录在快照。

来源证据见 [SOURCE_VERIFICATION.md](SOURCE_VERIFICATION.md)。

## 交付目录

```text
fanqie_daily/
  fanqie_daily.py             主程序，含采集适配、日增量、Excel导出
  requirements.txt           openpyxl、jieba
  config/extra_targets.json  默认空数组，不编造短篇/飙升榜ID
  run_daily.ps1               Windows每日任务入口
  install_windows_task.ps1    注册每天09:00的本地任务
  install_macos_launchd.py    注册/卸载macOS用户级launchd任务
  tests/test_daily.py         离线算法和导出测试
  demo/                      明确标注为虚构的两天快照和演示日报
  example_live/               2026-12-11公开页实测样例，非全站数据
  README.md
  SOURCE_VERIFICATION.md
  VALIDATION.md
```

首次运行后会创建 `data/`、`reports/`、`logs/`。路径默认相对于脚本所在目录，定时任务不依赖当前终端目录。

## Windows 完整安装

先安装 Python 3.10+ 与 Git，并在安装时启用命令行 PATH。将交付文件夹放在固定位置，例如 `C:\Tools\fanqie_daily`。以下均在 PowerShell 执行，无需激活虚拟环境。

```powershell
cd C:\Tools\fanqie_daily
py -3 --version
git --version
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip

git clone https://github.com/WindXRan/fanqie-radar.git upstream\fanqie-radar
git -C upstream\fanqie-radar checkout 4a6bc83ae98aaaccf9baf19ef3a36052473401bb
.\.venv\Scripts\python.exe -m pip install .\upstream\fanqie-radar
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

如果机器上的 `py -3` 低于3.10，先安装新版本。命令中的虚拟环境与上游包必须使用同一个 Python。

检查上游真实命令行：

```powershell
.\.venv\Scripts\fanqie-radar-scrape.exe --help
# 可选：单独体验上游原始采集；不会生成增强日报
.\.venv\Scripts\fanqie-radar-scrape.exe --gender female --rank read --limit 30 --sleep 1 --data .\raw
# 可选：上游的本地看板
.\.venv\Scripts\fanqie-radar-web.exe --data .\raw --port 8401
```

看板地址为 `http://127.0.0.1:8401`。这里是后台常驻命令，查看完用 Ctrl+C 退出，再运行后续命令。上游采集命令省略 `--gender` 和 `--rank` 就采四种原生组合；没有 `--rank rising`、`--gender short`、`--format excel` 这类参数。上游的 `--limit 30` 只是截断上限，其原始采集器本次观察仍只处理首屏10本；增强层补上了公开分页。

**正式每日使用执行这一条：**

```powershell
.\.venv\Scripts\python.exe fanqie_daily.py run
```

## Mac 完整安装

先准备 Python 3.10+ 和 Git。将交付文件夹放在固定位置，例如 `~/Tools/fanqie_daily`。

```bash
cd ~/Tools/fanqie_daily
python3 --version
git --version
python3 -m venv .venv
.venv/bin/python -m pip install --upgrade pip

git clone https://github.com/WindXRan/fanqie-radar.git upstream/fanqie-radar
git -C upstream/fanqie-radar checkout 4a6bc83ae98aaaccf9baf19ef3a36052473401bb
.venv/bin/python -m pip install ./upstream/fanqie-radar
.venv/bin/python -m pip install -r requirements.txt

# 查看上游实际支持的参数
.venv/bin/fanqie-radar-scrape --help
# 可选：原始四榜采集，输出到raw
.venv/bin/fanqie-radar-scrape --limit 30 --sleep 1 --data ./raw

# 正式运行增强版
.venv/bin/python fanqie_daily.py run
```

安装 Git/Python 或联网失败时，先解决该步骤，后续脚本不会拿包内旧示例快照伪装成当天采集结果。

## 先离线验收，再跑真实榜单

Windows：

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
# 交付包已含demo；换一个空目录重新生成，避免覆盖已有示例
.\.venv\Scripts\python.exe fanqie_daily.py demo --data-dir demo2\data --report-dir demo2\reports

# 小范围联网测试，采20本，验证公开分页
.\.venv\Scripts\python.exe fanqie_daily.py run --data-dir smoke\data --report-dir smoke\reports --channels male --ranks new --categories 西方奇幻 --limit 20 --details short

# 默认采集四种可用组合的全部公开分类并补齐详情标签
.\.venv\Scripts\python.exe fanqie_daily.py run
```

Mac 将上述 ` .\.venv\Scripts\python.exe ` 换成 `.venv/bin/python`，路径中的反斜杠换成 `/`。示例和 smoke 使用独立数据目录，不会与正式基线混合。默认详情补齐逐本进行，分类榜和详情请求都至少间隔1秒，整次运行可能需要十几分钟或更久，取决于去重书数和网络；不是“1分钟采完所有字段”。

## 每天发生什么

1. 按上游 `RANK_CONFIGS` 与公开导航发现可用分类。复用 `fanqie_index.scraper` 的 HTTP、状态解析、书目解析、字体解码和基本归一化。
2. 保留 `currentPos`、`wordNumber` 和真实榜单在读数 `read_count`。公开页同时有占位 `readCount=0` 时，不让该占位值覆盖在读数。
3. 按页面 `rankVersion` 获取公开前30名窗口，全部记录从官网浏览器分页端点的offset=0开始，检查版本、重复和名次连续性，不把不同app_id口径的服务端首屏与浏览器后续页直接拼接。公开端点明确返回不足10本或空的后续页时，按来源实际结束位置保存，`targets.source_exhausted` 会注明，不能把平台的 `total_num` 提示值当作实际已抓到的数量。逐本公开介绍页补齐标签，不访问任何 `/reader/` 正文地址。
4. 原子保存 `data/daily_YYYYMMDD.json`。同一天重跑仅在采集成功后替换当天快照；有分类采集失败则写 `data/failures/`，退出码1，已有完整快照保持可用。详情补齐失败保留榜单已得数据并在快照 `detail_failures` 中记录。
5. 按快照日期排序读取**最近两个不同日期**的完整 JSON，不按文件修改时间或四个榜单文件的字母顺序选“昨日”。
6. 以“书名+作者”为跨日身份键，规范全半角和多余空白；额外用作品ID检测同名歧义，不用ID绕过用户指定的匹配方式。
7. 导出 `reports/fanqie_daily_YYYYMMDD.xlsx` 和同名 `.summary.json`。

核心计算：

```python
排名变化 = 基准排名 - 当前排名      # 正数表示上升
区间在读增量 = 当前在读 - 基准在读  # 允许负数
在读日增量 = 区间在读增量          # 仅当两份快照相隔1天

黑马潜力 = (快照相隔1天
            and 字数已知且字数 <= 300_000
            and (在读日增量 >= 20_000 or 同分类榜排名变化 >= 10))
```

排名只比较**同频道、同榜单类型、同分类**。第一次观测/新上榜不虚构昨日名次或昨日在读。改名、改笔名按新身份处理。缺少字数不入黑马；缺少在读但同榜名次满足条件且字数已知，仍可凭排名分支入选。跨榜首次出现时，只有昨日该身份的在读数唯一且作品ID不冲突，才补用跨榜基准在读；有冲突就留空。

快照缺一天时仍显示区间变化和“间隔天数”，但不把两天或三天增量冒充单日增量，也不触发每日黑马。第一次真实采集只建基线，不会凭空产生真实昨日数据。北京时间次日同一时间再跑，才形成第一个有效日对比。快照是每天约09:00的截面差，不是平台零点结算统计。

`2.5万`、`1.2亿`、逗号数字可转换；缺失、`<1万`、`1万+` 这类有界读数保留未知。上游历史快照中的“万”单位常是四舍五入显示值，用其计算的差也只有原显示精度；增强采集优先保留网页原始整数。

## Excel 的三个 Sheet

- **今日黑马飙升榜**：只展示满足阈值的榜单记录，整行红字配浅红底；按日增量、排名跃升排序。同一本书同时命中多个分类榜时保留多条榜单记录，`summary.json` 同时给出黑马记录数与去重作品数。
- **全量榜单明细**：本次实际采集的全部榜单记录，包括全部14项核心字段，以及基准名次/在读、日增量、区间增量、比较日期、缺失说明和来源链接。保留数值类型、可点击作品链接、筛选和冻结窗格。
- **高频热词统计**：从今日书名、标签、简介提词，按“书名+作者”去重，一本书同一词只计一次，避免跨榜重复抬高热度。包含覆盖作品数、作品占比、已知在读均值与代表作品。安装 jieba 后用分词加题材词典；未安装时退回标签和题材词典，报表会明确注明。

日报是 Python 算完后保存的日期快照；编辑 Excel 输入不会重新采榜或重新筛选，需要重跑脚本。简介完整保存在单元格中，默认单行显示，避免每本书占满一屏；选中简介单元格可在编辑栏查看全文，也可手动开启自动换行并自动调整行高。只有超出Excel单元格上限的文本才截至32767字符，原始快照保留全文。

评分、收藏数与上架时间留空不表示0。不会拿网页 `followStatus` 当收藏总数，不会拿 `lastPublishTime` 当上架时间，也不会拿标签定义的 `CreateTime` 当作品创建时间。

## 常用命令

```bash
# 标准每日流程：采集 + 补齐公开详情 + 保存快照 + 导出日报
python fanqie_daily.py run

# 快速采榜，不访问逐本介绍页；榜单字数和在读仍会保留
python fanqie_daily.py run --details none

# 只补30万字以内及字数未知书的详情；减少请求
python fanqie_daily.py run --details short

# 仅采集，不出Excel
python fanqie_daily.py collect

# 只用本地最近两天快照重新导出，不联网
python fanqie_daily.py report

# 重出某日历史日报，基准取该日之前最近一次快照
python fanqie_daily.py report --date 2026-12-11

# 发现九种组合中的任一缺口，生成报表后返回退出码3
python fanqie_daily.py run --require-full-coverage

# 导入上游已有的多日原始JSON，再生成最近一日报表
python fanqie_daily.py import --input-dir ./raw
```

这里的 `python` 指前面虚拟环境中的可执行文件。

导入读取 `fanqie_{male|female|short}_{new|read|rising}_ranks_YYYYMMDD.json`，同一天的各榜文件会合并；同时兼容 `categories[].books[]` 和顶层 `books[]`。同一天多个分类的平铺记录会分别重新计名次。上游基本快照没有字数时，会显示字数缺失，不依靠“新书榜”名称推断它≤30万字。导入不在线补齐历史字段，避免用今天的数据回填昨天。

从导入历史快照切换为增强版实时采集时，脚本会识别已声明的来源口径变化，重新建立一次基线，不跨口径计算增量，以免历史上游占位在读值导致误报。连续两天使用相同采集方式后正常比较。

导入遇到已有同日快照默认拒绝覆盖。确定原始数据齐全后可加 `--replace` 整日替换，不能把某一天只剩一个榜的目录当作全日全量数据。

## 以后怎样接入短篇或官方飙升榜

不猜测 `gender=2`、`rank_type=3` 等参数。可以走以下两条路径：

1. **有经过核实的、无需登录的官网榜单页**：在 `config/extra_targets.json` 中添加 `channel`（`male/female/short`）、`rank_type`（`new/read/rising`）、`category`、`source_url` 四个键。来源必须是 `https://fanqienovel.com/rank/数字_数字_数字` 的公开页面，且页面状态与现有解析结构兼容。脚本不替你验证这个页面标签是否真的代表“短篇/飙升”，配置者需要核实。运行 `python fanqie_daily.py run --extra-targets config/extra_targets.json`。定时入口已传这个配置文件。
2. **其他合规工具输出的元数据**：转换为上述上游JSON结构后放入 `raw/` 再导入。例如 `fanqie_short_rising_ranks_20261211.json`。`rank_type` 名字不能成为伪造官方来源的依据，建议填 `source_url` 并保留提供方说明。

单本可选扩展字段为 `word_count`/`wordNumber`、`rating`/`score`、`favorites`/`collect_count`、`shelf_time`/`firstPublishTime`、`tags`/`categoryV2`。不提供字段时保留null。不要在缺少实际来源的情况下补造评分、收藏数或上架时间。

## Windows：每天早上09:00

先手动成功运行一次 `run`，确认日志和日报路径，再注册任务：

```powershell
cd C:\Tools\fanqie_daily
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\install_windows_task.ps1

# 检查下次执行时间
Get-ScheduledTaskInfo -TaskName FanqieDailyRadar

# 可选：立即运行一次任务检验完整调度链
Start-ScheduledTask -TaskName FanqieDailyRadar

# 查看结果码，0为成功，1为采集/导出失败，3为严格覆盖检查未通过
Get-ScheduledTaskInfo -TaskName FanqieDailyRadar
```

安装器使用当前登录用户、每天本机当地时间09:00、错过后尽快执行、可唤醒和不重叠运行。默认仅在该账户登录时执行。若必须在退出登录后也运行，在“任务计划程序→任务属性→常规”选择“不管用户是否登录都要运行”，由系统界面保存账户凭据；不要把密码写进脚本。电脑关机时不能准点采集，休眠唤醒也受硬件和系统设置影响。

若09:00指北京时间，请将电脑时区设置为中国标准时间；快照本身总按北京时间记日期。任务使用绝对脚本路径，文件夹移动后需要重新注册。为避免覆盖已有任务，同名存在时安装器会报错，可用 `-TaskName FanqieDailyRadar2` 自定名字。

卸载配置：

```powershell
Unregister-ScheduledTask -TaskName FanqieDailyRadar -Confirm:$false
```

## Mac：每天早上09:00

使用用户级 `launchd`，无需在任务中激活venv，安装器把路径和参数写成独立数组，支持目录含空格。

```bash
cd ~/Tools/fanqie_daily
.venv/bin/python install_macos_launchd.py

# 查看已加载配置、状态与最近退出码
launchctl print gui/$(id -u)/local.fanqie.daily-radar

# 可选：立即运行一次，不等待明天09:00
launchctl kickstart gui/$(id -u)/local.fanqie.daily-radar

# 任务标准输出/错误和脚本日志
tail -n 50 logs/launchd.stdout.log
tail -n 50 logs/launchd.stderr.log
tail -n 50 logs/daily.log
```

配置文件在 `~/Library/LaunchAgents/local.fanqie.daily-radar.plist`，包含：

```xml
<key>StartCalendarInterval</key>
<dict>
  <key>Hour</key><integer>9</integer>
  <key>Minute</key><integer>0</integer>
</dict>
```

`launchd` 依据Mac当前时区执行09:00；若要北京时间，Mac时区设为上海。用户需登录。休眠期间错过的日历任务通常会在唤醒后补跑，关机不会保证09:00采集；需要准点采集就让电脑在该时刻开机并可联网。若macOS提示访问Documents等目录权限，请按系统提示允许该Python进程访问数据目录，或将整个工具移到 `~/Tools/`。

卸载：

```bash
.venv/bin/python install_macos_launchd.py --uninstall
```

Windows任务与Mac任务不会被本次交付自动安装，运行相应安装器后才会生效。

## 故障排查

| 现象 | 处理 |
|---|---|
| `No module named fanqie_index` | 用运行脚本的同一个venv Python执行 `-m pip install ./upstream/fanqie-radar` |
| 字体解码不完整/名次或分页重复 | 已停止发布当日快照；查看日志，稍后重跑；若持续失败检查上游与公开页变更 |
| 403、验证码、页面无状态 | 停止该次任务并检查网络/公开站点访问状态，不绕过验证 |
| 某个分类榜失败 | `data/failures/` 保存诊断，正式当天快照未替换；解决后重跑 |
| 详情补齐失败 | 不影响榜单原有数值；看快照 `detail_failures`，缺失项在明细中可见 |
| Excel文件正在打开导致保存失败 | 关闭该文件，再执行 `report`，不用重采 |
| 第一日报表无黑马 | 正常，缺少昨日基线；次日同一时间再采 |
| 缺一日后日报无每日增量 | 正常，仅展示区间差，连续两日采集后恢复日差 |
| 字数/评分/收藏/上架时间为空 | 来源没有该明确数据；不以0替代，也不根据最新章节时间推断 |

终端日志、JSON快照和Excel都是本地文件，不会自动上传。
