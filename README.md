# 岩土工程勘察数据管理系统

岩土工程师、钻探技师和试验员共同管理勘察钻孔数据，记录岩土样品试验结果，核验地层分层后按勘察规范编制报告。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/data/modules.ts              18个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          内存数据仓库与示例数据
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 项目登记 | `project_register` | 勘察项目 | 项目编号、项目名称、工程地点 |
| 钻孔记录 | `borehole_record` | 钻孔档案 | 钻孔编号、所属项目、钻孔深度 |
| 地层划分 | `stratum_layer` | 地层记录 | 所属钻孔、层序编号、层底深度 |
| 地层更正 | `stratum_correction` | 更正申请 | 钻孔编号、更正区间、改归层序 |
| 终孔申请 | `finalization_request` | 终孔申请 | 钻孔编号、分层方案、分层版 |
| 终孔回执 | `finalization_receipt` | 终孔回执 | 终孔回执号、采用分层版、层界、孔底深度 |
| 封孔交接 | `sealing_handover` | 封孔交接 | 交接号、终孔回执号、实收层界、接收状态 |
| 土样采集 | `soil_sample` | 土样档案 | 样品编号、取样钻孔、取样深度 |
| 室内试验 | `lab_test` | 试验记录 | 试验编号、样品编号、试验项目 |
| 原位测试 | `in_situ_test` | 测试记录 | 测试编号、测试钻孔、测试类型 |
| 岩样鉴定 | `rock_sample` | 岩样档案 | 岩样编号、取样钻孔、岩石名称 |
| 水文观测 | `groundwater_obs` | 水文记录 | 钻孔编号、初见水位、稳定水位 |
| 钻探日志 | `drilling_log` | 钻探记录 | 钻孔编号、钻进回次、进尺深度 |
| 测绘布点 | `survey_point` | 测点档案 | 测点编号、所属项目、坐标X |
| 剖面图编绘 | `profile_section` | 剖面资料 | 剖面编号、所属项目、剖面起点 |
| 承载力分析 | `bearing_capacity` | 分析结果 | 分析对象、持力层深度、承载力特征值 |
| 物探测试 | `seismic_survey` | 物探数据 | 测线编号、测试方法、测线长度 |
| 参数统计 | `parameter_stat` | 统计成果 | 统计范围、参数名称、样本数量 |
| 勘察报告 | `survey_report` | 报告编制 | 报告编号、所属项目、报告章节 |
| 质量审查 | `quality_check` | 审查记录 | 审查对象、审查类型、审查标准 |
| 仪器标定 | `equipment_calib` | 标定记录 | 仪器名称、仪器编号、标定日期 |
| 数据归档 | `data_archive` | 归档档案 | 归档对象、归档类型、数据量 |

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。

## 终孔核验与封孔交接

终孔准入新增“分层覆盖核验”（`GET /api/borehole/{id}/coverage`）：
从孔口 0 米到孔底，必须由**已复核**层段连续覆盖；待复核/更正送审中的分层
不能填补缺段，邻孔复核记录也不能补本孔缺口。一次终孔只能依据同一套已复核
分层，回执逐段列出实际采用的层序、层界与孔底。

- 工长提交终孔申请（`finalization_request`），确认终孔后生成终孔回执
  （`finalization_receipt`，字段含“采用分层版”“层段”“层界”“孔底深度”）。
- 工长凭回执办理封孔交接（`sealing_handover`），实收记录固化分层版、
  各层界和孔底；已签收的交接保留原层界和原签字。
- 更正人提交 `stratum_correction`（如把 7–9 米改归下层），状态“待复核”；
  复核核准后旧层界移到新深度，但已出具的回执和已实收/已签收的交接不被改写。
- 只有原材料“已发料、未签收”时，才可按核准后的更正从原交接继续发料；
  已签收或已收料的交接不能重新发料。
- 钻孔详情可重新打开已收料交接，核对实收层界、孔底与当前分层的差异（只读）。
- 终孔入口 `POST /api/borehole_record/{id}/actions`，动作 `确认终孔`，
  可传 `values.{"终孔申请号": <id>}`；`values.{"更正后上报确认": true}`
  走更正后的回执补出。

样例数据 `BH17`（12 米深）默认有 0–4、4–9、9–12 三段已复核分层；
`BH18` 为邻孔，提供同深度复核记录用于验证“邻孔不能补缺”。
