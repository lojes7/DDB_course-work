# 报告构建与数据核对

从项目根目录执行 `make -C report report`。输出为 `report/main.pdf`。需要XeLaTeX、latexmk、CTeX、TikZ和PGFPlots，以及模板所用的Times New Roman、Consolas、宋体、黑体和楷体。当前本机在 `fonts/` 中使用系统和Word已安装字体的软链接。迁移电脑时可把软链接指向当地安装位置，或让XeLaTeX按字体名称查找。`make -C report template` 单独生成 `report/build/template.pdf`。