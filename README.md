# Python 学习对照练习

一套可运行的 Python 练习代码，用于对照阅读 gitee 上的「码农架构」Python 教程仓库
（Day00–Day27 案例合集，2019 年，Python 3.7 + Django 2.1）。

原仓库是**阅读教材**，案例里留有不少 bug 与过时写法；这里的每份代码都针对某个具体
知识点重写或修复过，可以实际运行。原教程目录保持原样不修改。

## 文件清单

| 文件 | 对应知识点 / 原案例 | 内容 |
|---|---|---|
| `oop_demo.py` | 类、继承、抽象类、鸭子类型、dataclass、MRO、访问控制 | 7 段可运行示例，Java/C++ 对照写在注释里 |
| `pool_fixed.py` | Day02 `mysql_DBUtils.py` | 修复连接池 `__getConn()` 把 `__pool` 写成局部变量的 bug；配置从环境变量读 |
| `crawl_to_db.py` | Day04 `book_db.py` | 离线版「读取 → 解析 → 入库 → 查回」四步闭环，SQLite 入库 |
| `sample/*.html` | 同上 | 本地目录页 / 章节页素材，替代已失效的小说站 |
| `crawl_online.py` | Day11/12/17/20 迭代链 | 真网络版：分页、代理池轮转与摘除、超时重试、logging 分级、异常统计 |
| `tpl_demo.py` | Day16 模板层 | 独立启动 Django 模板引擎，演示继承、include、block、过滤器、URL 反向解析 |
| `tpl/*.html` | 同上 | Day16 `templates/` 的精简修复版（`{% load staticfiles %}` → `{% load static %}`） |
| `day16_blog/` | Day16 `Open-ITBlog` | 适配 Django 6 并修完 3 组 bug 的可运行博客，含中间件对照与验证脚本 |
| `bookctl.py` | 第 4/5 周综合练习 | 把爬虫、代理池、重试、logging、SQLite/MySQL 参数化入库串成完整 CLI 工具 |
| `schema_mysql.sql` | 同上 | MySQL 建表脚本，供具备 CREATE 权限的账号手工执行 |
| `redis_proxy_pool.py` | Day24 `Predis.py`/`redis.py`/`spider.py` | 现代 redis-py 对照：连接池单例、ZSET 代理池与失败摘除、废弃 `hmset` 替换 |
| `cv_face_detect.py` | Day09 五份人脸/视频脚本 | 面向 `FaceDetector` 接口：YuNet ONNX + Haar 兼容层、边界安全裁剪、无头视频统计 |
| `cv_plate_locator.py` | Day21 `car/car.py` | 向量化蓝牌掩码（修 uint8 溢出）、`np.intp`、四顶点排序与透视校正 |
| `bookctl_api.py` | 第 8 周工程收口 | 纯标准库 `ThreadingHTTPServer` 把 `bookctl` 暴露成 REST 查询接口（含 token 保护） |
| `bookctl_scheduler.py` | 第 9 周工程收口 | 纯标准库 cron / 固定间隔调度：`Trigger` 接口、`Scheduler` 时钟注入、不补拍、不重叠 |
| `cv_onnx_detect.py` | 第 10 周现代 CV 方案 | 统一 `OnnxDetector` 接口 + OpenCV Zoo 三款 ONNX：YuNet 人脸 / LPD-YuNet 车牌 / YOLOX_s |
| `ppocr_ocr.py` | 第 11 周 PaddleOCR 现代版 | PP-OCRv4 DBNet 文本检测 + CTC 识别（`cv2.dnn` 推理，含 6625 类字符表对齐） |
| `plate_ocr_pipeline.py` | 第 11 周检测+识别闭环 | LPD-YuNet 车牌四角点 → 透视拉正 → PP-OCRv4 识别，附 `--mode both` 通用 OCR 对照 |
| `plate_ledger.py` | 第 12 周工程收口 | OCR → 通行台账桥接层：规范化车牌、批量目录识别、低分过滤、延迟导入 cv2 |
| `camera_distances.json` | 第 15 周轨迹校验 | 教学示例卡口距离/经纬度配置（虚构数据，实际部署需替换） |
| `alert_notify.py` | 第 16 周告警通知 | 纯标准库 `Notifier` 接口：日志 / Webhook / SMTP 邮件三通道与凭据环境变量化 |
| `plate_health.py` | 第 17 周设备健康监控 | 按卡口统计抓拍活跃度、静默时长、识别低分率并生成分级告警 |
| `tests/` | 全部练习 | pytest 测试套件，196 个用例 |

## 环境

Python 3.14 虚拟环境，主要依赖：

```
pip install requests beautifulsoup4 pymysql DBUtils Django markdown redis numpy opencv-python-headless
```

`sqlite3`、`os`、`logging`、`dataclasses`、`abc`、`urllib.parse` 均为标准库。
本机 `.venv` 装的是 `opencv-python==5.1.0.95` + `numpy==2.5.5`；CI 用 `opencv-python-headless` 免 GUI。

## 运行

在项目根目录执行（Windows / Git Bash 写法）：

