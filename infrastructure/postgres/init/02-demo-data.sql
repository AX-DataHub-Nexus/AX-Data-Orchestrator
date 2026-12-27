-- First-boot only: a small synthetic table in mart, so the local catalog browser and the console E2E
-- ("a Postgres table imports as a dataset") have something to read as udcp_reader. Not production data.
-- udcp_owner creates it, so roles.psql's default privileges give udcp_reader SELECT.
SET ROLE udcp_owner;
CREATE TABLE IF NOT EXISTS mart.demo_sales (
  id      int PRIMARY KEY,
  sold_on date NOT NULL,
  region  text NOT NULL,
  amount  numeric(10, 2) NOT NULL
);
INSERT INTO mart.demo_sales (id, sold_on, region, amount)
SELECT i, date '2026-01-01' + (i % 30), (ARRAY['서울', '부산', '대구', '광주'])[1 + i % 4], round((10 + i * 7.5)::numeric, 2)
FROM generate_series(1, 60) AS i
ON CONFLICT (id) DO NOTHING;
RESET ROLE;
