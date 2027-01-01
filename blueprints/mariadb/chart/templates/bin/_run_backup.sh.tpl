#!/bin/bash
# Krateo blueprint addition (#640): runs upstream's backup_mariadb.sh and decides whether it made a backup.
#
#   run_backup.sh scheduled    the CronJob mariadb-backup
#   run_backup.sh first        the Job mariadb-first-backup; does nothing when this database has a checked backup already
#
# The exit code of backup_mariadb.sh is not enough (upstream's shared script ended with 0 on a failed dump and on a failed
# check). A run is good only if it made a new archive and that archive has its .passed file, which is written after the
# archive was restored into the verification server. Everything else exits 1.
#
# A run that is cut off leaves an archive that nobody has checked. Retries must not fill the volume with them, so a run
# first removes what earlier failed runs left, except the newest whole archive: it may be the only backup there is, and the
# next run checks it again. Archives that were there before the first failed run are never removed here.
#
# The volume outlives the database, and backup_mariadb.sh deletes archives by age. So a few backups of a new, empty database
# would push out the last good ones of a lost one. The table krateo_backup_check.first_backup says that this database was backed
# up here before. A database without it that finds archives has the whole folder renamed to archive-before-<date>. Nothing
# deletes that folder, and every run says how much room it takes.
set -u

MODE="${1:-scheduled}"
BASE="${MARIADB_BACKUP_BASE_DIR}"
FOLDER="${BASE}/db/${MARIADB_POD_NAMESPACE}/mariadb"
ARCHIVE_PATH="${FOLDER}/archive"
# The archives that were there before the first run that has not ended well. It exists only after such a run.
KNOWN="${BASE}/.krateo-backup-known"

say() {
  echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) run_backup: $*"
}

# Shown by `kubectl describe pod`, also when the log is gone.
note() {
  echo "$*" 2>/dev/null > /dev/termination-log || true
}

# What the folders set aside take, or nothing when there are none.
earlier() {
  local folders
  folders="$(find "${FOLDER}" -maxdepth 1 -type d -name 'archive-before-*' 2>/dev/null)"
  [ -n "${folders}" ] || return 0
  echo "Archives of an earlier database take $(du -shc ${folders} 2>/dev/null | awk 'END {print $1}') in ${FOLDER}/archive-before-*," \
    "and the volume is $(df -P "${BASE}" 2>/dev/null | awk 'END {print $5}') full. Nothing deletes them: remove them by hand when they are no longer needed."
}

failed() {
  local message
  message="BACKUP FAILED: $* $(earlier)"
  say "${message}"
  note "${message}"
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
    # Shorter than the 6 hours after which mariadb-first-backup is stopped, so that it can still end with a reason.
    if flock -w 18000 9; then LOCKED=yes; fi
  fi
fi
[ "${LOCKED}" = yes ] || say "WARNING: no lock on this volume, so nothing that earlier runs left is removed"

# An error is not an answer: only a clear "no such table" may move archives.
marked="$(sql "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema = 'krateo_backup_check' AND table_name = 'first_backup'")" \
  || failed "the database does not answer, or refuses the login"
case "${marked}" in
  1) ;;
  0)
    if [ -n "$(find "${ARCHIVE_PATH}" -name '*.tar.gz' 2>/dev/null | head -n 1)" ]; then
      [ "${LOCKED}" = yes ] || failed "${ARCHIVE_PATH} holds archives of another database, and without a lock they cannot be moved safely. Rename that folder by hand."
      aside="${FOLDER}/archive-before-$(date -u +%Y%m%dT%H%M%SZ)"
      # One rename, quarantine included: a run that is cut off here leaves either the old folder or the new one.
      mv -T -- "${ARCHIVE_PATH}" "${aside}" || failed "cannot rename ${ARCHIVE_PATH}, which holds archives of another database"
      mkdir -p "${ARCHIVE_PATH}" || failed "cannot write to the backup volume ${BASE}"
      rm -f "${KNOWN}"
      say "this database was never backed up here: the archives of another one are now in ${aside}"
    fi
    # Only after the move. It is also the database that backup_mariadb.sh needs: it fails on a server without one.
    sql "CREATE DATABASE IF NOT EXISTS krateo_backup_check;
      CREATE TABLE IF NOT EXISTS krateo_backup_check.first_backup (id INT PRIMARY KEY);" \
      || failed "the database refuses to note that it is backed up here"
    ;;
  *) failed "the database gave no clear answer: ${marked}" ;;
esac

if [ "${MODE}" = first ]; then
  done_before="$(sql 'SELECT COUNT(*) FROM krateo_backup_check.first_backup WHERE id = 2' 2>/dev/null)"
  if [ "${done_before}" = 1 ] && ls "${ARCHIVE_PATH}"/*.passed > /dev/null 2>&1; then
    say "this database has a checked backup already: nothing to do"
    exit 0
  fi
fi

kept=""
if [ "${LOCKED}" = yes ]; then
  # What a killed run left half written: it can fill the volume and then stop every later run before it writes anything.
  rm -f -- "${ARCHIVE_PATH}"/*.partial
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
  # Without the kept one, so that the next run can still remove it. grep ends with 1 when no line is left, with 2 on a full volume.
  { archives | grep -vxF -- "${kept:-none}" || [ $? = 1 ]; } > "${KNOWN}.new" && mv -f "${KNOWN}.new" "${KNOWN}" \
    || failed "cannot write to the backup volume ${BASE}: is it full?"
fi

before="$(archives)"
# backup_mariadb.sh deletes by age BEFORE it checks, and counts an archive that nobody checked like a good one. So while there is
# one, this run deletes nothing: otherwise the last checked archive could go, and the unchecked ones fail afterwards.
for archive in ${before}; do
  if [ ! -f "${archive}.passed" ]; then
    say "${archive} is not checked yet: this run deletes no archive by age"
    export MARIADB_LOCAL_BACKUP_DAYS_TO_KEEP=0
    break
  fi
done
/tmp/start_verification_server.sh 9>&- &
/tmp/backup_mariadb.sh 9>&-
code=$?

new="$(LC_ALL=C comm -13 <(printf '%s\n' "${before}") <(archives))"
[ -n "${new}" ] || failed "this run left no archive in ${ARCHIVE_PATH}. Either the dump failed, or the archive did not pass its check and is in ${ARCHIVE_PATH}/quarantine: $(ls -1t "${ARCHIVE_PATH}/quarantine" 2>/dev/null | head -n 3 | tr '\n' ' ')"
[ "${code}" = 0 ] || failed "backup_mariadb.sh ended with ${code}"
for archive in ${new}; do
  [ -f "${archive}.passed" ] || failed "${archive} was written but not checked"
done

rm -f "${KNOWN}"
if [ "${MODE}" = first ]; then
  sql "REPLACE INTO krateo_backup_check.first_backup VALUES (2);" || say "WARNING: could not note the first backup; the next upgrade makes one more"
fi
say "BACKUP OK:" ${new}
notice="$(earlier)"
if [ -n "${notice}" ]; then
  say "WARNING: ${notice}"
  note "BACKUP OK. WARNING: ${notice}"
fi
exit 0