```bash
.venv/Scripts/python.exe practice/oop_demo.py
.venv/Scripts/python.exe practice/tpl_demo.py
.venv/Scripts/python.exe practice/crawl_online.py
```

`crawl_to_db.py` 与 `pool_fixed.py` 的 MySQL 验证段需要密码，通过环境变量注入，
**不写入任何文件**：

```bash
MALL_DB_PASSWORD='<你的数据库密码>' .venv/Scripts/python.exe practice/pool_fixed.py
MALL_DB_PASSWORD='<你的数据库密码>' .venv/Scripts/python.exe practice/crawl_to_db.py
```

不设置该变量时，离线闭环与模板演示仍可正常运行，MySQL 段会自动跳过。

可选环境变量：`MALL_DB_HOST`、`MALL_DB_PORT`、`MALL_DB_USER`、`MALL_DB_NAME`、
`PROXY_LIST`（逗号分隔的代理列表，供 `crawl_online.py` 与 `bookctl.py` 使用）、
`MALL_REDIS_HOST` / `MALL_REDIS_PORT` / `MALL_REDIS_DB` / `MALL_REDIS_PASSWORD`、
`BOOKCTL_PROXY_BACKEND`（`env` 或 `redis`）。

### 综合工具 `bookctl.py`

```bash
# 无网络也能跑的内置样例
.venv/Scripts/python.exe practice/bookctl.py --db /tmp/books.db crawl --offline
.venv/Scripts/python.exe practice/bookctl.py --db /tmp/books.db list --min-price 50 --order price
.venv/Scripts/python.exe practice/bookctl.py --db /tmp/books.db search history
.venv/Scripts/python.exe practice/bookctl.py --db /tmp/books.db stats
.venv/Scripts/python.exe practice/bookctl.py --db /tmp/books.db export --format json

# 真网络抓取（books.toscrape.com 沙盒站，支持分页、代理、超时重试）
.venv/Scripts/python.exe practice/bookctl.py crawl --pages 2 --limit 10
PROXY_LIST='1.1.1.1:8080,2.2.2.2:8080' .venv/Scripts/python.exe practice/bookctl.py crawl --limit 5

# MySQL 后端（复用 pool_fixed.MyPymysqlPool 连接池，凭据走 MALL_DB_* 环境变量）
MALL_DB_PASSWORD='<密码>' .venv/Scripts/python.exe practice/bookctl.py --backend mysql crawl --offline
MALL_DB_PASSWORD='<密码>' BOOKCTL_DB_BACKEND=mysql .venv/Scripts/python.exe practice/bookctl.py stats
```

MySQL 后端会自动建 `books` 与 `plate_passages` 两张表；若账号无 CREATE 权限，
可先用有权限的账号执行 `schema_mysql.sql`，再设 `BOOKCTL_MYSQL_SKIP_DDL=1` 跳过自动建表。
连接参数来自 `MALL_DB_HOST` / `MALL_DB_PORT` / `MALL_DB_USER` / `MALL_DB_PASSWORD` / `MALL_DB_NAME`。

### 第 6 周：Day24 Redis 现代版对照

`redis_proxy_pool.py` 把 `Day24` 三份过时代码重写成 redis-py 8.x 写法：去掉硬编码内网 IP
与明文密码（改 `MALL_REDIS_*` 环境变量）、类属性 `_pool` 连接池单例复用、明确返回 client、
用 `hset(mapping=...)` 替代已移除的 `hmset`，并用 **ZSET 存失败次数 + SET 存黑名单**
实现可跨进程共享的代理池。对照 Java ≈ `LettuceConnectionFactory` + `ZSetOperations`。

```bash
.venv/Scripts/python.exe practice/redis_proxy_pool.py probe     # 探测本机 Redis
.venv/Scripts/python.exe practice/redis_proxy_pool.py demo      # 5 种数据结构现代 API
.venv/Scripts/python.exe practice/redis_proxy_pool.py add 1.2.3.4:8080,5.6.7.8:80
.venv/Scripts/python.exe practice/redis_proxy_pool.py list
.venv/Scripts/python.exe practice/redis_proxy_pool.py mark-failed 1.2.3.4:8080
.venv/Scripts/python.exe practice/redis_proxy_pool.py restore 1.2.3.4:8080
```

代理池已接入 `bookctl.py`，抓取失败会把健康度回写 Redis：

```bash
.venv/Scripts/python.exe practice/bookctl.py crawl --proxy-backend redis --limit 10
# 或 BOOKCTL_PROXY_BACKEND=redis
```

本机未启动 Redis 时 `probe` 会打印明确诊断并以退出码 1 结束；测试用内存假客户端离线覆盖。

### 第 7 周：Day09 / Day21 OpenCV 现代版对照

本机环境 **OpenCV 5.1 + NumPy 2.5**，两份原代码都能直接复现硬故障：

- Day09：`cv2.CascadeClassifier` 已被 OpenCV 5 移除 → `AttributeError`
- Day21：`np.int0` 已被 NumPy 2.0 移除 → `AttributeError`；同时原逐像素
  `(uint8(H)-115)**2` 触发 `RuntimeWarning: overflow`，H=90 这类非蓝色会被双重溢出误判

