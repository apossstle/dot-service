BEGIN;

CREATE EXTENSION IF NOT EXISTS postgis WITH SCHEMA public;

CREATE TABLE IF NOT EXISTS polygons (
    id text PRIMARY KEY,
    name text NOT NULL,
    owner_id text NOT NULL,
    geometry geometry(Geometry, 4326) NOT NULL,
    properties jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    is_valid boolean GENERATED ALWAYS AS (ST_IsValid(geometry, 0)) STORED,
    CONSTRAINT polygons_supported_geometry
        CHECK (GeometryType(geometry) IN ('POLYGON', 'MULTIPOLYGON') AND NOT ST_IsEmpty(geometry))
);

CREATE INDEX IF NOT EXISTS polygons_geometry_gist ON polygons USING gist (geometry);
CREATE INDEX IF NOT EXISTS polygons_owner_id_idx ON polygons (owner_id);

COMMIT;
