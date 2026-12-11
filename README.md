# 多仓库库存管理与故障审计（同机多进程）

在本地观察一次调拨怎样记入两个仓的日志、在什么时刻可以给客户端成功回执，以及进程中断后还可以证明什么。默认后端由Python标准库实现。A仓、B仓和协调者各有独立进程和数据目录，HTTP监督端记录跨进程调用与返回。

## 启动原生实验台

在本目录执行下面的命令，需要Python 3.11及以上版本。

```sh
python3 run.py --demo
```

打开终端打印的地址，默认是 http://127.0.0.1:8999 。端口被占用时使用 `--port 0`。每次启动会创建一个新运行。Ctrl+C关闭本轮服务、回收子进程并归档。

1. 盘点SKU-01。A仓有12件，B仓有5件。选择两阶段提交，由A向B调拨4件，观察8和9。
2. 终止并重启A仓，再次盘点。选择A仓和LSN 3查询历史库存，结果为12。切换到Saga，由B向A调拨1件，当前数量为9和8。
3. 选择“撤销中再次崩溃”，运行场景。展开结果，核对测试事务的两个更新、两条CLR和最终两个空值。该实验使用独立的SKU，页面上原商品仍可查询。
4. 运行“写偏差与约束锁对照”。先观察两种替代商品同时降至0，再观察约束锁使其中一种保留1件。以本轮A仓为来源运行事务依赖图检查，返回闭环和对应版本。
5. 切换到“已标注的反例”和“寄存器·精确检查”，检查一次先读新值、后读旧值的记录。切回本轮历史可检查库存约束或下载压缩投影。选择归档并点击“复算原始记录”可核对已结束的运行；失去回执的操作会使相应的实时精确检查返回unknown。

## 从网页读懂证据

在“证据库”先选实验问题，再选某一次运行。第一次可看E02，点击“复算原始记录”后播放故障命中、进程退出和最终读值，再展开“A仓WAL”，把每条补偿记录对回原始更新。E08展示三次读写的时间区间，E09标出形成环的边，E06和E11分别展示刷盘批次、压缩比例和抽样命中。现场与归档的播放按钮只切换已记录的步骤，可以暂停、后退或点选。

报告第3章说明机制，第4章给出真实截图、二次崩溃恢复手推和反例判读；附录B列出可独立复演的答辩路线。当前报告采用LaTeX，构建与证据更新方法见[报告说明](report/README.md)。

## 命令与证据

```sh
python3 -B -m unittest discover -s tests -v
python3 -B run.py --suite acceptance --seed 20261026
python3 -B run.py --case E02
python3 -B run.py --case E08
python3 -B run.py --case GROUP-PERF
python3 -B run.py --case AUDIT-DIFF
python3 -B run.py --case NET-2PC
python3 -B run.py --case M02
```

验收套件执行23项计划用例和5项辅助检查。成功为0、失败为1，指定外部后端时计划用例待验收返回2。E07–E09读取 `experiments/specs/`。`--input 文件.json` 可替换单个历史，`--spec-dir 路径` 可为套件指定整组规格。SQLite参考实现可用 `python3 run.py --demo --backend reference --port 0` 打开。

| 用例 | 范围 | 归档观察项 |
| --- | --- | --- |
| GROUP-PERF | 256笔/轮，1、4、16并发，0、2、5、12 ms窗口，各重复5轮。并发4增加同步等待以观察吞吐交叉 | 每次提交的起止、刷盘批次、真实fsync耗时、重开WAL后的库存 |
| AUDIT-DIFF | 10项有标注的对抗用例，另以种子生成480份小历史 | 每份输入、独立全排列oracle、检查器判定及见证 |
| NET-2PC | 回环TCP代理把B仓的PREPARE或COMMIT回执延后100 ms，在80 ms期限下观察超时和协调进程重启 | 客户端unknown、仓级状态、持久决议、恢复前后WAL及同编号重试 |
| M02 | TiDB、CockroachDB、Spanner六维量化选型 | 原始指标、版本与出处、归一化口径和权重敏感性 |

