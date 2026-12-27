-- Supabase public schema RLS & privilege lockdown for uz_agents.
--
-- Why:
--   FastAPI (Render) and GitHub Actions CLI connect to Supabase Postgres directly via
--   DATABASE_URL (Session Pooler :5432, `postgres` role). This application does NOT use
--   Supabase PostgREST (`anon` / `authenticated` Data API).
--   Tables created in the default `public` schema can be exposed via PostgREST unless RLS
--   is enabled with no public policies and `anon`/`authenticated` privileges are revoked.
--
-- Safety:
--   - Idempotent (`IF EXISTS`, safe role checks).
--   - Does NOT set `FORCE ROW LEVEL SECURITY`, so the backend `postgres` role (owner /
--     BYPASSRLS) continues to read and write all tables normally.
--   - Run this in Supabase SQL Editor AFTER initial table creation (`deploy_secrets.ps1
--     -Step db-init` or first Render boot).
--
-- Keep the 22 table names in sync with `create_all_tables()` in `backend/app/main.py`
-- (verified automatically by `backend/tests/core/test_db.py`).

BEGIN;

-- 1. Enable RLS on every application table in `public` (zero permissive policies => deny all
--    for non-bypass roles such as `anon` and `authenticated`).
ALTER TABLE IF EXISTS public.agent_inflight ENABLE ROW LEVEL SECURITY;
ALTER TABLE IF EXISTS public.agent_runs ENABLE ROW LEVEL SECURITY;
ALTER TABLE IF EXISTS public.agent_steps ENABLE ROW LEVEL SECURITY;
ALTER TABLE IF EXISTS public.agent_turns ENABLE ROW LEVEL SECURITY;
ALTER TABLE IF EXISTS public.app_settings ENABLE ROW LEVEL SECURITY;
ALTER TABLE IF EXISTS public.bot_contacts ENABLE ROW LEVEL SECURITY;
ALTER TABLE IF EXISTS public.channel_posts ENABLE ROW LEVEL SECURITY;
ALTER TABLE IF EXISTS public.eligibilities ENABLE ROW LEVEL SECURITY;
ALTER TABLE IF EXISTS public.extraction_cache ENABLE ROW LEVEL SECURITY;
ALTER TABLE IF EXISTS public.extraction_runs ENABLE ROW LEVEL SECURITY;
ALTER TABLE IF EXISTS public.job_runs ENABLE ROW LEVEL SECURITY;
ALTER TABLE IF EXISTS public.notice_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE IF EXISTS public.notice_snapshots ENABLE ROW LEVEL SECURITY;
ALTER TABLE IF EXISTS public.notice_summaries ENABLE ROW LEVEL SECURITY;
ALTER TABLE IF EXISTS public.notice_versions ENABLE ROW LEVEL SECURITY;
ALTER TABLE IF EXISTS public.notices ENABLE ROW LEVEL SECURITY;
ALTER TABLE IF EXISTS public.playground_daily_budgets ENABLE ROW LEVEL SECURITY;
ALTER TABLE IF EXISTS public.playground_ip_budgets ENABLE ROW LEVEL SECURITY;
ALTER TABLE IF EXISTS public.profiles ENABLE ROW LEVEL SECURITY;
ALTER TABLE IF EXISTS public.self_reports ENABLE ROW LEVEL SECURITY;
ALTER TABLE IF EXISTS public.sent_alerts ENABLE ROW LEVEL SECURITY;
ALTER TABLE IF EXISTS public.telegram_updates ENABLE ROW LEVEL SECURITY;

-- 2. Defense in depth: revoke direct privileges on existing and future `public` tables and
--    sequences from Supabase PostgREST roles (`anon`, `authenticated`).
DO $$
DECLARE
    role_name TEXT;
    tbl TEXT;
    app_tables TEXT[] := ARRAY[
        'agent_inflight',
        'agent_runs',
        'agent_steps',
        'agent_turns',
        'app_settings',
        'bot_contacts',
        'channel_posts',
        'eligibilities',
        'extraction_cache',
        'extraction_runs',
        'job_runs',
        'notice_events',
        'notice_snapshots',
        'notice_summaries',
        'notice_versions',
        'notices',
        'playground_daily_budgets',
        'playground_ip_budgets',
        'profiles',
        'self_reports',
        'sent_alerts',
        'telegram_updates'
    ];
BEGIN
    FOREACH role_name IN ARRAY ARRAY['anon', 'authenticated'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = role_name) THEN
            FOREACH tbl IN ARRAY app_tables LOOP
                IF to_regclass(format('public.%I', tbl)) IS NOT NULL THEN
                    EXECUTE format('REVOKE ALL ON TABLE public.%I FROM %I', tbl, role_name);
                END IF;
            END LOOP;
            EXECUTE format('REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM %I', role_name);
            EXECUTE format(
                'ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON TABLES FROM %I',
                role_name
            );
            EXECUTE format(
                'ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON SEQUENCES FROM %I',
                role_name
            );
        END IF;
    END LOOP;
END $$;

COMMIT;

-- 3. Verification query: all 22 tables should appear with rls_enabled = true and
--    anon_select = false / authenticated_select = false.
SELECT
    t.tablename,
    t.rowsecurity AS rls_enabled,
    CASE
        WHEN EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon')
            THEN has_table_privilege('anon', format('public.%I', t.tablename), 'SELECT')
        ELSE NULL
    END AS anon_select,
    CASE
        WHEN EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated')
            THEN has_table_privilege('authenticated', format('public.%I', t.tablename), 'SELECT')
        ELSE NULL
    END AS authenticated_select
FROM pg_tables AS t
WHERE t.schemaname = 'public'
  AND t.tablename IN (
      'agent_inflight',
      'agent_runs',
      'agent_steps',
      'agent_turns',
      'app_settings',
      'bot_contacts',
      'channel_posts',
      'eligibilities',
      'extraction_cache',
      'extraction_runs',
      'job_runs',
      'notice_events',
      'notice_snapshots',
      'notice_summaries',
      'notice_versions',
      'notices',
      'playground_daily_budgets',
      'playground_ip_budgets',
      'profiles',
      'self_reports',
      'sent_alerts',
      'telegram_updates'
  )
ORDER BY t.tablename;
