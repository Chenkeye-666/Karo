-- V0.2 Day 1：统一 9 科标准字典（前置钩子已安全归并 4 表「高数」→「数学」与空串→「未分类」，本句保持单语句幂等登记）
UPDATE timer_session SET subject_tag = '数学' WHERE TRIM(subject_tag) = '高数';
