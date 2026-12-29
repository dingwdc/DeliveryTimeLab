# 从官方运单重新计算、训练和验证

[项目首页](../README.md) · [快速启动](guide.md) · [数据字典](../data/README.md) · [接口示例](api.md)

只看数据或体验预测时，可直接[启动应用](guide.md)。以下按工作量分为三种操作。

| 目的 | 需要安装 | 是否需要原始运单 |
| --- | --- | --- |
| 复核已发布的统计与模型指标 | Python 3.13 标准库 | 否 |
| 运行单元测试与服务测试 | `requirements.txt` | 否 |
| 从原始文件重做事件回放、分层与建模 | `requirements.txt` | 是，按原发布方的使用条件获取 |

## 1　只复核现有文件

在仓库根目录打开 PowerShell。只读检查会读取 16 份 CSV、汇总 JSON、模型和 1,600 条历史性能记录，不会发起网络请求，也不会重新计时。

```powershell
py -3.13 -X utf8 -B -m tools.check_results
```

如果当前电脑没有 `py` 启动器，但已双击启动并自动下载了便携环境，改用 `.\.local\demo-3.13.7\python.exe -X utf8 -B -m tools.check_results`。本地离线包则可使用 `.\runtime\python.exe`。出现“离线复核通过”表示发布文件相互一致。

## 2　创建独立的复现实验目录

**完整计算会重写 `data` 中的统计、模型以及 `results` 的部分文件。** 使用新目录，保留已经可以运行的版本，关闭实验目录内的服务。如果已通过浏览器另行解压新副本，可跳过前两行，在新目录运行其余命令。

```powershell
git clone https://github.com/dingwdc/DeliveryTimeLab.git DeliveryTimeLab-repro
Set-Location DeliveryTimeLab-repro
py -3.13 -m venv .venv
$python = (Resolve-Path '.\.venv\Scripts\python.exe').Path
& $python -m pip install -r requirements.txt
& $python -m pip check
& $python -X utf8 -B -m pytest -p no:cacheprovider -q tests
```

预期依赖检查没有冲突，测试末行显示 `35 passed`。训练环境实测为 Windows 11 x64、CPython 3.13.7、NumPy 2.1.3、pandas 2.2.3、scikit-learn 1.6.1、LightGBM 4.6.0。详见[固定版本](../requirements.txt)。演示环境只有 Web 所需依赖，请将研究依赖安装到这里新建的 `.venv`。

后续命令沿用当前窗口的 `$python`。换窗口后，先回到实验项目根目录，再执行一次 `$python = (Resolve-Path '.\.venv\Scripts\python.exe').Path`。

## 3　从美团原始仓库获取文件

