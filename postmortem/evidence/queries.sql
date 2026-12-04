-- SANDWICH — POSTMORTEM EVIDENCE QUERIES
-- Reproduce every figure in POSTMORTEM.md against a copy of data/sandwich.db.
--
--   sqlite3 -readonly data/sandwich.db < postmortem/evidence/queries.sql
--
-- All money is integer atomic units: *_micro_usdt (1e-6 USDT) and *_paise
-- (1e-2 INR). Divide by 1,000,000 for USDT.

-- 1. Final lifecycle state and clean-shutdown flag.
SELECT app_power_state, shutdown_clean, last_boot_at, last_shutdown_at
FROM system_state;

-- 2. Table volume at closure.
SELECT 'positions' AS t, COUNT(*) AS n FROM positions
UNION ALL SELECT 'orders', COUNT(*) FROM orders
UNION ALL SELECT 'score_events', COUNT(*) FROM score_events
UNION ALL SELECT 'wallet_ledger', COUNT(*) FROM wallet_ledger
UNION ALL SELECT 'market_candles', COUNT(*) FROM market_candles
UNION ALL SELECT 'market_assessments', COUNT(*) FROM market_assessments
UNION ALL SELECT 'signal_events', COUNT(*) FROM signal_events
UNION ALL SELECT 'risk_events', COUNT(*) FROM risk_events
UNION ALL SELECT 'pipeline_funnel', COUNT(*) FROM pipeline_funnel
UNION ALL SELECT 'instruments', COUNT(*) FROM instruments
UNION ALL SELECT 'opportunity_events', COUNT(*) FROM opportunity_events
UNION ALL SELECT 'system_logs', COUNT(*) FROM system_logs
UNION ALL SELECT 'constitutional_audit_log', COUNT(*) FROM constitutional_audit_log;

-- 3. Position and score outcome distribution.
SELECT status, COUNT(*) AS n FROM positions GROUP BY status;
SELECT instrument_type, settlement_currency, COUNT(*) AS n
FROM positions GROUP BY 1,2 ORDER BY n DESC;
SELECT outcome, COUNT(*) AS n, SUM(net_pnl_micro_usdt) AS pnl_micro
FROM score_events GROUP BY outcome;
SELECT COUNT(*) AS n,
       SUM(net_pnl_micro_usdt) AS net_micro,
       AVG(CASE WHEN net_pnl_micro_usdt > 0 THEN net_pnl_micro_usdt END) AS avg_win,
       AVG(CASE WHEN net_pnl_micro_usdt < 0 THEN net_pnl_micro_usdt END) AS avg_loss
FROM score_events;

-- 4. P&L decomposition from the append-only ledger.
SELECT entry_type, COUNT(*) AS n, SUM(delta_units) AS micro
FROM wallet_ledger GROUP BY entry_type ORDER BY micro;

-- 5. Net trading result (ledger identity).
SELECT SUM(delta_units) AS net_micro FROM wallet_ledger
WHERE entry_type IN ('REALISED_PNL','ENTRY_FEE','EXIT_FEE','TDS_RESERVE',
                     'FUNDING','SPOT_PROCEEDS','SPOT_COST')
  AND currency = 'USDT';

-- 6. Loss concentration by symbol.
SELECT instrument_symbol, exchange, COUNT(*) AS n, SUM(pnl_micro_usdt) AS pnl
FROM positions GROUP BY 1,2 ORDER BY pnl ASC LIMIT 12;

-- 7. Loss concentration by strategy and regime.
SELECT strategy_id, COUNT(*) AS n, SUM(net_pnl_micro_usdt) AS pnl
FROM score_events GROUP BY 1 ORDER BY pnl ASC;
SELECT regime_id, COUNT(*) AS n, SUM(net_pnl_micro_usdt) AS pnl
FROM score_events GROUP BY 1 ORDER BY pnl ASC;

-- 8. Daily results.
SELECT substr(closed_at,1,10) AS day, COUNT(*) AS n, SUM(pnl_micro_usdt) AS pnl
FROM positions WHERE closed_at IS NOT NULL GROUP BY 1 ORDER BY 1;

-- 9. Holding-time distribution (seconds).
SELECT AVG((julianday(closed_at)-julianday(opened_at))*86400.0) AS avg_sec,
       MIN((julianday(closed_at)-julianday(opened_at))*86400.0) AS min_sec,
       MAX((julianday(closed_at)-julianday(opened_at))*86400.0) AS max_sec
FROM positions WHERE closed_at IS NOT NULL;

-- 10. Funnel totals and Sentinel verdicts.
SELECT stage, SUM(count) AS total FROM pipeline_funnel GROUP BY 1 ORDER BY total DESC;
SELECT verdict, COUNT(*) AS n FROM risk_events GROUP BY 1;

-- 11. Feed incidents and log severity.
SELECT level, COUNT(*) AS n FROM system_logs GROUP BY 1;
SELECT created_at, subsystem, message FROM system_logs
WHERE level = 'ERROR' ORDER BY created_at DESC LIMIT 20;

-- 12. Power transitions and integrity checks.
SELECT created_at, rule_id, check_name, evaluation_result, details
FROM constitutional_audit_log ORDER BY id;
