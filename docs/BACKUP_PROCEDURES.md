# Backup & Restore Procedures

Knowledge Graph backup and disaster recovery documentation.

## Service Level Objectives

| Metric | Target | Description |
|--------|--------|-------------|
| **RTO** | 1 hour | Recovery Time Objective - maximum acceptable downtime |
| **RPO** | 24 hours | Recovery Point Objective - maximum acceptable data loss |

## Components Backed Up

| Component | Type | Backup Method | Location |
|-----------|------|---------------|----------|
| Qdrant | Vector database | Snapshot API | `/backups/kg/YYYYMMDD/qdrant_knowledge_events.snapshot` |
| Neo4j | Graph database | neo4j-admin dump | `/backups/kg/YYYYMMDD/neo4j.dump` |
| kg-events | Event files | tar.gz archive | `/backups/kg/YYYYMMDD/kg-events.tar.gz` |

## Backup Schedule

| Schedule | Time | Retention |
|----------|------|-----------|
| Daily | 02:00 AM | 30 days |

### Cron Configuration

```bash
# Add to crontab: crontab -e
0 2 * * * /home/pook/engineer-team/deployment/backup-kg.sh >> /var/log/kg-backup.log 2>&1
```

### Prerequisites

```bash
# Create backup directory with proper permissions
sudo mkdir -p /backups/kg
sudo chown pook:pook /backups/kg
```

---

## Running Backups

### Manual Backup

```bash
cd /home/pook/engineer-team
./deployment/backup-kg.sh
```

### Expected Output

```
[HH:MM:SS] INFO  Starting Knowledge Graph backup...
[HH:MM:SS] INFO  Backup directory: /backups/kg/20260115
[HH:MM:SS] INFO  Creating Qdrant snapshot for knowledge_events collection...
[HH:MM:SS] INFO  Snapshot created: <snapshot-name>
[HH:MM:SS] INFO  Downloading snapshot...
[HH:MM:SS] INFO  Qdrant backup completed: <size>
[HH:MM:SS] INFO  Creating Neo4j database dump...
[HH:MM:SS] INFO  Neo4j backup completed: <size>
[HH:MM:SS] INFO  Archiving .kg-events/ directory...
[HH:MM:SS] INFO  Events backup completed: <count> files, <size>
[HH:MM:SS] INFO  Creating backup manifest...
[HH:MM:SS] INFO  Cleaning up backups older than 30 days...
[HH:MM:SS] INFO  Backup completed successfully!
[HH:MM:SS] INFO  Total size: <size>
[HH:MM:SS] INFO  Location: /backups/kg/20260115
```

### Environment Variables

| Variable | Default | Description |
|----------|---------|-------------|
| `QDRANT_HOST` | localhost | Qdrant server host |
| `QDRANT_PORT` | 6333 | Qdrant server port |
| `NEO4J_CONTAINER` | neo4j | Neo4j Docker container name |

---

## Restore Procedures

### List Available Backups

```bash
./deployment/restore-kg.sh --list
```

### Full Restore

```bash
./deployment/restore-kg.sh YYYYMMDD
```

Example:
```bash
./deployment/restore-kg.sh 20260115
```

### Partial Restore (Single Component)

```bash
# Restore only Qdrant
./deployment/restore-kg.sh 20260115 --component qdrant

# Restore only Neo4j
./deployment/restore-kg.sh 20260115 --component neo4j

# Restore only events
./deployment/restore-kg.sh 20260115 --component events
```

### Dry-Run (Preview)

```bash
./deployment/restore-kg.sh 20260115 --dry-run
```

### Skip Confirmation (Automation)

```bash
./deployment/restore-kg.sh 20260115 --force
```

### Restore Environment Variables

| Variable | Default | Description |
|----------|---------|-------------|
| `QDRANT_HOST` | localhost | Qdrant server host |
| `QDRANT_PORT` | 6333 | Qdrant server port |
| `NEO4J_CONTAINER` | engineer-team-neo4j | Neo4j Docker container name |
| `NEO4J_PASSWORD` | default_password | Neo4j authentication password |

---

## Disaster Recovery Runbook

### Scenario: Complete System Failure

**Estimated Time:** 30-45 minutes

1. **Identify latest valid backup**
   ```bash
   ./deployment/restore-kg.sh --list
   ```