`cv_plate_locator.py` 把 480×640 双重 Python 循环改为 int16 向量化掩码，**实测 545ms → 2.5ms（约 220×）**：
形态学去噪 → `boundingRect` 打分（先判 `h>0`，空轮廓返回 None）→ `cv2.boxPoints().astype(np.intp)`
→ 四顶点按 `(x+y)`/`(x-y)` 排序 → `getPerspectiveTransform` 拉正到 440×140。
在 `Day21/car/img/` 5 张真实素材上 3 张命中（0/3/4），1 号蓝牌泛紫、5 号黑牌不命中；
若盲目放宽红通道阈值到 `r<80` 会 5 张全"命中"，但 5 号实为地面蓝色误检——这是阈值调参的典型权衡。

```bash
.venv/Scripts/python.exe practice/cv_plate_locator.py --output-dir /tmp/plate
.venv/Scripts/python.exe practice/cv_plate_locator.py --image Day21/car/img/0.jpg
```

`cv_face_detect.py` 定义 `FaceDetector` 接口（对照 Java `interface`），业务层不依赖具体检测器：
`YuNetDetector` 用 OpenCV Zoo 的 ONNX 模型（需 `--model` 指向
`face_detection_yunet_2023mar.onnx`，缺失时给出下载地址与明确报错），`CascadeDetector`
保留作 OpenCV 4.x 兼容层；`pad_crop()` 修负索引越界，统一 OpenCV BGR 绘制，视频扫描带
`try/finally` 释放且不依赖 GUI，测试可注入假检测器离线跑通图片与视频全链路。

```bash
.venv/Scripts/python.exe practice/cv_face_detect.py --backend yunet --model <yuNet.onnx> --image Day09/images/heying.jpg
```

### 第 8 周：bookctl HTTP 查询接口

`bookctl_api.py`（纯标准库，零新依赖）把 CLI 的查询与抓取能力包成 REST 服务，
对照 Java Spring MVC 的 `@RestController` + `@RequestParam` + 统一 JSON 异常响应：

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/health`、`/stats` | 健康检查、价格/分类统计 |
| GET | `/books` | `category` / `min_price` / `max_price` / `order` / `limit` / `offset`（order 白名单） |
| GET | `/books/search?q=...` | 标题/简介/分类关键词检索 |
| GET | `/books/<id>` | 单本详情，不存在 404 |
| POST | `/crawl` | 触发抓取入库，需 `X-API-Key` 匹配 `BOOKCTL_API_TOKEN`；未配置则禁用写操作 |

默认只监听 `127.0.0.1`，SQL 全部沿用参数化占位符与排序白名单，token 用 `hmac.compare_digest` 比对。

```bash
BOOKCTL_API_TOKEN='local-secret' .venv/Scripts/python.exe practice/bookctl_api.py --port 8000
curl "http://127.0.0.1:8000/books?min_price=50&order=price&limit=10"
curl -H 'X-API-Key: local-secret' -H 'Content-Type: application/json' \
     -d '{"offline": true}' http://127.0.0.1:8000/crawl
```

同时给 `BookStore` / `MysqlBookStore` 补了统一签名的 `get_by_id()`，双后端查询能力对齐。

### 第 9 周：bookctl 定时抓取调度

`bookctl_scheduler.py`（纯标准库，零新依赖）用抽象 `Trigger` 接口 + `Scheduler` 把抓取变成定时任务，
对照 Java Quartz `Trigger` / Spring `@Scheduled(cron=...)` / `@Scheduled(fixedDelay=...)`：

| 触发方式 | 参数 | 语义 |
|---|---|---|
| 5 字段 cron | `--cron "分 时 日 月 周"` | 对齐整分钟；周日=0，也支持 `MON-FRI` / `JAN`；日与周同时非 `*` 时按 Vixie cron 的 OR 语义 |
| 固定间隔 | `--every 秒` | 距上次**完成**时刻重新计时（fixedDelay），调度暂停期间不补跑历史任务 |

共同保证：单进程 `threading.Lock` 防任务重叠；单次异常记录进运行历史，不杀死调度循环；
`--dry-run` 预览未来 5 次触发；`--max-runs` 限定次数便于短测；`Scheduler(clock=...)` 可注入假时钟做离线测试。

```bash
# 预览 cron 触发时刻（不联网、不入库）
.venv/Scripts/python.exe practice/bookctl_scheduler.py --cron "0 8 * * MON-FRI" --dry-run

# 每 30 秒抓一次（离线样例演示用 --offline --max-runs 2）
.venv/Scripts/python.exe practice/bookctl_scheduler.py --every 30 --pages 2 --limit 20
.venv/Scripts/python.exe practice/bookctl_scheduler.py --every 0.05 --offline --db /tmp/s.db --max-runs 2

