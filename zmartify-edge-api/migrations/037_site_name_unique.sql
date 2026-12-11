CREATE UNIQUE INDEX IF NOT EXISTS idx_sites_domain_name_unique ON sites(domain_id, lower(trim(name)));
