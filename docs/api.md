# 本机 HTTP 接口与可运行示例

[项目首页](../README.md) · [图文操作](guide.md) · [数据字典](../data/README.md) · [训练与验证](reproduce.md)

## 1　先把服务跑起来

在项目根目录打开第一个 PowerShell 窗口，固定端口为 8765，并保留此窗口。

```powershell
.\start.cmd --engine sqlite --port 8765 --no-browser
```

如果已经按[手动安装步骤](guide.md)配置了虚拟环境，也可只执行下面的命令。

```powershell
.\.venv\Scripts\python.exe -X utf8 -B -m delivery.web --engine sqlite --port 8765 --no-browser
```

打开第二个 PowerShell 窗口，仍然位于同一项目根目录。以下代码块共享变量，建议按顺序执行。若第一个窗口显示的是另一个端口，请同步修改 `$base` 和示例程序的 `--port`。

| 方法 | 路径 | 返回 |
| --- | --- | --- |
| GET | `/api/health` | 状态、数据库名称、主样本数 |
| GET | `/api/meta` | 筛选标签、样本口径、评估汇总、来源版本 |
| GET | `/api/explore` | 所选总体和五类分组统计 |
| GET | `/api/export.csv` | 相同筛选条件下的 UTF-8 汇总表 |
| POST | `/api/predict` | 两段时长、分段合计和直接估计 |

服务仅接受本机访问。接口没有写入订单或更改历史记录的操作。请勿将此演示服务转发到公网。

## 2　检查连接

```powershell
$base = 'http://127.0.0.1:8765'
Invoke-RestMethod -Uri "$base/api/health"
$meta = Invoke-RestMethod -Uri "$base/api/meta"
$meta.periods
$meta.source.commit
```

使用 SQLite 时应收到 `{"status":"ok","backend":"SQLite","main":546302}`。如果显示 MySQL，说明本次采用了另一种数据库模式。两者使用同一份汇总统计。

## 3　筛选午餐订单并导出 CSV

```powershell
$query = 'day=23&period=2&dist_bin=1&load_bin=0'
$view = Invoke-RestMethod -Uri "$base/api/explore?$query"
$view.summary | Format-List n,mean,p50,p90,before,after,tail
$view.hour | Format-Table hour,n,mean
($view.hour | Measure-Object -Property n -Sum).Sum
```

应看到 3,383 单，均值约 23.54 分钟，中位数 22.35 分钟，P90 约 34.96 分钟。其中 139 单超过 40 分钟。四个小时的单量合计同为 3,383。

| 参数 | 可传值 | 含义 |
| --- | --- | --- |
| `day` | 17 至 24 | 2022 年 10 月的接单日期 |
| `period` | 0 至 5 | 凌晨、早餐、午餐、午后、晚餐、夜间 |
| `dist_bin` | 0 至 5 | 每档 1 千米。0 为不足 1 千米，5 为至少 5 千米 |
| `load_bin` | 0 至 4 | 0 至 3 为确切数量，4 为至少 4 单 |

省略或传 `-1` 表示该维度全选。每个参数仅出现一次。`hour` 是返回维度，不能用作查询参数。`summary` 读取当前选择的总体。`day`、`period`、`dist_bin`、`load_bin` 各自展开同名维度，保留其他维度的限制。`hour` 只列出符合选择的小时。

使用新的文件名导出，这段命令不会改写仓库内的示例文件。

```powershell
$out = Join-Path $env:TEMP ("delivery-" + [guid]::NewGuid().ToString("N") + ".csv")
Invoke-WebRequest -UseBasicParsing -Uri "$base/api/export.csv?$query" -OutFile $out
Import-Csv -LiteralPath $out -Encoding UTF8 | Select-Object -First 1
(Get-FileHash -LiteralPath $out -Algorithm SHA256).Hash -eq (Get-FileHash -LiteralPath '.\examples\lunch.csv' -Algorithm SHA256).Hash
$out
```

