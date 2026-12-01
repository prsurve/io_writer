# RDR IO Writers

Resilient I/O data writer workloads designed for Regional Disaster Recovery (RDR) and Metro-DR failover testing across MySQL, MongoDB, and FileBrowser.

## Container Repositories

| Workload | Container Repository | Status |
| :--- | :--- | :--- |
| **MySQL Data Writer** | `quay.io/ocsci/mysql_data_write` | [![Docker Repository on Quay](https://quay.io/repository/ocsci/mysql_data_write/status "Docker Repository on Quay")](https://quay.io/repository/ocsci/mysql_data_write) |
| **MongoDB Data Writer** | `quay.io/ocsci/mongodb_data_write` | [![Docker Repository on Quay](https://quay.io/repository/ocsci/mongodb_data_write/status "Docker Repository on Quay")](https://quay.io/repository/ocsci/mongodb_data_write) |
| **FileBrowser Data Writer** | `quay.io/ocsci/filebrowser_data_write` | [![Docker Repository on Quay](https://quay.io/repository/ocsci/filebrowser_data_write/status "Docker Repository on Quay")](https://quay.io/repository/ocsci/filebrowser_data_write) |

---

## Features for RDR Testing

1. **RPO Measurement**: Continuous monotonic sequence IDs and high-precision UTC timestamps on every acknowledged write to detect any missing data windows.
2. **RTO Measurement**: Automatic outage detection and recovery timing with millisecond resolution (`[RTO] RECOVERED`).
3. **Data Corruption Verification**: Cryptographic SHA-256 checksums embedded with every record/file and verified on read-back.
4. **Data Loss & Gap Detection**: Built-in verification logic scanning for sequence gaps across failover periods.
5. **High Availability & Reconnection**: Non-terminating retry loops with exponential backoff and graceful `SIGTERM`/`SIGINT` handling.