`var/<run_id>/` 为可重新打开的现场数据。持久归档在 `evidence/<编号>/<run_id>/`，包括可复制命令、环境与源代码摘要、按顺序写入的output.log、判据result.json以及适用的仓级WAL、读版本与恢复记录。每项执行完毕会打印对应的 `--replay` 命令。复算从原始事件重建判定并核对压缩文件。完整索引列出报告引用的固定运行、原始事件摘要及聚合统计。[证据索引](report/generated/evidence.json)

可选浏览器测试使用本机Chrome和Playwright。在全新的默认夹具实例上运行 `node tests/browser.cjs http://127.0.0.1:端口`。可通过BROWSER_BIN和PLAYWRIGHT_PATH指定已安装的路径。测试使用项目内独立配置；截图及断言写入本轮LIVE归档。执行自动验收时可加 `--browser-check`，将同一场浏览器测试、截图与服务器日志保存在D01的同一运行编号下。

## 代码入口

| 路径 | 职责 |
| --- | --- |
| src/store/engine.py、wal.py | MVCC、RC与SI、冲突检测、约束锁、组提交、检查点和可重入的分析/重做/撤销 |
| src/transactions/transfer.py、src/native.py | 持久化2PC决议与Saga补偿、两仓一致盘点、进程间RPC |
| src/lab.py、probes.py、webserver.py | 进程生命周期、故障屏障、同一单调时钟下的调用区间、本地Web接口 |
| src/audit.py、invariants.py、archives.py | 逐键线性化见证、版本依赖图、业务不变量、压缩以及证据复算 |
| experiments/native_cases.py、specs/、histories.py | 命名场景、独立输入、可重复的规模和抽样测量 |
| report/ | LaTeX模板复刻、最终PDF、TikZ源码、真实截图和证据索引 |

## 结果如何解释

- 各仓的LSN仅在该仓内有序。快照读允许读事务持有旧视图时写事务继续提交。SI允许写偏差，业务保护使用共享约束锁。2PC遇到未决事务时等待或由调用方重试；Saga允许观察到本地扣出与补偿之间的状态。
- 单键寄存器检查尊重同一单调时钟的调用区间，保留合法排列或冲突记录。每键有n个操作、d种可能值时，搜索有至多O(d·2ⁿ)个状态，每状态最多检查n个候选，另有O(n²)的先后关系构造与见证复制开销。含重叠操作的单键历史上限为24项，默认搜索预算50000个状态。历史中确认撤销的操作可标为 `status: "aborted"`。显式 `unknown`、未完成或搜索预算耗尽时返回unknown。
- 版本图需要已提交版本的顺序及实际读取的版本。ww、wr和rw边记录两端事务、键和版本。建索引后的DFS耗时O(V+E)。库存回执检查约束，按整键采样仅对所抽的键给结论。各工具的判断对象不同。
- 实验故障模型包括SIGKILL、原目录重启和回环TCP回执延迟。性能结果适用于本机调度、文件系统与所测负载。整机断电、跨机分区和永久磁盘损坏需要独立实验。

[课程报告（PDF）](report/main.pdf) · [LaTeX源码](report/main.tex) · [模板复刻](report/template.tex) · [验收计划](PLAN.md) · [AI使用明细](AI_USAGE.md) · [量化选型指标与来源](evidence/M02/2026-12-12/metrics.json)

## 本版复验与报告重建

本轮完整验收及固定运行复算入口见[验收日志](report/qa/acceptance.log)和[证据索引](report/generated/evidence.json)。

正式报告按本项目2026版Word模板使用LaTeX构建。在 `report/` 执行 `make report` 生成 `main.pdf`，执行 `make all` 还会构建可编辑模板的PDF。统计重建、字体依赖和证据位置见[报告说明](report/README.md)。
