"""SQL fragments shared by the rule modules."""

from __future__ import annotations

# Ship types that routinely sit still or come alongside for legitimate reasons.
SERVICE_TYPES = ("tug", "fishing", "passenger", "other")

# Positions inside an anchorage / port approach polygon.
IN_EXCLUSION_ZONE = (
    "EXISTS (SELECT 1 FROM exclusion_zones z WHERE z.active AND ST_Intersects(z.geom, {geom}))"
)
