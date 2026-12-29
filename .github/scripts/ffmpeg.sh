#!/bin/bash
# ffmpeg for the backend tests, in ci.yml and deploy.yml.
#
#   ffmpeg.sh names     fetches the package lists and prints a line for the
#                       step's output: key=... , another one whenever Ubuntu
#                       has another version of one of the packages
#   ffmpeg.sh install   installs it, in three attempts of three minutes
#
# These are about 70 MB, and GitHub's machines ask Microsoft's copy of
# Ubuntu's servers for them. At times that sends 0.1 MB a second, and the
# job failed after its three attempts. So a deploy keeps the packages in
# GitHub's cache, and what lies in ffmpeg-packages/ is not fetched again.
# Nothing depends on it: without the cache everything is fetched, as before.
# And from the second attempt on, Ubuntu's own server is asked.
set -u
KEPT="$HOME/ffmpeg-packages"
LISTS_ARE_NEW="$HOME/ffmpeg-lists-are-new"
APT="apt-get -o Acquire::Retries=3 -o Acquire::http::Timeout=20 -o Acquire::https::Timeout=20 -o DPkg::Lock::Timeout=60"

# "<sha256>  <file>" for each package that is to be installed, from the lists
# that Ubuntu has signed.
wanted() {
  $APT -o Acquire::ForceHash=sha256 install --print-uris -qq -y ffmpeg \
    | sed -nE "s/^'[^']*' ([^ ]+) [0-9]+ SHA256:([0-9a-f]{64})\$/\2  \1/p" | sort
}

ask_ubuntu_itself() {
  if [ -f /etc/apt/apt-mirrors.txt ]; then
    sudo sed -i '/azure\.archive\.ubuntu\.com/d' /etc/apt/apt-mirrors.txt
  fi
}

mkdir -p "$KEPT/partial"

case "${1:-}" in
names)
  for attempt in 1 2; do
    if sudo timeout --kill-after=10 100 $APT -qq update >&2; then
      list=$(wanted)
      [ -n "$list" ] || exit 1
      touch "$LISTS_ARE_NEW"
      echo "key=ffmpeg-packages-$(echo "$list" | sha256sum | cut -c1-16)"
      exit 0
    fi
    ask_ubuntu_itself
  done
  exit 1
  ;;
install)
  # A kept file that is not what the signed lists name is fetched again.
  list=$(wanted)
  for file in "$KEPT"/*.deb; do
    [ -e "$file" ] || continue
    sum=$(sha256sum < "$file" | cut -d' ' -f1)
    grep -qxF "$sum  $(basename "$file")" <<< "$list" || rm -f "$file"
  done
  echo "Here already: $(find "$KEPT" -name '*.deb' | wc -l) of $(wc -l <<< "$list") packages"
  for attempt in 1 2 3; do
    update="$APT update"
    if [ "$attempt" = 1 ] && [ -e "$LISTS_ARE_NEW" ]; then
      update="true"     # "names" has just fetched them
    fi
    if sudo timeout --kill-after=10 180 sh -c "$update && $APT -o Dir::Cache::archives=$KEPT install -y ffmpeg"; then
      # The cache is written by the runner's own user.
      sudo rm -rf "$KEPT/partial" "$KEPT/lock"
      sudo chown -R "$(id -u):$(id -g)" "$KEPT"
      exit 0
    fi
    echo "ffmpeg install: attempt $attempt failed or timed out"
    if [ "$attempt" -lt 3 ]; then
      # An attempt stopped part-way can leave a package half set up.
      sudo timeout 60 dpkg --configure -a || true
      ask_ubuntu_itself
      sleep 5
    fi
  done
  exit 1
  ;;
*)
  echo "usage: ffmpeg.sh names | install" >&2
  exit 2
  ;;
esac
