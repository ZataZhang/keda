---
topic: Alembic 数据库迁移
tags: [alembic, revision, migration, sqlalchemy, dialect]
scope: portable
---

# Alembic 数据库迁移

## ALEMBIC-001 · 合并后的迁移链仍然可达吗？

- 触发：新增、重命名、合并迁移或修改 `revision`、`down_revision`。
- 检查：以最新目标分支合并后的版本核对前驱、重复编号和预期分支头，从上个发布版本的隔离库升级至目标。
- 证据：对照 `alembic heads`、`alembic history` 与升级后的 `alembic current`。按项目约定判断分支头数量。

## ALEMBIC-002 · 有存量数据的目标数据库能完成升级吗？

- 触发：变更约束、默认值、数据回填或使用方言专属 SQL。
- 检查：在项目支持的各数据库上，分别用空库和含旧版边界数据的隔离库升级，核对数据与约束。承诺可回滚时再验证降级。
- 证据：逐方言记录版本、迁移起止点、行数和关键字段。未覆盖的目标环境单独标 UNKNOWN。