# 工作日每天 8:00 定时抓取；Ctrl+C 优雅退出
.venv/Scripts/python.exe practice/bookctl_scheduler.py --cron "0 8 * * MON-FRI" --backend mysql
```

### 第 10 周：ONNX 现代目标检测（人脸 / 车牌 / YOLO）

Day09 的 Haar 级联在 OpenCV 5 已移除，Day21 的 HSV 蓝色阈值依赖颜色与光照。
`cv_onnx_detect.py` 用一套 `OnnxDetector` 抽象接口（对照 Java `Detector` 接口 /
Ultralytics `YOLO.predict()`）统一封装 **预处理 → ONNX 推理 → 解码/NMS → 绘制**，
换场景只换模型，业务代码不动。模型下载自 OpenCV Zoo（Apache-2.0），
放在 `practice/models/` 且**不进 git**（39 MB）：

```bash
.venv/Scripts/python.exe practice/cv_onnx_detect.py --list-models
.venv/Scripts/python.exe practice/cv_onnx_detect.py --task face --download \
    --image Day09/images/heying.jpg --output /tmp/face.jpg
.venv/Scripts/python.exe practice/cv_onnx_detect.py --task plate --download \
    --image Day21/car/img/3.jpg --json
.venv/Scripts/python.exe practice/cv_onnx_detect.py --task yolo --download \
    --image Day21/car/img/0.jpg --confidence 0.7 --label-filter car
```

| task | 模型 | 大小 | 真机实测（OpenCV 5.1 CPU） |
|---|---|---|---|
| `face` | YuNet 2026may（动态输入，适配 OpenCV 5.x） | 225 KB | `heying.jpg` 检出 5 张脸 + 5 关键点，**6.6 ms/张** |
| `plate` | LPD-YuNet（中国车牌四角点） | 4.0 MB | `Day21/car/img/` 5 张命中 4 张（0/3/4/5），**68.9 ms/张** |
| `yolo` | YOLOX_s（COCO 80 类，anchor-free） | 35 MB | `0.jpg` 0.7 阈值检出 3 辆车（最高 0.92），**109.4 ms/张** |

与传统方案真机对照（同为 `Day21/car/img/` 5 张）：HSV 阈值 **11.3 ms/张命中 3 张**
（0/3/4，漏黑牌 5 号与泛紫 1 号），LPD-YuNet 慢约 6× 但多命中黑牌、不依赖颜色。
两个值得记的坑：OpenCV 5.x 的 ONNX 引擎要求动态 H/W 维度（故用 `2026may` 版而非 `2023mar`）；
OpenCV Zoo 导出的 YOLOX ONNX **已把 /255 与 mean/std 融合进图内**，再手动归一化会让最高分从 0.92 掉到 0.13。

### 第 11 周：PaddleOCR 检测 + 识别闭环

为什么没有 `pip install paddleocr`：Python 3.14 无官方 `paddlepaddle` wheel；paddleocr 3.x
还会顺带装 `opencv-contrib-python 4.10` 与 `numpy 2.3`，覆盖本环境已验证的
OpenCV 5.1 / NumPy 2.5。因此直接用 PaddleOCR 官方权重经 RapidOCR 导出的
**PP-OCRv4 ONNX（Apache-2.0）**，用 `cv2.dnn` 跑通同样的两阶段流程：

    DBNet 文本检测 → 四点透视拉正 → SVTR/CTC 文本识别

只提交 26 KB 的字典 `models/ch_PP-OCR_keys_v1.txt`，15 MB 的 ONNX 仍不进 git，
`--download` 一键拉取：

```bash
# 通用中英文文字检测 + 识别
.venv/Scripts/python.exe practice/ppocr_ocr.py --download --image Day21/car/img/3.jpg --json

# 车牌检测+识别闭环（LPD-YuNet → 拉正 → PP-OCRv4 rec）
.venv/Scripts/python.exe practice/plate_ocr_pipeline.py --mode plate --download \
    --image Day21/car/img/0.jpg --min-text-score 0.5 --output /tmp/plate_ocr.jpg

