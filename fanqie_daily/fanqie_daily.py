#!/usr/bin/env python3
"""fanqie-radar public-metadata adapter and daily report. Python 3.10+.

Uses the upstream collector, not the MCP sample-data fallback. See README.md.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from html.parser import HTMLParser
import importlib.metadata
import json
import logging
import math
import os
from pathlib import Path
import re
import sys
import tempfile
import time
import unicodedata
from urllib.parse import urlencode, urlparse

BASE = Path(__file__).resolve().parent
CN_TZ = timezone(timedelta(hours=8))
UPSTREAM_COMMIT = '4a6bc83ae98aaaccf9baf19ef3a36052473401bb'
CHANNELS = {'male': '男频', 'female': '女频', 'short': '短篇'}
RANKS = {'new': '新书榜', 'rising': '飙升榜', 'read': '阅读榜'}
EXPECTED = [(c, r) for c in CHANNELS for r in RANKS]
LOG = logging.getLogger('fanqie_daily')
FILENAME = re.compile(r'fanqie_(male|female|short)_(new|read|rising)_ranks_(\d{8})\.json$')
COUNT_RE = re.compile(r'^(?:当前在读|在读|收藏数?|字数)?\s*(\d+(?:\.\d+)?)\s*(亿|万|千|[kKwW])?\s*(?:人(?:在读)?|字|次|本)?$')
STOP_WORDS = set('一个 一种 一切 一次 一位 一天 这个 那个 这样 那样 自己 我们 你们 他们 她们 已经 还是 但是 不是 什么 怎么 为什么 可以 没有 因为 所以 然后 只是 突然 现在 就是 终于 开始 发现 世界 故事 小说 新书 简介 读者 作者 阅读 更新 完结 连载 作品'.split())
DOMAIN_WORDS = set('穿越 重生 系统 快穿 末世 玄幻 仙侠 修仙 西幻 领主 女帝 无敌 团宠 萌宝 甜宠 宫斗 宅斗 种田 年代 逃荒 空间 真假千金 追妻火葬场 先婚后爱 双洁 双男主 单女主 多女主 复仇 悬疑 脑洞 破镜重圆 娱乐圈 直播 高武 诡异 规则怪谈 读心术 心声 无限流 副本 游戏 体育 基建 争霸 马甲 掉马 赘婿 战神 兽世 逆袭 学霸 神豪 同人 衍生'.split())


def clean(value) -> str:
    return '' if value is None else str(value).strip()


def first(mapping: dict, *keys):
    for key in keys:
        if key in mapping and mapping[key] is not None and mapping[key] != '':
            return mapping[key]
    return None


def number(value) -> int | None:
    """Preserve unknowns/bounds; a real numeric zero stays zero."""
    if value is None or isinstance(value, bool):
        return None
    text = unicodedata.normalize('NFKC', str(value)).replace(',', '').strip()
    match = COUNT_RE.fullmatch(text)
    if not match:
        return None
    try:
        multiplier = {'亿': 100000000, '万': 10000, '千': 1000, 'k': 1000, 'w': 10000}.get((match[2] or '').lower(), 1)
        amount = Decimal(match[1]) * multiplier
        return int(amount) if amount.is_finite() and amount >= 0 else None
    except (InvalidOperation, ValueError, OverflowError):
        return None


def identity(row: dict) -> tuple[str, str]:
    def norm(text):
        return re.sub(r'\s+', ' ', unicodedata.normalize('NFKC', clean(text))).casefold()
    return norm(row.get('title')), norm(row.get('author'))


def scope(row: dict) -> tuple[str, str, str]:
    # Upstream JSON omits category IDs; the human category name is shared by
    # upstream imports and enriched snapshots. Never compare different categories.
    category = unicodedata.normalize('NFKC', clean(row.get('category')))
    return row['channel'], row['rank_type'], category


def date_iso(value) -> str:
    text = clean(value)
    if re.fullmatch(r'\d{8}', text):
        return datetime.strptime(text, '%Y%m%d').date().isoformat()
    return date.fromisoformat(text[:10]).isoformat()


def shelf_date(value) -> str | None:
    if value is None or value == '':
        return None
    text = clean(value)
    try:
        if re.fullmatch(r'\d{10}|\d{13}', text):
            stamp = int(text) / (1000 if len(text) == 13 else 1)
            return datetime.fromtimestamp(stamp, CN_TZ).isoformat(timespec='seconds')
        return date_iso(text)
    except (ValueError, OSError, OverflowError):
        return None


def tag_list(raw, decoder=lambda x: x) -> list[str]:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            raw = re.split(r'[,，;；|/]', raw)
    if not isinstance(raw, list):
        return []
    result = []
    for entry in raw:
        value = first(entry, 'Name', 'name', 'tag_name', 'tagName') if isinstance(entry, dict) else entry
        text = decoder(clean(value))
        if text and text not in result:
            result.append(text)
    return result


def normalize(raw: dict, meta: dict, pos: int, scraper=None) -> dict:
    decoder = scraper.decode_text if scraper else lambda x: x
    normalized = scraper._normalize_book(raw, meta['category']) if scraper else {}
    def text(*keys, fallback=''):
        return decoder(clean(first(raw, *keys) if first(raw, *keys) is not None else fallback))
    title = text('title', 'book_name', 'bookName', fallback=normalized.get('title'))
    author = text('author', 'author_name', 'authorName', fallback=normalized.get('author'))
    book_id = clean(first(raw, 'bookid', 'book_id', 'bookId'))
    url = clean(first(raw, 'url', 'page_url', 'pageUrl'))
    if not book_id:
        match = re.search(r'/page/(\d+)', url)
        book_id = match[1] if match else ''
    if not url and book_id:
        url = f'https://fanqienovel.com/page/{book_id}'
    # On the public rank page readCount='0' is a placeholder; read_count is real.
    reads_raw = first(raw, 'read_count', 'reading_count', 'readingCount', 'reads', 'raw_reads', 'readCount')
    words_raw = first(raw, 'word_count', 'wordNumber', 'word_number', 'wordCount', 'words')
    score_raw = first(raw, 'rating', 'score', 'book_score', 'bookScore')
    try:
        rating = float(re.sub(r'分$', '', clean(score_raw)))
        if not math.isfinite(rating) or not 0 < rating <= 10:
            rating = None
    except (ValueError, TypeError):
        rating = None
    words = number(words_raw)
    rank = number(first(raw, 'currentPos', 'rank_pos', 'rank', 'position'))
    intro = text('intro', 'abstract', 'brief', fallback=normalized.get('intro'))
    return {
        **meta, 'rank': rank if rank and rank > 0 else pos,
        'title': title, 'author': author, 'book_id': book_id, 'url': url,
        'rating': rating,
        'favorites': number(first(raw, 'favorites', 'collect_count', 'collectCount', 'shelf_count', 'shelfCount')),
        'word_count': words if words and words > 0 else None,
        'reads': number(decoder(clean(reads_raw))), 'reads_raw': clean(reads_raw),
        # Do not mistake lastPublishTime or categoryV2[].CreateTime for book launch.
        'shelf_time': shelf_date(first(raw, 'shelf_time', 'shelfTime', 'first_publish_time', 'firstPublishTime')),
        'tags': tag_list(first(raw, 'tags', 'categoryV2', 'category_v2', 'tagList'), decoder),
        'intro': intro, 'status': clean(normalized.get('status') or raw.get('status')),
        'observed_at': datetime.now(CN_TZ).isoformat(timespec='seconds'),
        'metadata_url': '',
    }


def atomic_json(path: Path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix=path.stem + '_', suffix='.tmp', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write('\n')
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


@contextmanager
def task_lock(directory: Path):
    directory.mkdir(parents=True, exist_ok=True)
    stream = (directory / '.daily.lock').open('a+b')
    locked = False
    try:
        stream.seek(0, 2)
        if stream.tell() == 0:
            stream.write(b'0')
            stream.flush()
        stream.seek(0)
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise RuntimeError('已有采集/导入/日报进程运行，请稍后重试。') from error
        locked = True
        yield
    finally:
        if locked:
            if os.name == 'nt':
                import msvcrt
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream, fcntl.LOCK_UN)
        stream.close()


def get_upstream():
    try:
        from fanqie_index import scraper
    except ImportError as error:
        raise RuntimeError('请先按 README 安装 GitHub 源码版 fanqie-radar。') from error
    required = ['RANK_CONFIGS', '_fetch', '_parse_state', '_extract_books', '_normalize_book', 'decode_text']
    if any(not hasattr(scraper, name) for name in required):
        raise RuntimeError('fanqie-radar 接口发生变化，请安装 README 中锁定的提交。')
    return scraper


class RankLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = {}
        self.href = ''
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag == 'a':
            self.href = dict(attrs).get('href', '')
            self.parts = []

    def handle_data(self, text):
        if self.href:
            self.parts.append(text)

    def handle_endtag(self, tag):
        if tag == 'a':
            if re.fullmatch(r'/rank/\d+_\d+_\d+', self.href):
                self.links[self.href] = ''.join(self.parts).strip()
            self.href = ''


def validate_url(url: str, kind='rank') -> str:
    parsed = urlparse(url)
    pattern = r'/rank/\d+_\d+_\d+' if kind == 'rank' else r'/page/\d+'
    if parsed.scheme != 'https' or parsed.netloc != 'fanqienovel.com' or not re.fullmatch(pattern, parsed.path) or parsed.query or parsed.fragment:
        raise ValueError(f'仅允许番茄公开 {kind} 页面链接：{url}')
    return url


class Collector:
    def __init__(self, args, scraper):
        self.args = args
        self.scraper = scraper
        self.last_request = 0.0
        self.cache = {}

    def fetch(self, url):
        for attempt in range(self.args.retries + 1):
            wait = self.args.sleep - (time.monotonic() - self.last_request)
            if wait > 0:
                time.sleep(wait)
            self.last_request = time.monotonic()
            try:
                return self.scraper._fetch(url, timeout=self.args.timeout)
            except Exception:
                if attempt == self.args.retries:
                    raise
                time.sleep(min(2 ** attempt, 8))
        raise AssertionError('unreachable')

    def state(self, url):
        if url not in self.cache:
            for attempt in range(self.args.retries + 1):
                html = self.fetch(url)
                state = self.scraper._parse_state(html)
                if state:
                    self.cache[url] = (html, state)
                    break
                if attempt == self.args.retries:
                    raise ValueError(f'页面状态缺失，可能限流或页面结构改变：{url}')
                time.sleep(2 ** attempt)
        return self.cache[url]

    def discover(self):
        configs = []
        for config in self.scraper.RANK_CONFIGS:
            channel = 'male' if config['gender'] == 1 else 'female'
            rank = {1: 'new', 2: 'read'}.get(config['type'])
            if channel in self.args.channels and rank in self.args.ranks:
                configs.append((channel, rank, config))
        if not configs and not self.args.extra_targets:
            raise ValueError('上游没有所选榜单，请提供已核实的 --extra-targets 或导入快照。')
        targets = []
        for channel, rank, config in configs:
            url = f"https://fanqienovel.com/rank/{config['gender']}_{config['type']}_{config['entry_cat']}"
            html, state = self.state(url)
            parser = RankLinks()
            parser.feed(html)
            names = {}
            categories = state.get('rank', {}).get('rankCategoryTypeList', {}).get(channel, [])
            for cat in categories:
                names[clean(cat.get('id'))] = clean(cat.get('name'))
            for path, name in parser.links.items():
                gender_id, rank_id, cat_id = path.rsplit('/', 1)[1].split('_')
                if gender_id != str(config['gender']) or rank_id != str(config['type']):
                    continue
                category = names.get(cat_id) or name
                if not category or (self.args.categories and category not in self.args.categories):
                    continue
                targets.append({'channel': channel, 'rank_type': rank, 'category': category, 'category_id': cat_id, 'source_url': 'https://fanqienovel.com' + path})
        if self.args.extra_targets:
            extra = json.loads(self.args.extra_targets.read_text(encoding='utf-8-sig'))
            if not isinstance(extra, list):
                raise ValueError('extra-targets 必须是 JSON 数组。')
            for item in extra:
                if item.get('channel') not in CHANNELS or item.get('rank_type') not in RANKS or not clean(item.get('category')):
                    raise ValueError(f'额外榜单配置无效：{item}')
                validate_url(item['source_url'])
                item['category_id'] = item['source_url'].rsplit('_', 1)[1]
                if item['channel'] in self.args.channels and item['rank_type'] in self.args.ranks and (not self.args.categories or item['category'] in self.args.categories):
                    targets.append({k: item[k] for k in ['channel', 'rank_type', 'category', 'category_id', 'source_url']})
        unique = {}
        for target in targets:
            if scope(target) in unique and unique[scope(target)]['source_url'] != target['source_url']:
                raise ValueError('同一个榜单分类配置了不同来源。')
            unique[scope(target)] = target
        targets = list(unique.values())
        if not targets:
            raise ValueError('未发现匹配分类，请检查筛选或公开页面结构。')
        self.cache.clear()  # Discovery pages can be minutes old when a rank is read.
        return targets

    def books(self, target):
        _, state = self.state(target['source_url'])
        rank_state = state.get('rank', {})
        initial = self.scraper._extract_books(state)
        gender_id, rank_id, cat_id = target['source_url'].rsplit('/', 1)[1].split('_')
        # Official site's own frontend uses this public pagination endpoint.
        # Respect its 30-row frontend window instead of probing hidden endpoints.
        version = clean(rank_state.get('rankVersion'))
        total = number(rank_state.get('total_num'))
        wanted = min(self.args.limit, 30)
        if not version:
            raise ValueError('分页缺少 rankVersion，停止以免混合不同榜单版本。')
        # SSR uses app_id=1967; the browser's public pagination uses 2503.
        # Live checks found different first pages even at the same rankVersion.
        # Start at offset=0 in the SAME public browser endpoint for every row.
        raw = []
        exhausted = False
        urls = [target['source_url']]
        while len(raw) < wanted:
            offset = len(raw)
            params = {'app_id': 2503, 'rank_list_type': 3, 'offset': offset, 'limit': 10, 'category_id': cat_id, 'rank_version': version, 'gender': gender_id, 'rankMold': rank_id}
            api_url = 'https://fanqienovel.com/api/rank/category/list?' + urlencode(params)
            payload = json.loads(self.fetch(api_url))
            if payload.get('code') != 0 or not isinstance(payload.get('data'), dict):
                raise ValueError('公开分页请求未成功。')
            page = payload['data']
            if page.get('rankVersion') and clean(page['rankVersion']) != version:
                raise ValueError('分页榜单版本变化，请重新运行。')
            chunk = page.get('book_list')
            if not isinstance(chunk, list):
                raise ValueError('公开分页缺失 book_list，拒绝发布不完整快照。')
            if offset == 0:
                api_total = number(page.get('total_num'))
                total = api_total if api_total is not None else total
                if total is not None and total > 0:
                    wanted = min(wanted, total)
            urls.append(api_url)
            if not chunk:
                if offset == 0 and total != 0 and initial:
                    raise ValueError('公开分页首屏空，但官网首屏非空，请稍后重试。')
                exhausted = True
                break
            raw.extend(chunk)
            if len(chunk) < 10:
                exhausted = True
                break
        rows = [normalize(book, target, pos, self.scraper) for pos, book in enumerate(raw[:wanted], 1)]
        ranks, ids = set(), set()
        for row in rows:
            if not row['title'] or not row['author']:
                raise ValueError('书名或作者为空。')
            if row['rank'] in ranks or (row['book_id'] and row['book_id'] in ids):
                raise ValueError('分页书目或名次重复，请重新运行。')
            ranks.add(row['rank'])
            ids.add(row['book_id'])
            if any(0xE000 <= ord(char) <= 0xF8FF for char in row['title'] + row['author']):
                raise ValueError('字体解码不完整，请检查上游解码表。')
        if sorted(ranks) != list(range(1, len(rows) + 1)):
            raise ValueError('榜单名次不连续，请检查分页返回结构。')
        return rows, {'rank_version': version, 'total_reported': total, 'captured': len(rows), 'requested': self.args.limit, 'source_exhausted':exhausted, 'source_mode':'official_web_api_app2503_all_pages', 'source_urls': urls}

    def enrich(self, rows):
        groups = defaultdict(list)
        for row in rows:
            if row['book_id']:
                groups[row['book_id']].append(row)
        failures = []
        detail_top = getattr(self.args, 'detail_top', 0) or 0
        # 折中模式：每个频道×榜单×分类只补名次靠前的 N 本，避免逐本详情请求超时
        top_ids = None
        if detail_top > 0:
            top_ids = set()
            scoped = defaultdict(list)
            for row in rows:
                if row['book_id']:
                    scoped[(row['channel'], row['rank_type'], row['category'])].append(row)
            for scope_rows in scoped.values():
                for row in sorted(scope_rows, key=lambda r: (r.get('rank') or 9999))[:detail_top]:
                    top_ids.add(row['book_id'])
        if self.args.details == 'none' and top_ids is None:
            return failures
        processed = 0
        for book_id, group in groups.items():
            if top_ids is not None and book_id not in top_ids:
                continue
            if self.args.details == 'short' and not any(r['word_count'] is None or r['word_count'] <= 300000 for r in group):
                continue
            processed += 1
            url = validate_url(f'https://fanqienovel.com/page/{book_id}', 'page')
            try:
                _, state = self.state(url)
                detail = state.get('page', {})
                if clean(detail.get('bookId')) != book_id or not detail.get('hasFetch'):
                    raise ValueError('详情页身份不匹配或元数据未加载。')
                self.cache.pop(url, None)  # Do not retain page directories in memory.
                rich = normalize(detail, {k:group[0][k] for k in ['channel','rank_type','category','category_id','source_url']}, group[0]['rank'], self.scraper)
                for row in group:
                    for key in ['rating', 'favorites', 'word_count', 'shelf_time']:
                        if row.get(key) is None and rich.get(key) is not None:
                            row[key] = rich[key]
                    if rich['tags']:
                        row['tags'] = rich['tags']
                    # A detail page supplies plain text and fixes occasional font placeholders.
                    if rich['title'] and rich['author']:
                        row['title'], row['author'] = rich['title'], rich['author']
                    if rich['intro']:
                        row['intro'] = rich['intro']
                    row['metadata_url'] = url
            except Exception as error:
                failures.append({'book_id': book_id, 'url': url, 'error': str(error)})
                LOG.warning('详情补齐失败 %s: %s', book_id, error)
            if processed % 25 == 0:
                LOG.info('详情补齐已处理 %d 本（候选 %d）', processed, len(top_ids) if top_ids is not None else len(groups))
        return failures


def coverage_for(rows):
    seen = Counter((row['channel'], row['rank_type']) for row in rows)
    return [{'channel': c, 'rank_type': r, 'rows': seen[c, r], 'status': '有数据' if seen[c,r] else '未采集/来源未提供'} for c, r in EXPECTED]


def collect(args) -> Path:
    started = datetime.now(CN_TZ)
    collector = Collector(args, get_upstream())
    targets = collector.discover()
    rows, target_results, errors = [], [], []
    LOG.info('发现 %d 个分类榜，开始采集', len(targets))
    for index, target in enumerate(targets, 1):
        LOG.info('[%d/%d] %s %s %s', index, len(targets), CHANNELS[target['channel']], RANKS[target['rank_type']], target['category'])
        for attempt in range(args.retries + 1):
            try:
                found, audit = collector.books(target)
                rows.extend(found)
                target_results.append({**target, **audit, 'status': 'ok'})
                break
            except Exception as error:
                collector.cache.pop(target['source_url'],None)
                if attempt < args.retries:
                    LOG.warning('重试分类榜 %s (%d): %s',target['category'],attempt+1,error)
                    time.sleep(2 ** attempt)
                else:
                    errors.append({**target, 'error': str(error)})
                    LOG.error('%s: %s', target['source_url'], error)
    if not rows and not errors:
        errors.append({'error':'所有分类均未返回书目，未发布空快照。'})
    detail_failures = collector.enrich(rows) if rows else []
    finished = datetime.now(CN_TZ)
    midnight_crossed = finished.date() != started.date()
    if midnight_crossed:
        errors.append({'error': '采集跨过北京时间零点，请重新采集以保证日期一致。'})
    try:
        version = importlib.metadata.version('fanqie-radar')
    except importlib.metadata.PackageNotFoundError:
        version = 'source tree'
    snapshot = {'schema_version': 1, 'date': started.date().isoformat(), 'timezone': 'Asia/Shanghai', 'captured_at': finished.isoformat(timespec='seconds'), 'complete': not errors, 'demo': False, 'source': {'project':'WindXRan/fanqie-radar', 'version':version, 'integration_reference_commit':UPSTREAM_COMMIT}, 'requested_scope': {'channels': args.channels, 'ranks':args.ranks, 'categories':args.categories, 'per_category_limit':args.limit, 'details':args.details, 'detail_top': getattr(args,'detail_top',0)}, 'targets':target_results, 'coverage':coverage_for(rows), 'errors':errors, 'detail_failures':detail_failures, 'records':rows}
    snapshot['source']['rank_basis'] = 'public_web_app2503'
    allow_partial = getattr(args, 'allow_partial', False)
    partial_ok = allow_partial and bool(rows) and not midnight_crossed
    if errors and not partial_ok:
        path = args.data_dir / 'failures' / f"failed_{finished.strftime('%Y%m%d_%H%M%S')}.json"
        atomic_json(path, snapshot)
        raise RuntimeError(f'有 {len(errors)} 个分类榜失败，未覆盖正式快照。诊断已保存：{path}')
    path = args.data_dir / f"daily_{started.strftime('%Y%m%d')}.json"
    atomic_json(path, snapshot)
    if errors:
        LOG.warning('部分分类失败，已按 --allow-partial 发布其余 %d 行；缺口见快照 errors', len(rows))
    LOG.info('快照已保存：%s，%d 行，%d 本', path, len(rows), len({identity(r) for r in rows}))
    return path


def load_snapshots(directory: Path, end_date=None):
    days = {}
    for path in directory.glob('daily_????????.json'):
        try:
            snapshot = json.loads(path.read_text(encoding='utf-8-sig'))
            stamp = date_iso(snapshot['date'])
            if path.stem != 'daily_' + stamp.replace('-', ''):
                raise ValueError('文件名和快照日期不一致')
            if not snapshot.get('complete'):
                LOG.warning('跳过未完成快照：%s', path)
                continue
            if end_date and stamp > end_date:
                continue
            if not isinstance(snapshot.get('records'), list) or not snapshot['records']:
                raise ValueError('records 为空或非数组')
            days[stamp] = snapshot
        except (ValueError, KeyError, TypeError) as error:
            raise ValueError(f'快照无法使用 {path}: {error}') from error
    ordered = sorted(days)
    if not ordered:
        raise ValueError('未找到完成的 daily_YYYYMMDD.json；请先 run、collect 或 import。')
    if end_date and ordered[-1] != end_date:
        raise ValueError(f'没有 {end_date} 的完整快照。')
    current = days[ordered[-1]]
    previous = days[ordered[-2]] if len(ordered) >= 2 else None
    if previous and bool(previous.get('demo')) != bool(current.get('demo')):
        raise ValueError('禁止将演示数据与真实快照比较。')
    return current, previous


def compare(current: dict, previous: dict | None):
    gap = (date.fromisoformat(current['date']) - date.fromisoformat(previous['date'])).days if previous else None
    if gap is not None and gap <= 0:
        raise ValueError('基准日必须早于当前日。')
    def basis(snapshot):
        if not snapshot:
            return None
        declared = snapshot.get('source',{}).get('rank_basis')
        if declared:
            return declared
        targets = snapshot.get('targets') or []
        if targets and all(t.get('source_mode') == 'official_web_api_app2503_all_pages' for t in targets):
            return 'public_web_app2503'
        return None
    current_basis, previous_basis = basis(current), basis(previous)
    changed_basis = bool(current_basis and previous_basis and current_basis != previous_basis)
    groups = []
    for snapshot in [current, previous or {'records': []}]:
        by_name, by_scope = defaultdict(list), defaultdict(list)
        for row in snapshot['records']:
            by_name[identity(row)].append(row)
            by_scope[(identity(row), scope(row))].append(row)
        groups.append((by_name, by_scope))
    today, yesterday = groups
    ambiguous = {key for grouped in groups for key, values in grouped[0].items() if len({r.get('book_id') for r in values if r.get('book_id')}) > 1}
    results = []
    for original in current['records']:
        row = dict(original)
        key = identity(row)
        prior = yesterday[0].get(key, [])
        same = yesterday[1].get((key, scope(row)), [])
        notes = []
        valid = all(key) and key not in ambiguous and len(today[1][key, scope(row)]) == 1 and len(same) <= 1
        if not valid:
            notes.append('书名作者身份或同榜记录有歧义，未计算增量')
        if changed_basis:
            valid = False
            notes.append('采集来源口径改变，重新建立基线，未跨口径计算增量')
        if not previous:
            notes.append('首次建档，无昨日基线')
        elif not prior:
            notes.append('本次首次观测，昨日在读未知')
        elif not same:
            notes.append('本分类榜首次观测，排名变化未知')
        if gap is not None and gap != 1:
            notes.append(f'快照相隔{gap}天，仅计算区间增量，不判每日黑马')
        if same and valid and row.get('book_id') and same[0].get('book_id') and row['book_id'] != same[0]['book_id']:
            valid = False
            notes.append('同名同作者作品ID变化，停止比较')
        previous_reads = None
        previous_rank = None
        if valid:
            if same:
                previous_rank = same[0].get('rank')
                previous_reads = same[0].get('reads')
            elif prior:
                ids = {r.get('book_id') for r in prior if r.get('book_id')}
                values = {r['reads'] for r in prior if r.get('reads') is not None}
                if len(values) == 1 and (not ids or not row.get('book_id') or row['book_id'] in ids):
                    previous_reads = values.pop()
                elif len(values) > 1:
                    notes.append('昨日跨榜在读数不一致，未跨榜取值')
        period_delta = row['reads'] - previous_reads if row.get('reads') is not None and previous_reads is not None else None
        rank_change = previous_rank - row['rank'] if previous_rank is not None and row.get('rank') is not None else None
        daily_delta = period_delta if gap == 1 else None
        reasons = []
        if valid and gap == 1 and row.get('word_count') is not None and row['word_count'] <= 300000:
            if daily_delta is not None and daily_delta >= 20000:
                reasons.append('在读日增量≥20000')
            if rank_change is not None and rank_change >= 10:
                reasons.append('同分类榜跃升≥10位')
        missing = [label for field, label in [('rating','评分'),('favorites','收藏数'),('word_count','字数'),('shelf_time','上架时间')] if row.get(field) is None]
        if row.get('reads') is None:
            missing.append('当前在读')
        if not row.get('tags'):
            missing.append('标签')
        if not row.get('intro'):
            missing.append('简介')
        if missing:
            notes.append('公开数据缺失：' + '、'.join(missing))
        if row.get('word_count') is None:
            notes.append('字数未知，不判黑马')
        row.update({'previous_rank': previous_rank, 'rank_change':rank_change, 'previous_reads':previous_reads, 'daily_reads_delta':daily_delta, 'period_reads_delta':period_delta, 'interval_days':gap, 'potential': bool(reasons), 'trigger': '；'.join(reasons), 'notes':'；'.join(notes), 'snapshot_date':current['date'], 'baseline_date':previous['date'] if previous else None})
        results.append(row)
    return results


def hotwords(rows, limit=100):
    try:
        import jieba
        jieba.setLogLevel(logging.ERROR)
        tokenize = jieba.lcut
        method = 'jieba分词+题材词典，按作品去重的文档频次'
    except ImportError:
        tokenize = lambda text: []
        method = '未安装jieba，仅使用标签和内置题材词典的文档频次'
    unique = {}
    for row in rows:
        old = unique.get(identity(row))
        if old is None or len(clean(row.get('intro'))) > len(clean(old.get('intro'))):
            unique[identity(row)] = row
    total, examples, reading = Counter(), defaultdict(list), defaultdict(list)
    for row in unique.values():
        text = ' '.join([row['title'], ' '.join(row.get('tags') or []), row.get('intro') or ''])
        terms = {word.strip() for word in tokenize(text)}
        terms.update(tag for tag in row.get('tags', []) if isinstance(tag, str))
        terms.update(word for word in DOMAIN_WORDS if word in text)
        for term in terms:
            if not 2 <= len(term) <= 12 or term in STOP_WORDS or not re.fullmatch(r'[\u4e00-\u9fffA-Za-z]+', term):
                continue
            total[term] += 1
            if len(examples[term]) < 3:
                examples[term].append(row['title'])
            if row.get('reads') is not None:
                reading[term].append(row['reads'])
    return [{'word':word, 'books':count, 'share':count/len(unique), 'average_reads':round(sum(reading[word])/len(reading[word])) if reading[word] else None, 'examples':'；'.join(examples[word])} for word, count in sorted(total.items(), key=lambda item:(-item[1],item[0]))[:limit]], method


FIELDS = [
    ('potential','黑马潜力',12),('rank_type','榜单类型',12),('channel','频道',10),('category','分类',16),
    ('rank','当前排名',12),('title','书名',42),('author','作者',22),('rating','评分',10),('favorites','收藏数',14),
    ('word_count','字数',14),('reads','当前在读',14),('previous_rank','基准排名',12),('rank_change','排名变化',12),
    ('previous_reads','基准在读',14),('daily_reads_delta','在读日增量',16),('period_reads_delta','区间在读增量',18),
    ('interval_days','间隔天数',12),('shelf_time','上架时间',24),('tags','标签',36),('intro','简介',90),
    ('url','作品直达链接',52),('trigger','触发原因',30),('notes','数据说明',75),('book_id','作品ID',24),
    ('snapshot_date','快照日期',14),('baseline_date','基准日期',14),('source_url','榜单链接',52),
]


def write_report(path: Path, current, previous, rows):
    try:
        from openpyxl import Workbook, load_workbook
        from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
        from openpyxl.formatting.rule import FormulaRule
        from openpyxl.worksheet.table import Table, TableStyleInfo
        from openpyxl.utils import get_column_letter
        from openpyxl.workbook.properties import CalcProperties
        from openpyxl.worksheet.dimensions import ColumnDimension
        from openpyxl.writer.theme import theme_xml
    except ImportError as error:
        raise RuntimeError('缺少 openpyxl，请运行 python -m pip install -r requirements.txt') from error
    wb = Workbook()
    wb.remove(wb.active)
    wb._named_styles[0].font = Font(name='Helvetica Neue', size=11)
    wb.loaded_theme = theme_xml.replace('typeface="Cambria"','typeface="Helvetica Neue"').replace('typeface="Calibri"','typeface="Helvetica Neue"').encode('utf-8')
    wb.calculation = CalcProperties(calcMode='autoNoTable', iterate=True, iterateCount=100, iterateDelta=0.001)
    dark, pale, red = '233B50', 'F2F2F2', '9C0006'
    numeric = {'rank','rating','favorites','word_count','reads','previous_rank','rank_change','previous_reads','daily_reads_delta','period_reads_delta','interval_days','books','share','average_reads'}
    dates = {'snapshot_date','baseline_date'}
    prefix = '演示数据，非真实榜单。' if current.get('demo') else ''
    baseline = previous['date'] if previous else '无（首次建档）'
    coverage = current.get('coverage') or coverage_for(current['records'])
    missing = [CHANNELS[c['channel']] + RANKS[c['rank_type']] for c in coverage if not c['rows']]
    notes = prefix + f"快照 {current['date']}，基准 {baseline}。仅相隔1天判每日黑马，排名只比较同频道/榜单/分类。"
    gaps = '未覆盖：' + '、'.join(missing) if missing else '所列频道和榜单均有数据，分类覆盖详见快照 targets。'
    potentials = [row for row in rows if row['potential']]
    potentials.sort(key=lambda row: (-(row.get('daily_reads_delta') or 0), -(row.get('rank_change') or 0), row['rank']))
    detail = sorted(rows, key=lambda row:(row['channel'],row['rank_type'],row['category'],row['rank']))
    terms, method = hotwords(rows)
    sheets = [
        ('今日黑马飙升榜', FIELDS, potentials, '字数≤300000 且（在读日增量≥20000 或 同分类榜跃升≥10位）'),
        ('全量榜单明细', FIELDS, detail, '全量指本次已采集范围，缺失字段留空。简介选中单元格可在编辑栏查看全文'),
        ('高频热词统计', [('word','热词',24),('books','覆盖作品数',18),('share','作品占比',16),('average_reads','已知在读均值',20),('examples','代表作品',100)], terms, method),
    ]
    for index, (name, fields, data, description) in enumerate(sheets,1):
        ws = wb.create_sheet(name)
        endcol = get_column_letter(len(fields)+1)
        ws.sheet_view.showGridLines = False
        ws.sheet_view.zoomScale = 90
        ws.sheet_properties.pageSetUpPr.fitToPage = True
        ws.column_dimensions['A'].width = 2.83203125
        ws['A2'] = 'x'
        ws['A2'].font = Font(name='Helvetica Neue',size=10,color='C9CED3')
        ws['B2'] = '番茄小说每日扫榜日报' + ('（演示）' if current.get('demo') else '')
        ws['B2'].font = Font(name='Helvetica Neue',size=14,color=dark,bold=True)
        ws.row_dimensions[2].height = 22
        for cells in ws.iter_rows(min_row=2,max_row=2,min_col=2,max_col=len(fields)+1):
            for cell in cells:
                cell.border = Border(bottom=Side(style='thin',color='B7C7D0'))
        ws['B3'] = name
        ws['B5'] = notes
        ws['B6'] = description + '。' + gaps
        # Long scope notes occupy their own wrapped row, not clipped narrow cells.
        note_end = 8 if index <= 2 else len(fields)+1
        ws.merge_cells(start_row=5,start_column=2,end_row=5,end_column=note_end)
        ws.merge_cells(start_row=6,start_column=2,end_row=6,end_column=note_end)
        ws.row_dimensions[5].height = 28
        ws.row_dimensions[6].height = 56 if index <= 2 else 28
        for rowno in (5,6):
            ws.cell(rowno,2).alignment = Alignment(wrap_text=True,vertical='center')
        for col, (key,label,width) in enumerate(fields,2):
            ws.cell(7,col,label)
            ws.column_dimensions[get_column_letter(col)].width = width
        for col in range(1,len(fields)+2):
            ws.column_dimensions[get_column_letter(col)].alignment = Alignment(vertical='center')
        tail_start = len(fields)+2
        tail_name = get_column_letter(tail_start)
        tail = ColumnDimension(ws,index=tail_name,min=tail_start,max=16384)
        tail.alignment = Alignment(vertical='center')
        ws.column_dimensions[tail_name] = tail
        ws.row_dimensions[7].height = 18
        for rowno, item in enumerate(data,8):
            maxlines = 1
            for col, (key,_,width) in enumerate(fields,2):
                value = item.get(key)
                if key == 'potential':
                    value = '是' if value else '否'
                elif key == 'rank_type':
                    value = RANKS.get(value,value)
                elif key == 'channel':
                    value = CHANNELS.get(value,value)
                elif key == 'tags':
                    value = '、'.join(value or [])
                elif key in dates and value:
                    value = date.fromisoformat(value)
                elif key == 'shelf_time' and value:
                    try:
                        value = datetime.fromisoformat(value).replace(tzinfo=None)
                    except ValueError:
                        pass
                if isinstance(value,str):
                    value = re.sub(r'[\x00-\x08\x0B\x0C\x0E-\x1F]', '', value)[:32767]
                cell = ws.cell(rowno,col,value)
                if isinstance(value,str):
                    cell.data_type = 's'  # Never execute a title/intro beginning with '='.
                cell.alignment = Alignment(horizontal='right' if key in numeric else 'left',vertical='center',wrap_text=key != 'intro')
                if key in numeric:
                    cell.number_format = '0.0%' if key == 'share' else '0.0' if key == 'rating' else '#,##0;[Red]-#,##0;0'
                if key in dates or (key == 'shelf_time' and isinstance(value,datetime)):
                    cell.number_format = 'yyyy-mm-dd'
                if key in ['url','source_url'] and isinstance(value,str) and value.startswith('https://fanqienovel.com/'):
                    cell.hyperlink = value
                    cell.font = Font(name='Helvetica Neue',size=10,color='0563C1',underline='single')
                if isinstance(value,str) and key != 'intro':
                    # CJK glyphs are roughly twice the width of Latin characters.
                    line_width = sum(2 if unicodedata.east_asian_width(c) in 'WF' else 1 for c in value)
                    maxlines = max(maxlines,math.ceil(line_width/max(1,width-2)) + value.count('\n'))
            ws.row_dimensions[rowno].height = min(409, max(14, maxlines*14))
        for row_cells in ws.iter_rows():
            for cell in row_cells:
                if cell.coordinate not in ['B2','A2'] and not cell.hyperlink:
                    cell.font = Font(name='Helvetica Neue',size=10,color='20262C')
                if cell.alignment.vertical != 'center':
                    cell.alignment = Alignment(horizontal=cell.alignment.horizontal,vertical='center',wrap_text=cell.alignment.wrap_text)
        for cell in ws[7][1:len(fields)+1]:
            cell.font = Font(name='Helvetica Neue',size=10,bold=True,color=dark)
            cell.fill = PatternFill('solid',fgColor=pale)
            cell.alignment = Alignment(horizontal='center',vertical='center')
        if data:
            table = Table(displayName=f'RadarTable{index}', ref=f'B7:{endcol}{len(data)+7}')
            table.tableStyleInfo = TableStyleInfo(name='TableStyleLight9',showRowStripes=False,showColumnStripes=False)
            ws.add_table(table)
            if index <= 2:
                ws.conditional_formatting.add(f'B8:{endcol}{len(data)+7}',FormulaRule(formula=['$B8="是"'],fill=PatternFill('solid',fgColor='FCE4D6'),font=Font(name='Helvetica Neue',size=10,bold=True,color=red)))
        else:
            ws['B8'] = '本次无符合条件的黑马' if index == 1 else '无可统计热词'
            ws['B8'].font = Font(name='Helvetica Neue',size=10,color='666666')
            ws['B8'].alignment = Alignment(horizontal='left',vertical='center')
        ws.freeze_panes = 'I8' if index <= 2 else 'D8'
        ws.auto_filter.ref = f'B7:{endcol}{max(8,len(data)+7)}'
        ws.page_setup.orientation = 'landscape'
        ws.page_setup.paperSize = ws.PAPERSIZE_A3
        ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
        ws.print_title_rows = '1:7'
        ws.print_options.horizontalCentered = False
        ws.page_margins.left = ws.page_margins.right = ws.page_margins.top = ws.page_margins.bottom = 0.25
        ws.print_area = f'B2:{endcol}{max(8,len(data)+7)}'
    wb.active = 0
    path.parent.mkdir(parents=True,exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix='report_',suffix='.xlsx',dir=path.parent)
    os.close(fd)
    try:
        wb.save(tmp)
        # Reopen the actual ZIP/XLSX to ensure sheets and exported row counts survive.
        check = load_workbook(tmp,read_only=True,data_only=False)
        if check.sheetnames != [sheet[0] for sheet in sheets]:
            raise RuntimeError('Excel 回读校验失败：工作表不匹配。')
        if check['全量榜单明细'].max_row != max(8,len(rows)+7):
            raise RuntimeError('Excel 回读校验失败：明细行数不匹配。')
        check.close()
        os.replace(tmp,path)
    finally:
        wb.close()
        if os.path.exists(tmp):
            os.unlink(tmp)
    return {'report':str(path),'snapshot_date':current['date'],'baseline_date':previous['date'] if previous else None,'rows':len(rows),'unique_books':len({identity(row) for row in rows}),'potential_rows':len(potentials),'potential_books':len({identity(row) for row in potentials}),'coverage':coverage,'hotword_method':method}


def report(args):
    current, previous = load_snapshots(args.data_dir,args.date)
    rows = compare(current,previous)
    path = args.report_dir / f"fanqie_daily_{current['date'].replace('-','')}.xlsx"
    summary = write_report(path,current,previous,rows)
    atomic_json(path.with_suffix('.summary.json'),summary)
    LOG.info('日报已生成：%s，黑马 %d 本',path,summary['potential_books'])
    print(json.dumps(summary,ensure_ascii=False,indent=2))
    return summary


def import_snapshots(args):
    grouped = defaultdict(list)
    manifests = defaultdict(list)
    seen = defaultdict(set)
    files = sorted(args.input_dir.glob('fanqie_*_ranks_*.json'))
    if not files:
        raise ValueError('输入目录没有 fanqie_*_ranks_*.json。')
    for path in files:
        match = FILENAME.fullmatch(path.name)
        if not match:
            continue
        channel, rank, stamp = match.groups()
        day = date_iso(stamp)
        payload = json.loads(path.read_text(encoding='utf-8-sig'))
        if payload.get('date') and date_iso(payload['date']) != day:
            raise ValueError(f'文件名与内容日期冲突：{path}')
        categories = payload.get('categories') or []
        if payload.get('books') is not None:
            if categories:
                raise ValueError(f'不能同时提供 categories 和 books，以免重复：{path}')
            bycat = defaultdict(list)
            for book in payload['books']:
                bycat[clean(book.get('category')) or '未分类'].append(book)
            categories = [{'name':name,'books':books} for name,books in bycat.items()]
        count = 0
        for cat in categories:
            meta = {'channel':channel,'rank_type':rank,'category':clean(cat.get('name')) or '未分类','category_id':clean(cat.get('id')),'source_url':clean(payload.get('source_url')),'source_file':path.name}
            for pos, raw in enumerate(cat.get('books') or [],1):
                row = normalize(raw,meta,pos)
                key = (scope(row),row['rank'])
                if key in seen[day] or not all(identity(row)):
                    raise ValueError(f'重复榜单名次或书名作者缺失：{path}')
                seen[day].add(key)
                grouped[day].append(row)
                count += 1
        if count == 0:
            raise ValueError(f'输入快照为空，未导入：{path}')
        manifests[day].append({'source_file':path.name,'rows':count})
    if not grouped:
        raise ValueError('没有符合支持命名约定的快照。')
    outputs = []
    for day, rows in sorted(grouped.items()):
        output = args.data_dir / f"daily_{day.replace('-','')}.json"
        if output.exists() and not args.replace:
            raise ValueError(f'快照已存在，未覆盖：{output}；确定导入数据完整后加 --replace。')
        outputs.append((output,{'schema_version':1,'date':day,'complete':True,'demo':False,'timezone':'Asia/Shanghai','capture_time_known':False,'source':{'mode':'import','rank_basis':'imported_json_unspecified'},'imports':manifests[day],'coverage':coverage_for(rows),'records':rows}))
    # Validate every input and collision before any write.
    for output, snapshot in outputs:
        atomic_json(output,snapshot)
        LOG.info('已导入：%s',output)


def demo(args):
    if any(args.data_dir.glob('daily_*.json')):
        raise ValueError('演示目录已有快照，请换一个空目录，以免混入真实数据。')
    current_day = date.fromisoformat(args.date) if args.date else datetime.now(CN_TZ).date()
    base = {'channel':'male','rank_type':'new','category':'都市脑洞','category_id':'262','source_url':'','rating':None,'favorites':None,'shelf_time':None,'tags':['系统','重生'],'intro':'重生后觉醒系统，从小人物逆袭。此条仅用于验证日报，不是真实作品。','url':'','book_id':'','status':'连载中','metadata_url':''}
    cases = [('演示：在读达标',15,5,50000,70000,300000),('演示：排名达标',25,15,80000,81000,180000),('演示：超字数不入选',18,1,40000,90000,300001),('演示：字数缺失不入选',20,2,30000,90000,None),('演示：在读下降',3,4,60000,40000,120000),('演示：新上榜',None,1,None,90000,100000)]
    for offset in (-1,0):
        rows = []
        for index,(title,oldrank,newrank,oldreads,newreads,words) in enumerate(cases):
            if offset == -1 and oldrank is None:
                continue
            # Separate categories allow small deterministic fixtures with source ranks.
            rows.append({**base,'title':title,'author':f'测试作者{index+1}','category':f'测试分类{index+1}','category_id':str(index+1),'rank':oldrank if offset == -1 else newrank,'reads':oldreads if offset == -1 else newreads,'word_count':words})
        day = (current_day+timedelta(days=offset)).isoformat()
        atomic_json(args.data_dir/f"daily_{day.replace('-','')}.json",{'schema_version':1,'date':day,'complete':True,'demo':True,'coverage':coverage_for(rows),'records':rows})
    return report(args)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest='command',required=True)
    for command in ['run','collect','report','import','demo']:
        p = sub.add_parser(command)
        p.add_argument('--data-dir',type=Path,default=BASE/'data')
        p.add_argument('--report-dir',type=Path,default=BASE/'reports')
        p.add_argument('--date',type=date_iso,help='report/import 不改源数据日期；demo 指定演示日期')
        p.add_argument('--require-full-coverage',action='store_true',help='缺少任一频道×榜单时，生成日报后返回退出码3')
        if command in ['run','collect']:
            p.add_argument('--limit',type=int,choices=range(1,31),default=30,metavar='1..30')
            p.add_argument('--sleep',type=float,default=1.0)
            p.add_argument('--timeout',type=int,default=20)
            p.add_argument('--retries',type=int,choices=range(0,4),default=2)
            p.add_argument('--details',choices=['all','short','none'],default='all')
            p.add_argument('--detail-top',type=int,choices=range(0,31),default=0,metavar='0..30',help='每榜仅对前 N 本补详情（0=关闭；与 --details none 搭配做折中增强）')
            p.add_argument('--channels',nargs='+',choices=list(CHANNELS),default=list(CHANNELS))
            p.add_argument('--ranks',nargs='+',choices=list(RANKS),default=list(RANKS))
            p.add_argument('--categories',nargs='*',default=[])
            p.add_argument('--extra-targets',type=Path)
            p.add_argument('--allow-partial',action='store_true',help='个别分类失败时仍发布其余数据（快照 complete=false，缺口记入 errors）')
        if command == 'import':
            p.add_argument('--input-dir',type=Path,required=True)
            p.add_argument('--replace',action='store_true')
    args = parser.parse_args(argv)
    if args.command == 'demo' and args.data_dir == BASE/'data':
        args.data_dir,args.report_dir = BASE/'demo/data',BASE/'demo/reports'
    args.data_dir,args.report_dir = args.data_dir.resolve(),args.report_dir.resolve()
    log_dir = args.data_dir.parent/'logs'
    log_dir.mkdir(parents=True,exist_ok=True)
    logging.basicConfig(level=logging.INFO,format='%(asctime)s %(levelname)s %(message)s',handlers=[logging.StreamHandler(),logging.FileHandler(log_dir/'daily.log',encoding='utf-8')])
    if hasattr(sys.stdout,'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8',errors='replace')
    try:
        if hasattr(args,'sleep') and (not math.isfinite(args.sleep) or args.sleep < 1 or args.timeout <= 0):
            raise ValueError('--sleep 至少1秒，--timeout 必须为正数。')
        if args.command in ['run','collect'] and args.date:
            raise ValueError('实时采集日期由北京时间确定，不能指定历史日期。')
        with task_lock(args.data_dir):
            result = None
            if args.command in ['run','collect']:
                collect(args)
            if args.command == 'import':
                import_snapshots(args)
            if args.command in ['run','report','import']:
                result = report(args)
            elif args.command == 'demo':
                result = demo(args)
            if args.require_full_coverage:
                coverage = result['coverage'] if result else load_snapshots(args.data_dir)[0]['coverage']
                if any(not entry['rows'] for entry in coverage):
                    LOG.error('所要求的9种频道×榜单组合存在缺口，详见日报/summary。')
                    return 3
        return 0
    except (Exception, KeyboardInterrupt) as error:
        LOG.error('%s',error,exc_info=not isinstance(error,(ValueError,RuntimeError,KeyboardInterrupt)))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
