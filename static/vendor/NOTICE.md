# 第三方组件声明（Third-Party Notices）

本目录包含随本项目一起分发的第三方前端库。项目自身源码与此处组件**同属
Apache-2.0 许可**，但版权归各自权利人所有；完整归属声明见根目录 `NOTICE`。

| 组件 | 版本 | 许可 | 版权归属 | 文件 |
|---|---|---|---|---|
| Apache ECharts | 5.5.0 | Apache License 2.0 | The Apache Software Foundation | `echarts.min.js` |

## Apache ECharts 5.5.0

- 上游项目：<https://github.com/apache/echarts> · <https://echarts.apache.org/>
- 许可全文：根目录 `LICENSE` 与本目录 `LICENSE-2.0.txt` 均为同一份标准全文，
  或 <https://www.apache.org/licenses/LICENSE-2.0>
- `echarts.min.js` 为上游官方压缩构建产物，文件头部**保留原始 ASF 许可声明**，未做删改。
- 依据 Apache License 2.0 第 4 条要求，此处随附许可证副本，并保留原文件的版权与许可声明。
- 本项目仅以「原样引用」方式使用该构建产物，未修改其源代码；相关图表功能由其提供。

## 其他依赖

- 后端仅使用 Python 3.10+ 标准库，运行时不依赖任何第三方 Python 包。
- 行情数据来自新浪 / 腾讯 / 东方财富的公开接口。**本项目的 Apache-2.0 许可不授予
  对这些上游数据服务的使用权**，使用者需自行遵守各数据源的服务条款并控制请求频率。
