# 验证计划

§8 无硬依赖，via-main。基于原 #821 与 main 9281c3b1。依次运行隔离的 `kc run --repo-id visual-fixture --issue 1 --progress`，使用项目合成订单页、已固定的设计 PNG、1050×680、DPR 1、浅色、中文，检查报告、候选 SHA、执行者调用和最终状态。rv-1 至 rv-4 及 evidence.json 记录各场景和回归入口。
