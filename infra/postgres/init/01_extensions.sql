-- =============================================================================
-- RideFlow PostgreSQL initialisation script
-- Runs automatically on first container start (empty volume).
-- Creates the PostGIS extension in the rideflow database.
-- =============================================================================

-- Enable PostGIS (geometry types, spatial functions)
CREATE EXTENSION IF NOT EXISTS postgis;

-- Enable PostGIS topology (optional, useful for road networks)
CREATE EXTENSION IF NOT EXISTS postgis_topology;

-- Enable fuzzy string matching (useful for location name search)
CREATE EXTENSION IF NOT EXISTS fuzzystrmatch;

-- Enable UUID generation (primary keys in Milestone 3)
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";

-- Enable pgcrypto (password hashing fallback)
CREATE EXTENSION IF NOT EXISTS pgcrypto;

-- Verify extensions installed correctly
SELECT name, default_version, installed_version
FROM   pg_available_extensions
WHERE  name IN ('postgis', 'postgis_topology', 'fuzzystrmatch', 'uuid-ossp', 'pgcrypto')
ORDER  BY name;
