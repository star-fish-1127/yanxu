-- 研序数据架构升级前后核对。仅适用于保留 0003 兼容列的 PostgreSQL 库。
-- psql -X -v ON_ERROR_STOP=1 -d yanxu -f docs/21-data-baseline.sql
-- 所有查询共用一致性快照。输出不含完整输入、研究正文、链接或用户参数。
BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY;
SET LOCAL statement_timeout = '15s';
SET LOCAL lock_timeout = '2s';

SELECT current_database() AS db, version_num AS revision,
       (SELECT count(*) FROM information_schema.tables
        WHERE table_schema = 'public' AND table_type = 'BASE TABLE'
          AND table_name <> 'alembic_version') AS business_tables
FROM alembic_version;

SELECT count(*) AS versions, count(*) FILTER (WHERE status='published') AS published,
       count(DISTINCT security_id) FILTER (WHERE status='published' AND NOT s.is_demo) AS pool,
       count(*) FILTER (WHERE kind='price_refresh') AS price_versions,
       count(*) FILTER (WHERE source_ids='[]'::jsonb) AS empty_source_lists
FROM research_version v JOIN security s ON s.id=v.security_id;

SELECT count(*) AS facts, count(source_id) AS linked_sources,
       count(period_end) AS dated, count(*) FILTER (WHERE unit='见输入') AS ambiguous_unit,
       count(*) FILTER (WHERE evidence_type='agent_draft') AS draft_facts
FROM fact;

SELECT (SELECT count(*) FROM source) AS sources, (SELECT count(*) FROM quote) AS quotes,
       (SELECT count(*) FROM artifact) AS artifacts, (SELECT count(*) FROM actual_record) AS actuals,
       (SELECT count(*) FROM simulation) AS simulations,
       (SELECT count(*) FROM holding WHERE cashflows='[]'::jsonb) AS empty_cashflows;

-- 按版本核对。信号挂接的报价仅作为迁移线索，必须另验价格、币种、来源与时间。
SELECT s.code, s.counter, s.is_demo, v.number, v.kind, v.status, v.as_of, b.number AS base,
       v.summary->>'price' AS price, round((v.summary->>'anchor')::numeric,6) AS anchor,
       (SELECT count(*) FROM forecast f WHERE f.version_id=v.id) AS forecasts,
       (SELECT count(*) FROM valuation a WHERE a.version_id=v.id) AS valuations,
       (SELECT count(*) FROM holding h WHERE h.version_id=v.id) AS holdings,
       (SELECT count(*) FROM signal g WHERE g.version_id=v.id) AS signals,
       (SELECT count(DISTINCT g.quote_id) FROM signal g WHERE g.version_id=v.id) AS quote_candidates
FROM research_version v JOIN security s ON s.id=v.security_id
LEFT JOIN research_version b ON b.id=v.base_version_id
ORDER BY s.code, s.counter, v.number;

-- 大于零需要逐条核对。零条不能证明原始证据或模型数值正确。
SELECT
 (SELECT count(*) FROM research_version v JOIN research_version b ON b.id=v.base_version_id
  WHERE v.security_id<>b.security_id OR v.number<=b.number) AS invalid_base,
 (SELECT count(*) FROM signal g JOIN quote q ON q.id=g.quote_id
  JOIN research_version v ON v.id=g.version_id WHERE v.security_id<>q.security_id) AS foreign_quote,
 (SELECT count(*) FROM fact f JOIN source s ON s.id=f.source_id
  WHERE s.security_id IS NOT NULL AND f.security_id<>s.security_id) AS foreign_source,
 (SELECT count(*) FROM actual_record a WHERE
  (SELECT count(*) FROM forecast f WHERE f.version_id=a.version_id AND f.metric=a.metric
   AND f.period=a.period AND f.basis=a.basis)<>1) AS ambiguous_actual;
ROLLBACK;