先阅读[发布方条款](https://github.com/meituan/Meituan-INFORMS-TSL-Research-Challenge/blob/1f9b4288cee5a78d1e5da007fc306bbaa662fc6d/License.txt)和[数据范围](../data/README.md)。使用受支持的网络连接访问 GitHub 原始文件服务。

```powershell
& $python -X utf8 -B -m delivery.acquire
& $python -X utf8 -B -m delivery.acquire --verify
```

第一条从锁定提交下载并校验。如果文件已经存在，只会校验已有文件。第二条只读本地文件。应看到“压缩包与 CSV 双重校验通过”。

| 对象 | 字节数 | SHA-256 |
| --- | ---: | --- |
| 原始 ZIP | 38,763,754 | `38b51431a12dd7e73deb4fc750b1275067fbc29cfce2c4b4492339738c988ce2` |
| ZIP 内的 CSV | 121,698,401 | `1d31aac21e17c11aec6ab0033d4040c03aea5bab1dfd60aa11e74d766bbd2c04` |

**手动获取。** 可以先在该目录执行 `New-Item -ItemType Directory -Force -Path '.\.local\raw'`，再从[美团锁定版本的原始 ZIP](https://raw.githubusercontent.com/meituan/Meituan-INFORMS-TSL-Research-Challenge/1f9b4288cee5a78d1e5da007fc306bbaa662fc6d/all_waybill_info_meituan_0322.csv.zip)下载。将未解压文件保存为 `.local\raw\all_waybill_info_meituan_0322.csv.zip`，执行上面的 `--verify` 命令。不要改成其他来源的同名表或重新压缩。哈希不符时请先检查下载是否完整、文件是否对应[版本清单](../data/source.json)。

## 4　运行完整流程

已经做好上一步的本地校验时，运行以下命令。

```powershell
& $python -X utf8 -B reproduce.py --offline
if ($LASTEXITCODE -ne 0) { throw '本次复算未完成，请查看 .local 中的步骤日志' }
& $python -X utf8 -B -m tools.check_results
Get-Content -LiteralPath '.\results\复现运行记录.json' -Encoding UTF8
```

从空目录开始且允许联网获取数据时，也可在第 2 节之后直接执行 `& $python -X utf8 -B reproduce.py`，程序会先下载并核验原始文件。无需安装 MySQL 即可完成所有 12 步。

| 步骤 | 模块 | 主要产物或检查点 |
| ---: | --- | --- |
| 1 | `delivery.acquire` | 校验锁定 ZIP 和内部 CSV |
| 2 | `delivery.prepare` | 清洗流水、特征、在手任务状态和时间划分 |
| 3 | `tools.independent_audit` | 独立回放 568,545 行，逐行核对 29 列 |
| 4 | `delivery.analysis` | 统计单元、分层对照、分位数与描述统计 |
| 5 | `delivery.train` | 中位数、岭回归、直接及分段提升树，导出 `trees.json.gz` |
| 6 | `tools.diagnostics` | 残差、距离与负荷交叉表、预测分箱 |
| 7 | `tools.audit_cube` | 重算 9,946 个汇总单元，穷举 2,646 组查询和导出 |
| 8 | `pytest` | 校验事件边界、时间隔离、模型与接口 |
| 9 | `tools.rolling_validation` | 逐日扩展训练窗口并重新评估 |
| 10 | `tools.balance` | 分层后平衡诊断与附加限制 |
| 11 | `tools.progress_check` | 拆分取餐进度权重，增加接单环境限制 |
| 12 | `tools.extra` | 将补充结果整理到 `data/extended.json`，供页面读取 |

只想调试前八步时可添加 `--core`，例如 `& $python -X utf8 -B reproduce.py --offline --core`。该模式保留旧的补充结果文件，不能将目录中的全部内容视为同一次完整运行的产物。正式比较前应完成全部 12 步。

## 5　核对你的结果

1. 打开 `results/复现运行记录.json`，检查总计 12 个步骤，退出码全部为 0。输出中记录的是当次运行时间。
2. [清洗流水](../results/01_清洗流水.csv)应由 654,343 条运单得到 546,302 个唯一的非预约订单。[事件核对](../results/独立复核.json)应显示通过。
3. 10 月 17 至 21 日用于选参训练，10 月 22 日验证，10 月 17 至 22 日重新拟合，10 月 23 至 24 日留作测试。最后一次拟合包含 406,116 单，边界隔离 407 单，测试 139,779 单。
4. 在 [03 号结果表](../results/03_时间外测试.csv)中对照下表。用程序输出的未舍入数值比较。处理器和数值库不同可能产生微小浮点尾差，耗时也会不同。

| 方法 | MAE，分钟 | RMSE，分钟 |
| --- | ---: | ---: |
| 训练集中位数 | 8.1436 | 10.7496 |
| 岭回归 | 6.2166 | 8.1287 |
| 直接提升树 | 5.9636 | 7.8089 |
| 分段提升树 | 5.9590 | 7.8047 |

[逐日验证](../results/10_逐日滚动验证.csv)覆盖 349,874 单，其中 139,779 单与上表测试集重叠。两组数字不要相加。若想查看重新训练后的图表，应当在复算副本内重新启动。

```powershell
& $python -X utf8 -B -m delivery.web --engine sqlite
```

## 6　额外验证

以下操作互相独立。始终从项目根目录执行，先关闭该副本的演示服务。

### 从单笔事件独立复查

这些命令需要第 4 节已经生成的逐单特征和本地原始 ZIP。`--check-only` 仅核对，不覆盖对应报告。

```powershell
& $python -X utf8 -B -m tools.independent_audit --check-only
& $python -X utf8 -B -m tools.audit_cube --check-only
& $python -X utf8 -B -m tools.balance --check-only
& $python -X utf8 -B -m tools.progress_check --check-only
```

### 比较两个数据库

需安装 MySQL 8.0 或 8.4 的服务端程序。脚本在两个临时目录创建独立库，核对只读权限，检查所有筛选组合的 JSON 与 CSV 字节。无需原始 ZIP。

```powershell
& $python -X utf8 -B -m tools.audit_backends --check-only
```

预期 2,646 对 JSON 和 2,646 对 CSV 分别一致。只装了 SQLite 时跳过该项即可。

### 测量本机服务延迟

下列命令任选一条。第一条只测 SQLite。第二条测 MySQL 和 SQLite，每种库各测试并发 1、8 两档。每档发出 400 次请求，共计 1,600 次。新记录写入 `.local/benchmark/`，不会替换仓库 `results/` 里的参考记录。

```powershell
& $python -X utf8 -B -m tools.benchmark --engines sqlite
& $python -X utf8 -B -m tools.benchmark
```

测试测量同一台电脑上 HTTP 请求到读完响应的时间，不含浏览器绘制、首次建库和跨网传输。先检查失败数，再比较 P50、P95 和 P99。不要直接用他人电脑上的延迟给自己的机器判定合格线。

### 通过 Chrome 检查页面

在安装了 Chrome 的 Windows 电脑执行。默认查找 `C:\Program Files\Google\Chrome\Application\chrome.exe`。若使用其他位置，可预先将 `$env:CHROME_BIN` 指向本机的 `chrome.exe`。

```powershell
& $python -m pip install -r requirements-browser.txt
& $python -X utf8 -B -m tools.browser_check
```

脚本在本机临时端口启用 SQLite 服务，使用桌面 Chrome 的 320、390、768、1024、1280 和 1440 像素视口验证六个页面。截图以及 `browser-test.json` 保存到 `.local/screenshots/`。窄屏结果来自浏览器模拟，未覆盖实体手机。

## 7　遇到中断

- 依赖安装失败时，先确认正在使用 Python 3.13 的 64 位虚拟环境，再执行 `& $python -m pip check`。浏览器检查额外需要 Playwright，训练不需要。
- 下载失败时，核对[版本清单](../data/source.json)并改用本节的手动获取流程。已有错误文件会保留，建议在新副本中重新核验。
- 流程中断时，控制台会给出失败模块及 `.local` 下对应日志的路径。修复后重新执行完整流程。原始文件通过校验即可复用。
- 上报问题时仅附上模块名、依赖版本和脱敏错误。请勿上传 `.local` 下的原始表、逐单结果、日志或数据库文件，也不要将整个实验目录打包转发。
