#!/bin/bash
. "$(dirname "$0")/env.sh"
cd "$T10"
case "$1" in
  arm) bash "$U/send.sh" .;bash phase.sh arm; bash "$A/launch-checks.sh" abc;;
  setup) bash phase.sh prepare; bash phase.sh geometry ;;
  load) bash execute-combo.sh;;
  unlock-start|unlock-submit|unlock-done|pulse) bash phase.sh "$1";;
  after) bash after.sh ;;
  archive) bash phase.sh archive;;
  collect)
      name=$(cat diag.id)
      path="/data/local/tmp/yudi-combo-ring-$name-in/combo-ring-$name.tgz"
      export_log=combo-finish.log
      if test -f combo-archive.log;then export_log=combo-archive.log;fi
      hash=$(awk -v path="$path" '{sub(/\r$/,"")} $2==path {print $1}' "${export_log}")
      [[ "$hash" =~ ^[0-9a-f]{64}$ ]]
      test ! -e evidence && test ! -e evidence.tgz || exit 2
      adb_device pull "$path" "$(adb_path "$PWD/evidence.tgz")"
      echo "$hash  evidence.tgz" > evidence.sha256;sha256sum -c evidence.sha256
      python3 -I -c "import tarfile;t=tarfile.open('evidence.tgz'); t.extractall('evidence',filter='data')" ;;
  *) echo "Expected arm|setup|load|pulse|unlock-start|unlock-submit|unlock-done|after|archive|collect" >&2;exit 2;;
esac
