-- Aggregate events by user and day for the daily report.
CREATE TABLE daily_user_events AS
SELECT
    user_id,
    DATE(ts) AS event_date,
    COUNT(*) AS event_count,
    COUNT(DISTINCT event_type) AS unique_event_types
FROM raw_events
WHERE ts >= CURRENT_DATE - INTERVAL '30 days'
GROUP BY user_id, DATE(ts);

-- Update the materialized features table from the daily aggregates.
INSERT INTO user_features (user_id, event_count_30d, last_seen)
SELECT
    user_id,
    SUM(event_count) AS event_count_30d,
    MAX(event_date) AS last_seen
FROM daily_user_events
GROUP BY user_id;
