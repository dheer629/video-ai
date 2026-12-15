-- Video Studio schema v1
CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE brands (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, data TEXT NOT NULL DEFAULT '{}', created REAL NOT NULL);
CREATE TABLE projects (
  id INTEGER PRIMARY KEY, brand_id INTEGER REFERENCES brands(id), name TEXT NOT NULL, kind TEXT NOT NULL,
  facts TEXT NOT NULL DEFAULT '{}', created REAL NOT NULL, updated REAL NOT NULL);
CREATE TABLE assets (
  id INTEGER PRIMARY KEY, project_id INTEGER REFERENCES projects(id), path TEXT NOT NULL, size INTEGER NOT NULL,
  mtime REAL NOT NULL, hash TEXT NOT NULL, kind TEXT NOT NULL, probe TEXT NOT NULL, status TEXT NOT NULL,
  error TEXT, label TEXT, proxy TEXT, thumb TEXT, waveform TEXT, created REAL NOT NULL);
CREATE INDEX assets_project ON assets(project_id);
CREATE TABLE timeline_versions (
  id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id), version INTEGER NOT NULL,
  schema INTEGER NOT NULL, data TEXT NOT NULL, note TEXT, created REAL NOT NULL, UNIQUE(project_id, version));
CREATE TABLE jobs (
  id INTEGER PRIMARY KEY, kind TEXT NOT NULL, project_id INTEGER, payload TEXT NOT NULL, status TEXT NOT NULL,
  priority INTEGER NOT NULL DEFAULT 0, progress REAL NOT NULL DEFAULT 0, eta REAL, output TEXT, error TEXT,
  attempts INTEGER NOT NULL DEFAULT 0, cancel INTEGER NOT NULL DEFAULT 0, worker TEXT, pid INTEGER,
  created REAL NOT NULL, started REAL, finished REAL, recovery TEXT);
CREATE INDEX jobs_status ON jobs(status, priority DESC, id);
CREATE TABLE renders (
  id INTEGER PRIMARY KEY, project_id INTEGER, job_id INTEGER, timeline_version INTEGER, output TEXT NOT NULL,
  sha256 TEXT NOT NULL, preset TEXT NOT NULL, settings TEXT NOT NULL, validation TEXT NOT NULL,
  app_version TEXT NOT NULL, ffmpeg_version TEXT NOT NULL, created REAL NOT NULL);
