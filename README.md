# VLR.gg VALORANT 选手数据爬虫

抓取 [vlr.gg/stats](https://www.vlr.gg/stats) 的选手统计数据，支持浏览器网页界面和命令行两种使用方式。

## 功能

- 按 Tier、Region、时间范围、攻防侧、位置、特工、地图、对手强度等条件筛选
- 支持多页抓取，内置 cookie 预热和翻页限速
- 自动补充「选手所属赛区」列，按队伍归属划分赛区，避免用选手国籍误判赛区
- 本地 Web 界面：选完条件点按钮抓取，表格查看并下载 CSV
- 零 Web 框架依赖，仅使用 Python 标准库 + `lxml`

## 文件说明

- `scraper.py`：抓取与解析核心，同时提供命令行入口
- `web_app.py`：本地 Web 界面
- `start_web.bat`：Windows 双击启动脚本
- `team_regions.json`：队伍缩写 → 所属赛区词典（已整理 VCT 2026 官方合作队伍）

## 使用方式

### 网页界面

Windows 下直接双击 `start_web.bat`，或手动运行：

```bash
python web_app.py
```

然后打开 <http://127.0.0.1:8000>。

### 命令行

```bash
python scraper.py --tier vct --region emea --span 90d
python scraper.py --agent jett raze --role duelist --side t
python scraper.py --map haven --min-rating 1500 --out haven.csv
python scraper.py --from 2026-01-01 --to 2026-06-30
```

常用参数：

- `--tier`：`vct`、`vcl`、`t3`、`gc`、`cg`、`off`
- `--region`：`americas`、`emea`、`pacific`、`china`、`intl`
- `--span`：`all`、`30d`、`60d`、`90d`、年份
- `--side`：`all`、`t`、`ct`
- `--agent`、`--role`、`--map`
- `--min-rounds`、`--min-rating`
- `--pages`、`--delay`、`--out`

## 队伍赛区词典

编辑 `team_regions.json`，把 `team_abbr`（队伍缩写）映射到赛区：

```json
{
  "LOUD": "americas",
  "KC": "emea",
  "PRX": "pacific",
  "DRG": "china"
}
```

赛区取值：`americas` / `emea` / `pacific` / `china` / `intl`。

词典中未收录的队伍，`team_region` 列会留空，抓取结束时也会提示还需要补充哪些队伍。网页版每次抓取都会重新读取词典，修改后不需要重启服务。

## 环境要求

- Python 3.10+
- `lxml`

```bash
pip install lxml
```

## 说明

- 仅用于公开数据的个人分析，请控制请求频率，礼貌抓取。
- 部分赛区或赛事在 vlr.gg 上尚未生成完整衍生数据（例如 Rating、KAST、ADR 等），对应列会留空，这是数据源本身的现状。
