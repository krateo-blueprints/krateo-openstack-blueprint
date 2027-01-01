#!/bin/bash
# Krateo blueprint addition (#640): runs upstream's backup_mariadb.sh and decides whether it made a backup.
#
#   run_backup.sh scheduled    the CronJob mariadb-backup
#   run_backup.sh first        the Job mariadb-first-backup; does nothing when this database has a checked backup already
#
# backup_mariadb.sh exits 0 when a dump fails, and also when the check of the new archive fails and the archive goes to
# quarantine. So its exit code says nothing. A run is good only if it made a new archive and that archive has its
# .passed file, which is written after the archive was restored into the verification server. Everything else exits 1.
#
# A run that is cut off leaves an archive that nobody has checked. Retries must not fill the volume with them, so a run
# first removes what earlier failed runs left, except the newest whole archive: it may be the only backup there is, and the
# next run checks it again. Archives that were there before the first failed run are never removed here.
set -u

MODE="${1:-scheduled}"
BASE="${MARIADB_BACKUP_BASE_DIR}"
ARCHIVE_PATH="${BASE}/db/${MARIADB_POD_NAMESPACE}/mariadb/archive"
# The archives that were there before the first run that has not ended well. It exists only after such a run.
KNOWN="${BASE}/.krateo-backup-known"

say() {
  echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) run_backup: $*"
}

failed() {
  say "BACKUP FAILED: $*"
  # Shown by `kubectl describe pod`, also when the log is gone.
  echo "BACKUP FAILED: $*" 2>/dev/null > /dev/termination-log || true
  exit 1
}

archives() {
  find "${ARCHIVE_PATH}" -maxdepth 1 -name '*.tar.gz' 2>/dev/null | LC_ALL=C sort
}

sql() {
  mariadb --defaults-file=/etc/mysql/admin_user.cnf --connect-timeout 10 --silent --skip-column-names -e "$1"
}

mkdir -p "${ARCHIVE_PATH}" || failed "cannot write to the backup volume ${BASE}"

# The first backup and the scheduled one can fall together, and each would check the archive the other is still writing.
LOCKED=no
if exec 9> "${BASE}/.krateo-backup.lock"; then
  if flock -n 9; then
    LOCKED=yes
  else
    say "another backup is running, or the volume has no locks: waiting for it"
    if flock -w 21600 9; then LOCKED=yes; fi
  fi
fi
[ "${LOCKED}" = yes ] || say "WARNING: no lock on this volume, so nothing that earlier runs left is removed"

if [ "${MODE}" = first ]; then
  done_before="$(sql 'SELECT COUNT(*) FROM krateo_backup_check.first_backup WHERE id = 2' 2>/dev/null)"
  if [ "${done_before}" = 1 ] && ls "${ARCHIVE_PATH}"/*.passed > /dev/null 2>&1; then
    say "this database has a checked backup already: nothing to do"
    exit 0
  fi
  # backup_mariadb.sh fails on a server without a database, which is what a new install is.
  sql "CREATE DATABASE IF NOT EXISTS krateo_backup_check;
    CREATE TABLE IF NOT EXISTS krateo_backup_check.first_backup (id INT PRIMARY KEY);
    REPLACE INTO krateo_backup_check.first_backup VALUES (1);" \
    || failed "the database does not answer, or refuses the login"
fi

kept=""
if [ "${LOCKED}" = yes ]; then
  if [ -f "${KNOWN}" ]; then
    for archive in $(archives | LC_ALL=C sort -r); do
      if [ -f "${archive}.passed" ] || grep -qxF -- "${archive}" "${KNOWN}"; then
        continue
      fi
      if [ -z "${kept}" ] && tar tzf "${archive}" > /dev/null 2>&1; then
        kept="${archive}"
        say "an earlier run left ${archive} unchecked: it is checked again now"
      else
        say "removing ${archive}: an earlier run left it unchecked"
        rm -f -- "${archive}"
      fi
    done
  fi
  # Without the kept one, so that the next run can still remove it.
  { archives | grep -vxF -- "${kept:-none}" || true; } > "${KNOWN}.new" && mv -f "${KNOWN}.new" "${KNOWN}" \
    || failed "cannot write to the backup volume ${BASE}: is it full?"
fi

before="$(archives)"
/tmp/start_verification_server.sh 9>&- &
/tmp/backup_mariadb.sh 9>&-
code=$?

new="$(LC_ALL=C comm -13 <(printf '%s\n' "${before}") <(archives))"
[ "${code}" = 0 ] || failed "backup_mariadb.sh ended with ${code}"
[ -n "${new}" ] || failed "this run left no archive in ${ARCHIVE_PATH}. Either the dump failed, or the archive did not pass its check and is in ${ARCHIVE_PATH}/quarantine: $(ls -1t "${ARCHIVE_PATH}/quarantine" 2>/dev/null | head -n 3 | tr '\n' ' ')"
for archive in ${new}; do
  [ -f "${archive}.passed" ] || failed "${archive} was written but not checked"
done

rm -f "${KNOWN}"
if [ "${MODE}" = first ]; then
  sql "REPLACE INTO krateo_backup_check.first_backup VALUES (2);" || say "WARNING: could not note the first backup; the next upgrade makes one more"
fi
say "BACKUP OK:" ${new}
exit 0
