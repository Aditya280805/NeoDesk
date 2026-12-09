DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'neodesk_collector') THEN
        GRANT DELETE ON fno.quotes_history TO neodesk_collector;
    END IF;
END
$$;
