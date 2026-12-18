#!/usr/bin/env bash
# In-place upgrade of an existing HTTPS Compose installation. Run as the Docker operator.
set -Eeuo pipefail
umask 077
live=$(cd "${1:?existing project directory required}/deploy" && pwd -P)
host=${2:?HTTPS hostname required}
src=$(cd "$(dirname "$0")/../.." && pwd -P)
[[ $host =~ ^[a-zA-Z0-9.-]+$ && $src =~ ^/[a-zA-Z0-9_./-]+$ && $src != "${live%/deploy}" ]]
cd "$live"
exec 9>"$live/.release.lock"
flock -n 9 || { echo 'Another release is running.' >&2; exit 1; }
for f in production.env docker-compose.production{,.https}.yml certs/{fullchain,privkey}.pem nginx/https.conf; do
  [[ -s $f ]] || { echo "Missing $live/$f" >&2; exit 1; }
done
dc=(docker compose -p agent_robot --env-file "$live/production.env" -f "$live/docker-compose.production.yml" -f "$live/docker-compose.production.https.yml")
"${dc[@]}" config -q
for service in postgres redis backend frontend; do
  id=$("${dc[@]}" ps -q "$service")
  [[ -n $id && $(docker inspect -f '{{.State.Running}}' "$id") == true ]] || { echo "Not running: $service"; exit 1; }
  if [[ $service == backend || $service == frontend ]]; then
    [[ $(docker inspect -f '{{index .Config.Labels "com.docker.compose.project.working_dir"}}' "$id") == "$live" ]] || { echo 'Wrong Compose project directory'; exit 1; }
  fi
done
db() { "${dc[@]}" exec -T postgres sh -ec 'exec psql -XAtq -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "$1"' sh "$1"; }
revision() { db 'SELECT version_num FROM alembic_version'; }
idle() {
  local count
  count=$(db "SELECT count(*) FROM runs WHERE status IN ('queued','running')")
  [[ $count == 0 ]] || { echo "Active or pending runs: $count. Release paused."; return 1; }
}
current=$(revision)
echo "Database revision: $current"
case "$current" in
  20260821_0010|20261213_0011) ;;
  *) echo 'Unexpected schema, review pending migrations first.' >&2; exit 1;;
esac
stamp=$(date -u +%Y%m%dT%H%M%SZ)
mkdir -p "$HOME/zenmop-backups"
save=$(mktemp -d "$HOME/zenmop-backups/$stamp-XXXXXX")
echo "Backup directory: $save"
printf '%s\n' "$src" > "$save/source"
printf '%s\n' "$current" > "$save/previous-schema"
tar -czf "$save/deploy.tgz" production.env docker-compose.production{,.https}.yml nginx certs
tar -tzf "$save/deploy.tgz" >/dev/null
for service in backend frontend; do
  image=$(docker inspect -f '{{.Image}}' "$("${dc[@]}" ps -q "$service")")
  docker image tag "$image" "zenmop-$service:before-$stamp"
  printf '  %s:\n    image: zenmop-%s:before-%s\n' "$service" "$service" "$stamp" >>"$save/old-services"
  printf '  %s:\n    image: zenmop-%s:release-%s\n' "$service" "$service" "$stamp" >>"$save/new-services"
done
for mode in old new; do
  { echo 'services:'; cat "$save/$mode-services"; } >"$save/$mode.yml"
  "${dc[@]}" -f "$save/$mode.yml" config -q
done
new() { "${dc[@]}" -f "$save/new.yml" "$@"; }
switch_apps() {
  "${dc[@]}" -f "$save/$1.yml" up -d --no-deps --no-build --pull never --force-recreate backend || return 1
  local i id
  id=$("${dc[@]}" ps -q backend) || return 1
  for i in {1..60}; do
    if [[ $(docker inspect -f '{{.State.Health.Status}}' "$id") == healthy ]]; then
      "${dc[@]}" -f "$save/$1.yml" up -d --no-deps --no-build --pull never --force-recreate frontend || return 1
      return 0
    fi
    sleep 3
  done
  return 1
}
probe() {
  curl -fsS --max-time 10 --noproxy '*' --resolve "$host:443:127.0.0.1" "https://$host$1"
}
verify() {
  local i
  for i in {1..15}; do
    if probe / >"$save/index.html" && grep -q '/assets/' "$save/index.html" &&
      probe /api/v1/health/ready | python3 -c 'import sys,json; d=json.load(sys.stdin)["data"]; print(d); sys.exit(0 if d["status"]=="ready" and d["dependencies"].get("postgresql")=="available" and d["dependencies"].get("redis")=="available" and d["dependencies"].get("vector_store")=="available" and d["dependencies"].get("model")=="available" else 1)'; then
      return 0
    fi
    sleep 2
  done
  return 1
}
# Preserve exact Compose arguments for later maintenance without copying any secrets.
printf '#!/usr/bin/env bash\nset -eu\ncd %q\nexec ' "$live" >"$save/compose.sh"
printf '%q ' "${dc[@]}" -f "$save/new.yml" >>"$save/compose.sh"
printf '"$@"\n' >>"$save/compose.sh"
echo '[1/4] Building both images with the live services still running'
command -v python3 >/dev/null
probe / > /dev/null
probe /api/v1/health/ready > /dev/null
docker build -f "$src/backend/Dockerfile" -t "zenmop-backend:release-$stamp" "$src"
docker build -f "$src/deploy/frontend.Dockerfile" -t "zenmop-frontend:release-$stamp" "$src"
new run --rm --no-deps -T backend python -c 'from backend.app.main import app; print("Backend import OK")'
echo '[2/4] Saving and checking PostgreSQL, uploads and runtime'
idle
"${dc[@]}" exec -T postgres sh -ec 'pg_dump -Fc -U "$POSTGRES_USER" -d "$POSTGRES_DB"' >"$save/database.dump"
"${dc[@]}" exec -T postgres pg_restore -f /dev/null <"$save/database.dump"
for dir in data/uploads runtime; do
  "${dc[@]}" exec -T backend tar -C "/app/$dir" -czf - . >"$save/${dir##*/}.tgz"
  tar -tzf "$save/${dir##*/}.tgz" >/dev/null
done
echo '[3/4] Applying only the reviewed additive migration'
idle
[[ $(revision) == "$current" ]]
if [[ $current == 20260821_0010 ]]; then
  new run --rm --no-deps -T backend alembic -c backend/alembic.ini upgrade 20261213_0011
fi
[[ $(revision) == 20261213_0011 ]]
[[ $(db "SELECT to_regclass('public.model_token_usage') IS NOT NULL") == t ]]
idle
recover() {
  trap - EXIT INT TERM HUP
  echo "Switch failed. Restoring previous app images. Backups: $save" >&2
  if switch_apps old && verify; then
    echo 'Previous application restored. Additive schema retained.' >&2
  else
    echo "Manual check required. Previous image override: $save/old.yml" >&2
  fi
  exit 1
}
echo '[4/4] Switching only backend and frontend'
trap recover EXIT
trap 'exit 1' INT TERM HUP
switch_apps new
verify
for service in backend frontend; do
  [[ $(docker inspect -f '{{.Image}}' "$(new ps -q "$service")") == "$(docker image inspect -f '{{.Id}}' "zenmop-$service:release-$stamp")" ]]
done
trap - EXIT INT TERM HUP
echo "Manage this version: bash $save/compose.sh ps"
echo "ZENMOP UPDATE OK | https://$host | source: $src | backup: $save"
