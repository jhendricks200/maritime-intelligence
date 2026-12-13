"""Offline selection from active bundles and an existing local coastline dataset."""
import hashlib
import json
import sys
from datetime import datetime
from pathlib import Path

from pyproj import CRS, Transformer
from shapely.geometry import Point, box, shape
from shapely.ops import transform, unary_union

root = Path(__file__).resolve().parents[1]
coast = Path(sys.argv[1])
land = unary_union([shape(f['geometry']) for f in json.loads(coast.read_text())['features']])
rows = []
for file in (root / 'evidence').glob('*/event.json'):
    data = json.loads(file.read_text())
    event = data['anomaly']
    matches = event['details'].get('watchlist_matches', [])
    if event['type'] != 'loitering' or not matches:
        continue
    lat, lon = event['lat'], event['lon']
    if lat is None or lon is None:
        continue
    # Clip far away from the target to avoid projection singularities. Artificial
    # clip edges are hundreds of km away and cannot satisfy the 30 km criterion.
    nearby = land.intersection(box(lon-3, lat-3, lon+3, lat+3))
    project = Transformer.from_crs('EPSG:4326', CRS.from_proj4(f'+proj=aeqd +lat_0={lat} +lon_0={lon} +datum=WGS84 +units=m'), always_xy=True).transform
    distance = transform(project, nearby.boundary).distance(Point(0, 0)) / 1000
    duration = (datetime.fromisoformat(event['end_ts']) - datetime.fromisoformat(event['start_ts'])).total_seconds()/3600
    rows.append({'bundle': str(file.parent), 'duration_hours':duration,'coast_distance_km':distance,'on_land':land.covers(Point(lon,lat)), 'event':event})
rows.sort(key=lambda r: (-r['duration_hours'], r['event']['id']))
eligible = [r for r in rows if r['coast_distance_km'] <= 30 and not r['on_land']]
report = {'method':'Distance from representative event point to local Natural Earth land boundary, WGS84 local azimuthal equidistant projection; approximate coastline, not scene verification.', 'coastline_file':str(coast),'coastline_sha256':hashlib.sha256(coast.read_bytes()).hexdigest(),'examined':len(rows),'eligible':len(eligible),'ranking':rows}
out_dir = root / 'outputs'
out_dir.mkdir(parents=True, exist_ok=True)
(out_dir / 'satellite-selection.json').write_text(json.dumps(report, indent=2) + '\n')
print(json.dumps({'examined':len(rows),'eligible':len(eligible),'best':eligible[0] if eligible else None},indent=2))
