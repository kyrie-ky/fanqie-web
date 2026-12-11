# 来源核验记录

核验日期：2026-12-11，北京时间。只核验公开数据，不涉及正文。

## GitHub 原项目

- 项目：[WindXRan/fanqie-radar](https://github.com/WindXRan/fanqie-radar)。默认分支 `master`，核验到的提交 `4a6bc83ae98aaaccf9baf19ef3a36052473401bb`。
- [安装配置和入口定义](https://github.com/WindXRan/fanqie-radar/blob/4a6bc83ae98aaaccf9baf19ef3a36052473401bb/pyproject.toml)：版本0.3.0，Python>=3.10，上游运行时只有标准库，真实采集入口为 `fanqie-radar-scrape`。
- [采集器源码](https://github.com/WindXRan/fanqie-radar/blob/4a6bc83ae98aaaccf9baf19ef3a36052473401bb/src/fanqie_index/scraper.py)：`RANK_CONFIGS` 只有male/female与new/read四种组合。`--gender` 没有short，`--rank` 没有rising。
- [快照契约和读取器](https://github.com/WindXRan/fanqie-radar/blob/4a6bc83ae98aaaccf9baf19ef3a36052473401bb/src/fanqie_index/schema.py)：分类聚合/平铺JSON、书名作者在读等字段，以及包内示例数据回退逻辑。
- [上游README](https://github.com/WindXRan/fanqie-radar/blob/4a6bc83ae98aaaccf9baf19ef3a36052473401bb/README.md)。其中“当天快照”等宣传文字不能替代实际日期校验；包内示例文件日期为2026-09-06。增强工具不从包内示例自动取当天数据。

源码是经GitHub官方API读取的上述固定提交。增强工具不复制分发上游整包，用户按安装步骤自行从原仓库安装。

## 番茄公开页面实测

- [男频新书榜西方奇幻](https://fanqienovel.com/rank/1_1_1141)
- [女频新书榜古风世情](https://fanqienovel.com/rank/0_1_1139)
- [公开作品介绍页样例](https://fanqienovel.com/page/7710284129199213630)

两份榜单页的 `window.__INITIAL_STATE__` 含 `rank.book_list`、`rank.rankCategoryTypeList`、`rank.total_num` 和 `rank.rankVersion`。分类字典本次返回男频19类、女频18类；页面导航列出male/female×new/read，共74个分类榜链接。没有据此推断短篇或官方飙升榜在所有渠道都不存在，只说明这些入口没有出现在当前上游和本次公开导航中。

榜单样例含：

```json
{
  "bookId": "7710284129199213630",
  "wordNumber": "149925",
  "readCount": "0",
  "read_count": "152082",
  "currentPos": 1
}
```

这些数值只代表核验时看到的样例，不是永久当前值。上游 `_normalize_book` 在这个结构下先选了字符串 `readCount='0'`，会丢掉真实的 `read_count`。增强层优先选择后者。上游归一化未保留 `wordNumber`，增强层予以保留。

样例介绍页 `page` 数据提供 `wordNumber`、`categoryV2` 的标签Name和明文书名作者简介。未见明确的评分、收藏总数或首发上架时间字段。`followStatus` 是关系状态，`lastPublishTime` 是最近发布相关时间，`categoryV2[].CreateTime` 是标签定义时间，均不能拿来填缺失的需求字段。

## 公开分页依据

读取榜单HTML明确引用的官方静态脚本：

- `https://lf-fe.fqnovelstatic.com/obj/novel-fanqie-fe/toutiao/muye/Home.608a201c.js`
- `https://lf-fe.fqnovelstatic.com/obj/novel-fanqie-fe/toutiao/muye/js/muye_8b6ea66a.js`

前端列榜逻辑使用：

```text
GET https://fanqienovel.com/api/rank/category/list
app_id=2503
rank_list_type=3
offset=0/10/20
limit=10
category_id=导航中的分类ID
rank_version=当前公开页rankVersion
gender=公开URL的频道ID
rankMold=公开URL的榜单ID
```

前端滚动加载以30本为窗口停止，增强层相应限制在30本内。已实际验证公开offset=0/10/20请求，不需要登录、Cookie或签名。脚本保留 `rankVersion`，避免把不同版本页拼接为一份快照。

扩大分类实测还发现：服务端首屏(app_id=1967)与浏览器分页(app_id=2503)即使rankVersion相同，前10本也可能不同。例如女频阅读榜科幻末世分类，SSR的第9/10本在浏览器API中是第11/12本，直接拼接会重复。最终工具以公开浏览器API的offset=0为统一起点，不混用两种口径。部分小分类真实可用作品少于30，明确返回短页即停止并记录实际数量。未探测隐藏榜型或请求章节正文。

## 系统定时配置依据

- [Microsoft：New-ScheduledTaskTrigger](https://learn.microsoft.com/en-us/powershell/module/scheduledtasks/new-scheduledtasktrigger)
- [Microsoft：New-ScheduledTaskSettingsSet](https://learn.microsoft.com/en-us/powershell/module/scheduledtasks/new-scheduledtasksettingsset)
- [Apple：Scheduling Timed Jobs](https://developer.apple.com/library/archive/documentation/MacOSX/Conceptual/BPSystemStartup/Chapters/ScheduledJobs.html)

本地调度按电脑当前时区的09:00执行，Python快照日期按UTC+08:00记录。配置方法不承诺关机时运行。
