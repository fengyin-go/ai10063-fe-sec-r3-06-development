# AI 智能合同审查台

AI 识别合同条款并标注风险点，支持人工复核与审查批次管理。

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
| 合同登记 | `contract` | 合同登记 | 合同名称、签署方、签署日期 |
| 条款字典 | `clause_dict` | 条款字典 | 条款类别、判定说明、风险等级 |
| 风险标注 | `risk_label` | 风险标注 | 风险类别、标注依据、涉及条款；原文与高亮选区 |
| 审查记录 | `review_log` | 审查记录 | 审查编号、审查人员、审查日期 |
| 审查批次 | `review_batch` | 审查批次 | 批次编号、进入日期、合同范围 |
| 审查规则 | `rule_dict` | 审查规则 | 规则名称、适用类别、生效日期 |
| 比对报告 | `compare_report` | 比对报告 | 原合同号、新合同号、差异摘要 |
| 签署人审核 | `signer_audit` | 签署人审核 | 签署人名称、审核结果、审核日期 |
| 法规库维护 | `law_library` | 法规库维护 | 法规编号、生效日期、适用范围 |
| 合规检查 | `compliance` | 合规检查 | 检查项名称、合规结果、检查日期 |
| 审查统计 | `review_stats` | 审查统计 | 统计周期、风险分布、审查通过 |
| 修订建议 | `revision` | 修订建议 | 建议编号、涉及条款、修订内容 |
| 归档管理 | `archive` | 归档管理 | 归档编号、归档日期、合同范围 |
| 通知模板 | `notify_tmpl` | 通知模板 | 模板名称、通知类型、触发条件 |
| 访问控制 | `access_ctrl1` | 访问控制 | 角色名称、模块范围、数据边界 |
| 操作日志 | `audit_log` | 操作日志 | 操作用户、操作模块、操作时间 |
| 规则版本 | `rule_ver` | 规则版本 | 版本编号、生效日期、变更说明 |
| 版本发布 | `release_mgmt` | 版本发布 | 发布说明、审核人员、回退版本 |

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。

## 风险列表转交复核（原文选区）

风险标注列表的「查看复核」进入 `/risk_label/{id}` 复核详情页，按高亮选区逐处受理：

- 原文快照与高亮选区存于风险记录；选区是服务端按 `[start, end)` 字符偏移生成的，
  原文里的字面尖括号、HTML 实体文字和自定义标记都按普通字符显示，不会生成节点，
  也不会请求外部资源；提交的选区描述只接受文本或整数偏移，不接受任何标记。
- 同一行里出现多处相同短语时，每一处是独立选区（`quote` 全量枚举，或显式 `start/end`），
  同文不同位置可以分别确认或驳回。
- 原文更正（`POST /api/risk_label/{id}/source`，`origin` 标明是登记还是更正）时，能按
  内容对齐投影的旧选区保留原归属和复核结论；无法确认是否同一处的选区转为
  「待重新定位」并保留待核原件（旧原文、旧偏移、旧结论），旧选区的批准不会跟到新位置。
  复核提交可带 `segment_version`，版本不符会拒绝受理，避免旧审批套用到当前显示。
- 接收复核的人可以在详情页用「重新定位并保留旧结论」按当前原文给出整数偏移后受理，
  或选择「保留待核原件」继续挂起。

接口：

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/api/risk_label/{id}/source` | 登记或更正原文快照，可同时给出选区 |
| GET | `/api/risk_label/{id}/selections` | 原文、选区定位、待核原件与更正历史 |
| GET | `/api/risk_label/{id}/selections/{sid}` | 单个选区的定位与定位历史 |
| POST | `/api/risk_label/{id}/selections/{sid}/actions` | `confirm` / `dismiss` / `hold` / `relocate` |

`GET /api/risk_label/export` 导出的 CSV 额外带出 `原文版本、原文来源、原文、选区、待核原件`，
便于核对原文、选区与真实复核目标。

## 工作台使用

分类器在本机用带标签的反馈样本构建 TF-IDF 向量，按余弦相似度寻找邻近样本。样本不足或类别分数接近时转人工复核，复核记录会进入后续预测。无需模型密钥。
