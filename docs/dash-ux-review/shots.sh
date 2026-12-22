#!/bin/sh
# Screenshots of the live dash for docs/dash-ux-review.md. Usage: shots.sh [base-url]
B=${1:-http://127.0.0.1:7878}; cd "$(dirname "$0")"
shot(){ timeout 60 google-chrome --headless=new --disable-gpu --no-sandbox --hide-scrollbars \
  --virtual-time-budget=4000 --window-size=$3 --screenshot=$PWD/$1.png "$B$2" >/dev/null 2>&1
  convert $1.png -trim +repage $1.png; identify -format "$1: %h px tall\n" $1.png; }
shot home-tall / 1600,8000
shot board-main-tall /b/main 1600,8000
curl -s $B/ | grep -c '<button' | sed 's/^/home buttons: /'