2. **Ensure services are running**
   ```bash
   docker compose up -d neo4j qdrant
   ```

3. **Wait for services to initialize** (2-3 minutes)
   ```bash
   # Check Qdrant
   curl -s http://localhost:6333/collections | jq .

   # Check Neo4j
   docker exec engineer-team-neo4j neo4j status
   ```

4. **Execute full restore**
   ```bash
   ./deployment/restore-kg.sh YYYYMMDD --force
   ```

5. **Verify restoration**
   ```bash
   # Qdrant points count
   curl -s http://localhost:6333/collections/knowledge_events | jq '.result.points_count'

   # Neo4j node count
   docker exec engineer-team-neo4j cypher-shell -u neo4j -p PASSWORD \
     "MATCH (n) RETURN count(n)"

   # Events file count
   find .kg-events -name "*.json" | wc -l
   ```

### Scenario: Single Component Failure

**Qdrant Recovery:**
```bash
./deployment/restore-kg.sh YYYYMMDD --component qdrant --force
```

**Neo4j Recovery:**
```bash
./deployment/restore-kg.sh YYYYMMDD --component neo4j --force
```

**Events Recovery:**
```bash
./deployment/restore-kg.sh YYYYMMDD --component events --force
```

---

## Troubleshooting

### Backup Failures

| Symptom | Cause | Resolution |
|---------|-------|------------|
| "Failed to create Qdrant snapshot" | Qdrant service down | `docker compose up -d qdrant` |
| "Failed to create Neo4j dump" | Neo4j stop failed | `docker restart neo4j` then retry |
| "Permission denied" on backup dir | Wrong ownership | `sudo chown -R pook:pook /backups/kg` |
| Partial backup created | Script interrupted | Remove partial dir, retry: `rm -rf /backups/kg/YYYYMMDD` |

### Restore Failures

| Symptom | Cause | Resolution |
|---------|-------|------------|
| "Cannot connect to Qdrant" | Service not running | `docker compose up -d qdrant` |
| "Neo4j container not found" | Wrong container name | Set `NEO4J_CONTAINER=<correct-name>` |
| "Failed to upload Qdrant snapshot" | Corrupted snapshot | Try older backup |
| Neo4j won't start after restore | Database corruption | Delete data volume, restore again |
| "Invalid JSON files" in events | Archive corruption | Restore from older backup |

### Common Commands

```bash
# Check Qdrant health
curl -s http://localhost:6333/health

# Check Neo4j status
docker exec engineer-team-neo4j neo4j status

# View backup manifest
cat /backups/kg/YYYYMMDD/manifest.json | jq .

# Check backup sizes
du -sh /backups/kg/*

# View backup logs
tail -50 /var/log/kg-backup.log
```

---

## Backup Verification

### Weekly Verification Checklist

- [ ] Confirm daily backups are running (`ls -la /backups/kg/`)
- [ ] Check backup sizes are consistent
- [ ] Verify manifest.json shows all components as `true`
- [ ] Review `/var/log/kg-backup.log` for errors
- [ ] Test restore with `--dry-run` flag

### Monthly Restore Test

1. Spin up test environment
2. Execute full restore to test instance
3. Verify data integrity
4. Document any issues

---

## Backup File Structure

```
/backups/kg/
└── YYYYMMDD/
    ├── manifest.json                    # Backup metadata
    ├── qdrant_knowledge_events.snapshot # Qdrant collection snapshot
    ├── neo4j.dump                       # Neo4j database dump
    └── kg-events.tar.gz                 # .kg-events/ archive
```

### Manifest Format

```json
{
    "backup_date": "2026-01-15T02:00:00+00:00",
    "backup_type": "knowledge_graph",
    "components": {
        "qdrant": true,
        "neo4j": true,
        "kg_events": true
    },
    "sizes": {
        "qdrant": "150M",
        "neo4j": "85M",
        "kg_events": "12M"
    },
    "retention_days": 30
}
```

---

## Contact & Escalation

For backup/restore issues that cannot be resolved with this guide:

1. Check service logs for detailed errors
2. Review recent changes to backup scripts
3. Escalate to infrastructure team with:
   - Backup date attempted
   - Full error output
   - Service status (`docker ps`)
   - Disk space (`df -h`)