# 与通用 DBNet 链路对照
.venv/Scripts/python.exe practice/plate_ocr_pipeline.py --mode both --image Day21/car/img/3.jpg
```

真机对照（`Day21/car/img/`，识别分数均为 PP-OCRv4 rec 输出）：

| 图片 | 车牌目视 | 专用检测 + rec 闭环 | 通用 DBNet + rec | 传统 HSV 方案 |
|---|---|---|---|---|
| `0.jpg` | 苏C·LL866 | **苏C·LL866 (0.934)** | 未识别 | 命中蓝牌 |
| `3.jpg` | 黑E·99999 | **黑E99999 (0.924)** | 里E·9999 (0.802) | 命中蓝牌 |
| `4.jpg` | 苏A-2396V | **苏A-2396V (0.873)** | 未识别 | 命中蓝牌 |
| `5.jpg` | 鲁A88888（黑牌） | **鲁A88888 (0.998)** | 净Q99999 (0.515) | 漏检 |

两个关键坑：**① rec 输出 6625 类而字典仅 6623 行**，实测 blank 在索引 0，字符表为
`[""] + keys(6623) + [""]`，若直接用 keys 索引会整体错位把「黑E·99999」解成「霰懦：旺旺旺旺旺」；
**② DBNet 四点排序**用 `x+y` 找 tl/br 后，剩下两点 x 较小的是 `bl`、较大的是 `tr`，
写反会让透视拉正旋转 90° 而识别归零。

### 第 12 周：车牌通行台账（OCR → 数据层闭环）

`bookctl.py` 新增 `plate_passages` 表与 4 个子命令，`plate_ledger.py` 负责把
第 11 周的识别结果转成 `PlatePassage` 记录。SQLite / MySQL 双后端沿用同一套
参数化 SQL、ORDER BY 白名单与 1142 权限诊断；`books` 与 `plate_passages` 共存于同一数据库。

- **规范化**：`normalize_plate()` 把全角转半角、去掉 `·`/`-`/空格并转大写，入库与检索共用
  （`plate_no` 用于检索统计，`plate_display` 保留 OCR 原始输出）。
- **幂等键**：`(plate_no, camera, image_path)`——重复识别同一张照片不重复记账；
  同一车牌换卡口或换照片则是多次通行，各自入库。
- **噪声过滤**：`--min-text-score` 默认 0.3，`capture_paths()` 与 pipeline 双重过滤。
- **延迟导入**：只有 `plate-capture` 才加载 `cv2` 与 ONNX 模型，纯查台账不需要装 OpenCV。

```bash
# 单张 / 整个目录识别入库，标注卡口
.venv/Scripts/python.exe practice/bookctl.py --db /tmp/ledger.db plate-capture \
    --image Day21/car/img/0.jpg --camera 东门
.venv/Scripts/python.exe practice/bookctl.py --db /tmp/ledger.db plate-capture \
    --dir Day21/car/img --camera 东门 --min-text-score 0.3

# 查询（带不带分隔符都能命中）、统计、导出
.venv/Scripts/python.exe practice/bookctl.py --db /tmp/ledger.db plate-list --plate "苏C·LL866" --order newest
.venv/Scripts/python.exe practice/bookctl.py --db /tmp/ledger.db plate-list --camera 东门 --limit 50
.venv/Scripts/python.exe practice/bookctl.py --db /tmp/ledger.db plate-stats
.venv/Scripts/python.exe practice/bookctl.py --db /tmp/ledger.db plate-export --format csv --output /tmp/passages.csv

# MySQL 后端只需加 --backend mysql（需有 CREATE 权限或已执行 schema_mysql.sql）
MALL_DB_PASSWORD='<密码>' .venv/Scripts/python.exe practice/bookctl.py --backend mysql plate-stats
```

真机验证：`Day21/car/img/` 5 张批量入库 4 条（噪声框「电」被 0.3 阈值过滤），
重复执行仍为 4 条；`--plate "苏C·LL866"` 命中「苏C·LL866 (rec=0.933)」。

### 第 12 周续：定时巡检卡口截图并自动入库

`plate_ledger.PlateWatcher` 做增量巡检：用 `路径 -> (文件大小, mtime_ns)` 记住已处理截图，
**只对新出现或内容变过的图片跑 ONNX**，避免每轮重复推理；未识别出车牌的图也记为已处理，
防止空图持续烧 CPU。状态默认在内存中，传 `--watch-state` 可落盘 JSON，服务重启后也不重扫历史；
即便状态丢失，台账的 `(plate_no, camera, image_path)` 幂等键仍保证不重复记账。

`bookctl_scheduler.py` 新增 `--watch-dir` 切换到巡检模式（复用同一套 cron / 固定间隔触发器）：

```bash
# 每 60 秒巡检一次卡口目录，自动识别新截图并写入台账
.venv/Scripts/python.exe practice/bookctl_scheduler.py \
    --every 60 --watch-dir ./gate_shots --camera 东门 \
    --db /tmp/ledger.db --watch-state /tmp/watcher.json

# 巡检发现瞬移时自动推送 Webhook（按异常指纹去重，同一异常只报一次）
.venv/Scripts/python.exe practice/bookctl_scheduler.py \
    --every 60 --watch-dir ./gate_shots --camera 西门 --direction out \
    --alert-webhook "$ALERT_WEBHOOK_URL" --alert-token "$ALERT_WEBHOOK_TOKEN"

# 工作日 8:00~18:00 每 5 分钟巡检一次；--dry-run 可先预览触发时刻
.venv/Scripts/python.exe practice/bookctl_scheduler.py \
    --cron "*/5 8-18 * * MON-FRI" --watch-dir ./gate_shots --camera 东门 \
    --watch-state ./watcher.json --min-text-score 0.3

# 短测 3 轮（首轮识别 5 张入库 4 条，后两轮 0 新图）
.venv/Scripts/python.exe practice/bookctl_scheduler.py \
    --every 0.05 --watch-dir Day21/car/img --camera 东门 \
    --db /tmp/ledger.db --max-runs 3
