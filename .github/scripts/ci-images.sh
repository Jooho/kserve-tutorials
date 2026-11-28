#!/usr/bin/env bash
# Share large images between the e2e jobs of one workflow run (backlog A10).
#
#   ci-images.sh list                       the images (`./tut images`: catalog/images.yaml,
#                                           for the versions and tutorials CI runs)
#   ci-images.sh save <dir>                 pull each of them once (with retries) and
#                                           write <dir>/<name>.tar
#   ci-images.sh load <dir> <tutorial dir> [<KServe version>]
#                                           wait for the Kind nodes, then import the
#                                           archives of the images that tutorial names
#                                           and of KServe's own images of that version
#
# Why: each e2e job creates its own Kind cluster, and the kubelet of every
# cluster pulled the same multi-GB image from the registry. Several jobs at
# once ran into the registry's limits (429 Too Many Requests, "Data limit
# exceeded": PR #49, #55, #58). `load` runs in the background while the
# tutorial sets up its cluster; if it is late or fails, the kubelet pulls the
# image as before, so a job is never worse off than without it.
set -euo pipefail
root="$(cd "$(dirname "$0")/../.." && pwd)"
images() { "$root/tut" images; }
archive() { echo "$1/$(echo "$2" | tr '/:' '__').tar"; }

case "${1:-}" in
  list) images ;;
  save)
    dir="${2:?directory}"; mkdir -p "$dir"
    images | while read -r img src _; do
      [ -n "$img" ] || continue
      out=$(archive "$dir" "$img")
      [ -s "$out" ] && { echo "have $img"; continue; }
      ok=""
      for try in 1 2 3 4 5 6; do
        if docker pull -q "${src:-$img}"; then ok=1; break; fi
        [ "$try" = 6 ] && break
        echo "pull of ${src:-$img} failed (try $try), waiting $((try * 30))s"; sleep $((try * 30))
      done
      [ -n "$ok" ] || { echo "::warning::cannot pull ${src:-$img}; the jobs will pull $img themselves"; continue; }
      # the catalog says src is the same image under another name: give it the name the tutorials use
      [ -z "$src" ] || [ "$src" = "$img" ] || docker tag "$src" "$img"
      docker save -o "$out" "$img"
      echo "saved $img (from ${src:-$img}): $(du -h "$out" | cut -f1)"
    done
    ;;
  load)
    dir="${2:?directory}"; tutorial="${3:?tutorial directory}"
    cluster="${KIND_CLUSTER_NAME:-kind}"
    todo=()
    version="${4:-}"                # the KServe version of this job
    while read -r img _ ver; do
      [ -n "$img" ] || continue
      out=$(archive "$dir" "$img")
      [ -s "$out" ] || continue
      if [ -n "$ver" ]; then        # KServe's own image: for the jobs of that version
        [ "$ver" = "$version" ] && todo=("$out" "${todo[@]}")       # small and needed first
      elif grep -rqF "$img" "$tutorial" --exclude-dir=revisions --include='*.md' --include='*.yaml' --include='*.yml'; then
        todo+=("$out")
      fi
    done < <(images)
    [ "${#todo[@]}" -gt 0 ] || { echo "ci-images: nothing to load for $tutorial"; exit 0; }
    echo "ci-images: waiting for the nodes of Kind cluster '$cluster'"
    nodes=""
    for _ in $(seq 1 180); do                       # up to 15 minutes
      nodes=$(docker ps --filter "label=io.x-k8s.kind.cluster=$cluster" --format '{{.Names}}' | grep worker || true)
      [ -n "$nodes" ] || nodes=$(docker ps --filter "label=io.x-k8s.kind.cluster=$cluster" --format '{{.Names}}')
      if [ -n "$nodes" ] && docker exec "$(echo "$nodes" | head -n 1)" ctr -n k8s.io version >/dev/null 2>&1; then break; fi
      nodes=""; sleep 5
    done
    [ -n "$nodes" ] || { echo "ci-images: no Kind node appeared; the kubelet will pull the images"; exit 0; }
    for node in $nodes; do
      for out in "${todo[@]}"; do
        # the node's containerd restarts while the cluster is set up and cuts an
        # import that is running ("ctr: error reading from server: EOF"): try again
        ok=""
        for try in 1 2 3; do
          if docker exec -i "$node" ctr -n k8s.io images import - < "$out" >/dev/null; then ok=1; break; fi
          echo "ci-images: import of $(basename "$out") into $node failed (try $try)"; sleep 10
        done
        if [ -n "$ok" ]; then
          echo "ci-images: loaded $(basename "$out") into $node"
        else
          echo "ci-images: could not load $(basename "$out") into $node; the kubelet will pull it"
        fi
      done
    done
    ;;
  *) echo "usage: $0 list | save <dir> | load <dir> <tutorial dir> [<version>]" >&2; exit 2 ;;
esac
