-- 3D scans (GLB), split into pieces because a D1 row holds at most 2 MB
CREATE TABLE IF NOT EXISTS scan_chunks (
  no TEXT NOT NULL,
  idx INTEGER NOT NULL,
  data BLOB NOT NULL,
  PRIMARY KEY (no, idx)
);