```

`--offline` 与 `--watch-dir` 互斥；巡检结果直接用 `bookctl.py plate-list / plate-stats / plate-export` 查看。

### 第 13 周：出入场配对与停留时长统计

台账新增 `direction` 字段（`in` / `out` / 空），SQLite 与 MySQL 都会在打开旧库时自动补列，
历史记录不丢。`plate-capture` / 定时巡检 / `plate-list` 均支持 `--direction in|out`；
新命令 `plate-pairs` 把记录配成「入场 → 出场」对并统计停留时长：

- 显式 `direction` 优先，按栈配对（一次 `out` 与最近的 `in` 匹配）；
- 未标方向的旧记录按该车牌时间顺序奇偶交替（0/2/4… 入场，1/3/5… 出场），完全兼容旧台账；
- 未配对记录区分 `still_inside`（当前在场）、`orphan_exit`（无入场记录的出场）、
  `time_reversed` / `bad_timestamp`（异常），不会算出负停留时长。

```bash
# 入场 / 出场分别标注方向（同一张图换成不同路径即视为不同照片）
.venv/Scripts/python.exe practice/bookctl.py --db /tmp/ledger.db plate-capture \
    --image /tmp/gate_in.jpg --camera 东门 --direction in
.venv/Scripts/python.exe practice/bookctl.py --db /tmp/ledger.db plate-capture \
    --image /tmp/gate_out.jpg --camera 东门 --direction out

# 查看配对明细、停留时长、当前在场车牌
.venv/Scripts/python.exe practice/bookctl.py --db /tmp/ledger.db plate-pairs
.venv/Scripts/python.exe practice/bookctl.py --db /tmp/ledger.db plate-pairs \
    --camera 东门 --format json --output /tmp/pairs.json

# 定时巡检也可统一标注方向（例如入口卡口）
.venv/Scripts/python.exe practice/bookctl_scheduler.py \
    --every 60 --watch-dir ./gate_in --camera 东门 --direction in --watch-state ./in.json
```

真机验证：`Day21/car/img/0.jpg` 复制成入场/出场两张，OCR 均识别「苏C·LL866 (0.933)」，
`plate-pairs` 输出 1 对完整通行与停留时长；`--format json` 给出 `pairs` / `unmatched` / `summary` 三段结构。

### 第 14 周：多卡口轨迹追踪

`plate-trace` 把同一车牌的记录按时间串成完整轨迹，保留全部节点（含中间卡口与落单记录），
与 `plate-pairs` 的「入场→出场消费式配对」互补：

- **轨迹级 `--camera` 过滤**：只保留经过该卡口的轨迹，但**不裁剪轨迹里的其他节点**，
  否则查「西门」会把「东门 → 西门 → 北门」截成孤立一点；
- `--min-cameras N` 限定至少经过 N 个不同卡口，便于直接筛跨卡口轨迹；
- 逐节点输出距上一卡口的耗时 `gap_sec`、方向，并汇总路线、跨度、跨卡口数、热点卡口；
- 时间非法时 `gap_sec` / `span_sec` 记为 `None`，不中断轨迹构建。

```bash
# 查看所有跨卡口轨迹
.venv/Scripts/python.exe practice/bookctl.py --db /tmp/ledger.db plate-trace --min-cameras 2

# 只看经过西门的车，但仍显示其完整路线（东门 -> 西门 -> 北门）
.venv/Scripts/python.exe practice/bookctl.py --db /tmp/ledger.db plate-trace --camera 西门

# JSON 导出 / 按车牌检索
.venv/Scripts/python.exe practice/bookctl.py --db /tmp/ledger.db plate-trace \
    --plate "苏C·LL866" --format json --output /tmp/traces.json
```

真机三卡口验证：`0.jpg` 复制三份分别在东门(in)、西门(out)、北门(in) 入库，
`plate-trace` 输出「东门 → 西门 → 北门」3 卡口轨迹与逐段间隔。

### 第 15 周：时空一致性校验（识别瞬移/套牌嫌疑）

`plate-trace --check` 对轨迹中相邻卡口做「距离 ÷ 耗时」校验，异常单独列在 `checks` 段：

- 距离来源优先精确路网距离 `distances`（支持反向自动查询），否则由卡口经纬度
  `cameras` 用 **Haversine 大圆距离 × 绕行系数**（默认 1.3）估算；
- 判定 `teleport`（平均速度 > `--max-speed`，默认 180 km/h）、`too_slow`
  （< `--min-speed`，默认 1 km/h）、`bad_interval`（时间缺失或倒挂）、
  `unknown_segment`（未配置两卡口距离）；先判时间间隔再查距离。
- 仓库自带 `camera_distances.json` **仅为教学示例（虚构坐标/距离）**，实际部署请替换为真实路网数据。

```bash
# 使用默认示例配置；省略 --distances 时自动加载同目录 camera_distances.json
.venv/Scripts/python.exe practice/bookctl.py --db /tmp/ledger.db plate-trace --check

# 自定义距离配置与速度阈值
.venv/Scripts/python.exe practice/bookctl.py --db /tmp/ledger.db plate-trace --check \
    --distances ./my_gates.json --max-speed 120 --min-speed 5 --road-factor 1.4 \
    --format json --output /tmp/audit.json