预期比较结果为 `True`。表含 23 列，第一条数据代表所选总体。每个分组都可能涵盖同一批订单，不能把所有行的单量累加。详见[示例 CSV](../examples/lunch.csv)。

## 4　提交一个预测情景

```powershell
$body = Get-Content -LiteralPath '.\examples\scenario.json' -Encoding UTF8 -Raw
$prediction = Invoke-RestMethod -Uri "$base/api/predict" -Method Post -ContentType 'application/json' -Body $body
$prediction | Format-List before,after,total,direct
```

[scenario.json](../examples/scenario.json) 使用 0.5 千米到店距离、1.5 千米商客距离，下单到接单为 3.2 分钟。该例与页面默认的 0.47、1.46、3.17 有区别。服务先使用完整精度计算，再由示例保留两位小数。

| 返回键 | 示例值，单位为分钟 | 含义 |
| --- | ---: | --- |
| `before` | 10.56 | 接单至取餐的估计 |
| `after` | 16.16 | 取餐至送达的估计 |
| `total` | 26.72 | 两段估计之和 |
| `direct` | 26.58 | 直接估计接单至送达的总时间 |

### 请求体字段

十项均为必填 JSON 数值。带“整数”的字段不能传小数、布尔值或带引号的数字。

| 键 | 合法范围 | 解释 |
| --- | --- | --- |
| `shop_km` | 0–4 | 接单点到商户，千米 |
| `drop_km` | 0–8 | 商户到顾客，千米 |
| `active` | 整数 0–8 | 此前已接且还未送达的订单数 |
| `picked` | 整数 0–8，且不大于 `active` | 在手订单中已取餐的数量 |
| `simultaneous` | 整数 0–3 | 同一秒另外接到的订单数 |
| `hour` | 0–23.99 | 十进制小时，12:30 写作 12.5 |
| `weekend` | 整数 0 或 1 | 工作日为 0，周末为 1 |
| `merchant_15` | 整数 0–20 | 该商户此前 15 分钟内的接单量 |
| `area_15` | 整数 0–800 | 该业务区此前 15 分钟内的接单量 |
| `age_min` | 0–45 | 下单至接单的已耗时间，分钟 |

范围用于限制情景外推，不描述原始数据所有可能取值。小时在服务内转换为正弦和余弦，故模型使用 11 列特征。以 [inference.py](../delivery/inference.py) 中的 `RANGES` 和 `INT_COLS` 为准。

## 5　一次验证全部接口

第二个终端中任选符合当前环境的一条命令。[示例程序](../examples/api_demo.py)只依赖 Python 标准库，不会保存运单或改写示例。

```powershell
py -3.13 -X utf8 -B .\examples\api_demo.py --port 8765
```

若使用自动下载的便携环境，可直接调用其中的解释器。

```powershell
.\.local\demo-3.13.7\python.exe -X utf8 -B .\examples\api_demo.py --port 8765
```

离线包内的解释器路径为 `.\runtime\python.exe`。正常输出包括“导出含 30 条统计记录”和“五个接口均通过检查”。完成后回到第一个终端按回车退出。

## 6　常见错误

| 现象 | 检查方式 |
| --- | --- |
| 连接失败 | 确认在同一台电脑上运行，端口与控制台地址一致，服务仍在运行 |
| HTTP 400 | 检查重复或未知参数、漏填字段、非数值、超界值，尤其是 `picked > active` |
| HTTP 404 或 405 | 确认路径无误，并使用上表规定的 GET 或 POST |
| HTTP 413 | 保持预测 JSON 小于 4,096 字节，每次提交一个情景 |
| HTTP 415 | 将请求头 `Content-Type` 设为 `application/json` |
| HTTP 200 但 `mean` 为 `null` | 查看 `n`。没有订单或少于 30 单时隐藏时长，放宽条件后重试 |
