# 贡献指南

感谢你愿意改进这个项目。下面几条能让 PR 更快被看见。

## 提交前自检

```powershell
python tests\smoke_test.py
python -m compileall scripts quant
```

看到 `PIPELINE OK`，且没有语法错误，再提交。

## 不要提交的内容

- `data/` 下的数据库、CSV、JSON（体积大、含第三方行情）
- `reports/` 下的截图和本机生成结果
- `数据清单*.xlsx`、`*.zip`、`*_备份_*`
- 任何账号、Cookie、Token、券商路径、本机绝对路径

`.gitignore` 已覆盖这些，但提交前还是建议 `git status` 看一眼。

## 代码约定

- Python 3.10+，中文注释可以，变量名用英文；
- 路径统一从 `quant.config.BASE` 或 `QUANT_HOME` 推导，不写死 `D:\...`；
- 新增策略必须带：成本假设、回测区间、容量估计、最大回撤；不达门槛的结论也保留；
- 新增数据源请在 `data/README.md` 补表结构说明；
- 看板改动请附一张截图，并确认"小白读法/举例"没有被删掉。

## PR 描述

请写清楚：

1. 解决什么问题（不是"改了哪些文件"）；
2. 怎么验证的（命令、数据区间、结果）；
3. 有没有已知限制。

## 联系方式

- 邮箱：363528462@qq.com
- 也可以直接开 Issue，附复现步骤和数据范围。