```

真机演示（三卡口 3 秒内连拍）：检出 `[teleport] 东门 -> 西门 3.5km / 1s = 12600km/h`
与 `[teleport] 西门 -> 北门 14.0km / 2s = 25200km/h`，即典型的「同一车牌不可能这么快」告警。

### 第 16 周：告警通知渠道与巡检自动推送

`alert_notify.py` 用统一 `Notifier` 接口（对照 Java `NotificationService`）分发 `Alert`：

| 通道 | 触发方式 | 说明 |
|---|---|---|
| `LogNotifier` | 默认 | 写日志，零外部依赖 |
| `WebhookNotifier` | `--webhook` / `ALERT_WEBHOOK_URL` | POST JSON，可带 `Authorization: Bearer <token>` |
| `EmailNotifier` | `--email` + `--smtp-host` | SMTP/STARTTLS，凭据只走 `ALERT_SMTP_*` 环境变量 |
| `DryRunNotifier` | `--dry-run` | 只构造告警与载荷，不发送 |

`bookctl.py plate-alert` 把轨迹校验结果转成按严重级别（`critical` / `warning`）分类的告警：
`teleport`、`bad_interval` 为 critical，`too_slow`、`unknown_segment` 为 warning。

```bash
# 预览告警载荷（不发送）
.venv/Scripts/python.exe practice/bookctl.py --db /tmp/ledger.db plate-alert --dry-run

# 只把 critical 告警推到 Webhook
ALERT_WEBHOOK_URL='https://...' ALERT_WEBHOOK_TOKEN='xxx' \
    .venv/Scripts/python.exe practice/bookctl.py --db /tmp/ledger.db plate-alert --min-severity critical

# 邮件通知
ALERT_SMTP_HOST=smtp.example.com ALERT_SMTP_USER=bot ALERT_SMTP_PASSWORD='<密码>' \
    .venv/Scripts/python.exe practice/bookctl.py --db /tmp/ledger.db plate-alert \
    --email ops@example.com --email-from bot@example.com
```

定时巡检加 `--alert-webhook` 后形成「巡检 → OCR → 入库 → 轨迹校验 → 告警」闭环，
按 `(车牌, 原因, 起止卡口, 间隔, 速度)` 指纹去重，同一异常只推送一次。
真机验证：东门 seed 记录 + 西门新截图触发 12600 km/h 瞬移，2 轮巡检共收到 1 次 Webhook 推送。

### 第 17 周：卡口设备健康监控

`plate_health.py` 按卡口聚合台账，识别设备故障与识别质量退化，复用 `alert_notify` 分发：

| 判定 | 级别 | 默认阈值 |
|---|---|---|
| `camera_silence` 长时间无抓拍 | critical | 静默 > 24h |
| `low_recognition_quality` 低分率过高 | warning | 样本 ≥ 3 且 `rec_score < 0.7` 占比 ≥ 50% |
| `unlabeled_camera` 卡口未标注 | warning | `camera` 为空 |

```bash
# 查看各卡口健康状态（离线复现历史时间点用 --now）
.venv/Scripts/python.exe practice/bookctl.py --db /tmp/ledger.db plate-health --dry-run
.venv/Scripts/python.exe practice/bookctl.py --db /tmp/ledger.db plate-health \
    --now 2026-12-29T19:00:00 --silence-hours 12 --low-score 0.8 --min-passages 5

# 只把 critical 告警推到 Webhook
ALERT_WEBHOOK_URL='https://...' .venv/Scripts/python.exe practice/bookctl.py \
    --db /tmp/ledger.db plate-health --min-severity critical --format json --output /tmp/health.json
```

真机演示：东门 3 条 2 天前的低分抓拍（均分 0.450、低分率 100%、静默 48h）判为
`critical + warning`，西门正常判为 `ok`。

## 测试

```bash
cd practice
../.venv/Scripts/python.exe -m pytest -v
```

196 个用例，覆盖全部练习、`bookctl.py` 双后端与通行台账/出入场配对/多卡口轨迹/时空校验/告警通知/设备健康、HTTP API 与定时调度/巡检、
Redis 代理池、OpenCV/ONNX 与 PaddleOCR 检测+识别闭环、博客适配版，**不依赖网络、MySQL/Redis 服务、
GUI、摄像头、仓库外教学素材或外部凭据**（真机集成测试仅在本地有 ONNX 与样本图片时运行，CI 自动跳过）：

| 测试文件 | 覆盖内容 | 隔离手段 |
|---|---|---|
| `test_oop_demo.py` | 继承、ABC 契约、鸭子类型、dataclass、MRO、名称改写 | 直接 import |
| `test_pool_fixed.py` | 环境变量配置、`__pool` 类属性复用（回归 Day02 bug） | 假 `PooledDB` 替换，离线验证池只建一次 |
| `test_crawl_to_db.py` | 目录解析、`\xa0` 替换、SQLite 闭环与可重复运行 | `DB_FILE` 指向 `tmp_path` |
| `test_crawl_online.py` | 代理池轮转/摘除/环境变量、重试与异常统计 | monkeypatch `session.get` |
| `test_tpl_demo.py` | 模板继承、过滤器、URL 反向解析、`staticfiles` 报错 | 子进程（隔离 `settings.configure`） |
| `test_bookctl.py` | `bookctl` 代理池、解析、重试、幂等入库、5 个子命令端到端 | `tmp_path` + monkeypatch |
| `test_mysql_backend.py` | MySQL 后端方言 `%(name)s` / `ON DUPLICATE KEY`、ORDER BY 白名单、1142 权限诊断 | 假 `PooledDB` 离线验证 |
| `test_redis_proxy_pool.py` | 连接池复用、环境变量凭据、现代 API（无 `hmset`）、ZSET 代理池、`bookctl` 回写 | 内存假 Redis 客户端（不提供 `hmset`） |
| `test_cv_modern.py` | uint8 溢出修复、向量化掩码、真车牌定位、四顶点排序、人脸接口/裁剪/图片与视频链路 | 合成图 + 临时 AVI + 假检测器 |
| `test_cv_onnx_detect.py` | letterbox 比例、prior/anchor-free 解码、NMS 与置信度过滤、CLI；模型存在时跑 3 个真机检测 | 合成张量 + 真机模型（可选跳过） |
| `test_ppocr_ocr.py` | 6625 字符表对齐、CTC greedy、四点排序与透视、蓝牌/黑牌闭环识别、CLI `--json`+`--output` | 合成张量 + 真机模型（可选跳过） |
| `test_plate_ledger.py` | 车牌规范化、台账幂等与多次通行、过滤/排序白名单、MySQL 方言与 1142、OCR 桥接、增量巡检状态与调度器集成、真机闭环与 CLI | 假 pipeline + 假 `PooledDB` + 合成图 + 真机模型（可选跳过） |
| `test_plate_pairs.py` | 交替/显式方向配对、栈匹配、在场/孤立出场/时间倒挂/非法时间、旧库自动补列、MySQL 方言、CLI 与真机出入场闭环 | 假 pipeline + 旧版 SQLite 表 + 假 `PooledDB` + 真机模型（可选跳过） |
| `test_plate_traces.py` | 按时间串联、路线去重、轨迹级卡口过滤不截断、`--min-cameras`、汇总统计、非法时间、双后端与 CLI、真机三卡口轨迹 | 合成记录 + 假 `PooledDB` + 真机模型（可选跳过） |
| `test_plate_speed_check.py` | Haversine 距离、精确距离优先与反向查询、瞬移/过慢/坏时间/未知路段、阈值覆盖、CLI 与真机瞬移检出 | 合成记录 + 示例配置 + 真机模型（可选跳过） |
| `test_alert_notify.py` | 告警分级与文案、Log/DryRun、真实回环 Webhook 与 HTTP 500、假 SMTP、环境变量通道选择、CLI 与巡检去重推送 | 临时 HTTP server + 假 `smtplib` + 假 pipeline + 真机模型（可选跳过） |
| `test_plate_health.py` | 正常/静默超时/低分率/样本不足/未标注卡口、告警转换、CLI `--now`/`--min-severity`/Webhook、真机健康报告 | 合成记录 + 临时 HTTP server + 真机模型（可选跳过） |
| `test_bookctl_api.py` | 6 个 GET 路由、参数白名单/400、404/405、token 校验与幂等 `POST /crawl` | 临时端口 `127.0.0.1:0` + `urllib` |
| `test_bookctl_scheduler.py` | cron 字段/OR 语义/不可能日期、间隔与不补拍、锁防重叠、异常隔离、CLI 端到端 | 注入假时钟 + `tmp_path` + 子进程 |
| `test_day16_blog.py` | Django check、5 个页面、登录保护、3 组修复验证脚本 | 子进程（隔离 `DJANGO_SETTINGS_MODULE`） |

`pytest.ini` 里 `testpaths = tests`，避免误收集 `day16_blog/article/tests.py`。
新增依赖 `pytest==9.2.0` 已记入项目根目录 `requirements.txt`。

> 上面命令按本地工作区布局（`practice/` 位于 `D:\file_py\python` 下）书写。
> 从 GitHub clone 本仓库后，仓库根就是 `practice/` 的内容，把 `../.venv/Scripts/python.exe practice/` 换成 `python` 即可。

## 约定

- 所有脚本都有 `if __name__ == '__main__'` 保护，被 `import` 时不会触发副作用。
- 数据库参数一律用参数化占位符（pymysql `%(name)s` / sqlite3 `:name`），不拼接 SQL。
- 密码、内网地址不硬编码；运行产物 `*.db` 与 IDE 配置不进版本库。
- 日志与提示含中文：在英文版 Windows（cp1252 控制台）运行前设
  `PYTHONUTF8=1 PYTHONIOENCODING=utf-8`，否则子进程写中文日志会触发
  `'charmap' codec can't encode characters`；GitHub Actions 已在 workflow 中统一配置。
- `day16_blog/db.sqlite3` 不进版本库，`test_day16_blog.py` 会先自动执行
  `manage.py migrate --noinput` 建表，保证首次 clone 后直接 `pytest` 可通过。
